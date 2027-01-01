"""Una partida inventada, para ver la página sin claves ni datos de GRID.

Solo son reales los objetos, con sus recetas y sus precios. Recorre el mismo camino que una de verdad: predice la
fórmula del baseline, porque no puede contar con ningún modelo entrenado, se publica en SQLite y de ahí la lee la
página.
"""

import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from item_race.baseline import ELEGIDOS, NUMEROS, Baseline, Cuenta, ajustar
from item_race.catalogo import Catalogo
from item_race.estado import Instante, Jugador, Partida, Puesto
from item_race.marcador import Marca, Marcador
from item_race.prediccion import predecir

PARCHE = "16.24"  # el de los objetos
CADA = 10  # segundos entre dos publicaciones, como `directo`
RETRASO = timedelta(minutes=5)  # el de GRID

# En segundos de juego
EMPIEZA = 14 * 60  # por dónde va al abrir la página, para que ya haya objetos a medias
DURA = 33 * 60
DESCANSO = 60  # hasta la siguiente, sin ninguna en juego
CORTE = range(16 * 60, 17 * 60)  # no llega nada, como si GRID no contestara
ENTRE_COMPRAS = 4 * 60  # cada jugador vuelve a la base con esta frecuencia
ENTRE_JUGADORES = 24  # para que no vuelvan todos a la vez

ORO_INICIAL = 500


@dataclass(frozen=True)
class _Guion:
    """Qué hace un jugador."""

    campeon: str
    oro: int  # el que gana por minuto, sin contar el que gasta en botas y consumibles
    objetos: dict[str, int]  # por el orden en que los completa, y cuántas veces los habría completado antes


GUIONES: dict[Puesto, _Guion] = {
    ("A", "TOP"): _Guion(
        "Camille",
        300,
        {"Trinity Force": 90, "Ravenous Hydra": 60, "Death's Dance": 30, "Sterak's Gage": 40, "Guardian Angel": 20},
    ),
    ("B", "TOP"): _Guion(
        "K'Sante",
        310,
        {
            "Iceborn Gauntlet": 60,
            "Jak'Sho, The Protean": 40,
            "Spirit Visage": 20,
            "Randuin's Omen": 30,
            "Kaenic Rookern": 25,
        },
    ),
    ("A", "JUNGLE"): _Guion(
        "Lee Sin",
        330,
        {"Black Cleaver": 40, "Eclipse": 60, "Death's Dance": 45, "Maw of Malmortius": 15, "Guardian Angel": 25},
    ),
    ("B", "JUNGLE"): _Guion(
        "Jarvan IV",
        320,
        {"Profane Hydra": 40, "Axiom Arc": 15, "Death's Dance": 40, "Black Cleaver": 35, "Guardian Angel": 20},
    ),
    ("A", "MIDDLE"): _Guion(
        "Ahri",
        320,
        {"Malignance": 55, "Lich Bane": 50, "Zhonya's Hourglass": 35, "Rabadon's Deathcap": 40, "Shadowflame": 10},
    ),
    ("B", "MIDDLE"): _Guion(
        "Orianna",
        330,
        {
            "Blackfire Torch": 45,
            "Shadowflame": 20,
            "Stormsurge": 30,
            "Rabadon's Deathcap": 45,
            "Zhonya's Hourglass": 25,
        },
    ),
    ("A", "BOTTOM"): _Guion(
        "Jhin",
        370,
        {
            "Youmuu's Ghostblade": 45,
            "Infinity Edge": 50,
            "Rapid Firecannon": 30,
            "The Collector": 35,
            "Lord Dominik's Regards": 25,
        },
    ),
    ("B", "BOTTOM"): _Guion(
        "Kai'Sa",
        360,
        {"Kraken Slayer": 85, "Guinsoo's Rageblade": 80, "Nashor's Tooth": 35, "Terminus": 45, "Phantom Dancer": 20},
    ),
    ("A", "UTILITY"): _Guion(
        "Nautilus",
        220,
        {"Locket of the Iron Solari": 60, "Knight's Vow": 45, "Zeke's Convergence": 15, "Abyssal Mask": 20},
    ),
    ("B", "UTILITY"): _Guion(
        "Lulu",
        230,
        {"Ardent Censer": 70, "Mikael's Blessing": 30, "Knight's Vow": 35, "Redemption": 20, "Moonstone Renewer": 15},
    ),
}


def emitir(
    ruta: Path,
    catalogo: Catalogo,
    *,
    ahora: Callable[[], datetime] = lambda: datetime.now(UTC),
    dormir: Callable[[float], None] = time.sleep,
) -> None:
    """La juega en tiempo real y publica cómo va, igual que `directo`. Al acabar empieza otra: no termina nunca."""
    baseline = _baseline(catalogo)
    abierta = ahora()
    with closing(Marcador(ruta)) as marcador:
        while True:
            llegada = ahora()
            jugado = EMPIEZA + int((llegada - abierta).total_seconds())
            anteriores, segundos = divmod(jugado, DURA + DESCANSO)
            if segundos >= DURA:
                marcador.quitar("simulada")
            elif segundos not in CORTE:
                marca = Marca(anteriores + 1, "Equipo Azul", "Equipo Rojo", segundos, llegada - RETRASO, llegada)
                marcador.publicar("simulada", marca, predecir(jugar(segundos, catalogo), catalogo, baseline))
            dormir(CADA)


def jugar(segundos: int, catalogo: Catalogo) -> Partida:
    """Cómo va la partida en ese momento."""
    jugadores = {
        puesto: _jugador(guion, segundos, ENTRE_JUGADORES * n, catalogo)
        for n, (puesto, guion) in enumerate(GUIONES.items())
    }
    return Partida({puesto: g.campeon for puesto, g in GUIONES.items()}, (Instante(segundos * 1000, jugadores),))


def _jugador(guion: _Guion, segundos: int, primera_compra: int, catalogo: Catalogo) -> Jugador:
    """Cada vez que vuelve a la base compra, por orden, todo lo que puede."""

    def ganado(cuando: int) -> int:
        return ORO_INICIAL + guion.oro * cuando // 60

    identificadores = _identificadores(catalogo)
    pendientes = [compra for nombre in guion.objetos for compra in _compras(identificadores[nombre], catalogo)]
    inventario: list[int] = []
    gastado = 0
    for momento in range(primera_compra, segundos + 1, ENTRE_COMPRAS):
        while pendientes:
            resto = list(inventario)
            precio = catalogo.objetos[pendientes[0]].precio - catalogo.valor(catalogo.gastar(pendientes[0], resto))
            if gastado + precio > ganado(momento):
                break
            inventario = [*resto, pendientes.pop(0)]
            gastado += precio
    total = ganado(segundos)
    # Ni la experiencia ni cuándo completó cada objeto cambian lo que predice el baseline.
    return Jugador(total - gastado, total, 0, tuple(sorted(inventario)), ())


def _compras(objeto: int, catalogo: Catalogo) -> Iterator[int]:
    """Lo que se compra para completarlo, por orden: primero sus componentes, empezando por los más básicos."""
    for componente in catalogo.objetos[objeto].componentes:
        yield from _compras(componente, catalogo)
    yield objeto


def _baseline(catalogo: Catalogo) -> Baseline:
    """La misma fórmula, con las frecuencias de los guiones en vez de las que salen de las clasificatorias."""
    identificadores = _identificadores(catalogo)
    cuentas = [
        Cuenta(guion.campeon, rol, anteriores, identificadores[nombre], True, veces)
        for (_, rol), guion in GUIONES.items()
        for anteriores in range(NUMEROS)
        for nombre, veces in guion.objetos.items()
    ]
    return ajustar(cuentas, catalogo, ELEGIDOS)


def _identificadores(catalogo: Catalogo) -> dict[str, int]:
    return {objeto.nombre: objeto.id for objeto in catalogo.completados.values()}
