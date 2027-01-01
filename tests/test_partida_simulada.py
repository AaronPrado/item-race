"""La partida inventada se juega sola, y la página la lee como si fuera de verdad."""

from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx
import pytest
from simulacion import fichero, objeto

from item_race.catalogo import cargar, interpretar
from item_race.estado import PUESTOS
from item_race.marcador import leer
from item_race.partida_simulada import DURA, GUIONES, PARCHE, emitir, jugar

INICIO = datetime(2027, 1, 15, 17, tzinfo=UTC)
NOMBRES = sorted({nombre for guion in GUIONES.values() for nombre in guion.objetos})
CATALOGO = interpretar(
    fichero(
        {"1": objeto("Espada", 350, a=[2]), "2": objeto("Martillo", 1100, de=[1, 1], a=[3])}
        | {str(n): objeto(nombre, 3000, de=[2, 1]) for n, nombre in enumerate(NOMBRES, start=3)}
    )
)


class Basta(Exception):
    pass


@pytest.fixture(scope="module")
def vistas(tmp_path_factory):
    """Cuánto ha pasado y qué enseñaría la página después de cada turno, durante 22 minutos."""
    ruta = tmp_path_factory.mktemp("simulada") / "predicciones.sqlite"
    momento, vistas = INICIO, []

    def dormir(segundos):
        nonlocal momento
        vistas.append((momento - INICIO, leer(ruta)))
        momento += timedelta(seconds=segundos)
        if momento - INICIO > timedelta(minutes=22):
            raise Basta

    with pytest.raises(Basta):
        emitir(ruta, CATALOGO, ahora=lambda: momento, dormir=dormir)
    return vistas


def test_empieza_avanzada_y_con_el_retraso_de_grid(vistas):
    pasado, [partida] = vistas[0]
    assert (pasado, partida.marca.numero, partida.marca.segundos) == (timedelta(0), 1, 14 * 60)
    assert (partida.marca.recibida, partida.marca.generada) == (INICIO, INICIO - timedelta(minutes=5))


def test_siempre_hay_cinco_pares_con_tres_objetos(vistas):
    for _, partidas in vistas:
        for partida in partidas:
            assert partida.campeones.keys() == set(PUESTOS)
            assert {len(campeon.opciones) for campeon in partida.campeones.values()} == {3}


def test_se_queda_un_minuto_sin_datos(vistas):
    """Para que se vea el aviso."""
    sin_datos = {pasado: pasado - (p.marca.recibida - INICIO) for pasado, partidas in vistas for p in partidas}
    assert {pasado for pasado, cuanto in sin_datos.items() if cuanto} == {
        timedelta(minutes=2, seconds=segundos) for segundos in range(0, 60, 10)
    }
    assert max(sin_datos.values()) == timedelta(minutes=1)


def test_al_acabar_empieza_otra(vistas):
    relojes = [
        (p.marca.numero, p.marca.segundos) if (p := next(iter(partidas), None)) else None for _, partidas in vistas
    ]
    fin = relojes.index(None)
    assert relojes[fin - 1] == (1, DURA - 10)
    assert relojes[fin : fin + 7] == [None] * 6 + [(2, 0)]


def test_nadie_gasta_mas_de_lo_que_tiene_ni_pierde_objetos():
    partidas = [jugar(segundos, CATALOGO).instantes[0].jugadores for segundos in range(0, DURA, 10)]
    for puesto in PUESTOS:
        jugadores = [partida[puesto] for partida in partidas]
        assert all(jugador.oro >= 0 for jugador in jugadores)
        assert all(jugador.oro + CATALOGO.valor(jugador.inventario) == jugador.oro_total for jugador in jugadores)
        completados = [sum(objeto in CATALOGO.completados for objeto in jugador.inventario) for jugador in jugadores]
        assert all(antes <= despues for antes, despues in pairwise(completados))
        assert completados[-1] >= 2


def test_sus_objetos_son_de_su_parche(pytestconfig):
    try:
        real = cargar(PARCHE, pytestconfig.cache.mkdir("ddragon"))
    except httpx.TransportError as error:
        pytest.skip(f"sin conexión con Data Dragon: {error}")
    assert set(NOMBRES) <= {objeto.nombre for objeto in real.completados.values()}
