"""El rol de cada jugador profesional. En directo GRID no lo da, así que se junta lo que dicen otras fuentes."""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import permutations

from item_race.estado import ROLES
from item_race.snapshots import PartidaVista

NOMBRES = {  # cómo los llaman la ficha del jugador y los objetos
    "top": "TOP",
    "jungle": "JUNGLE",
    "mid": "MIDDLE",
    "middle": "MIDDLE",
    "bot": "BOTTOM",
    "bottom": "BOTTOM",
    "support": "UTILITY",
    "utility": "UTILITY",
}
MISION = re.compile(r"(top|jungle|mid|bot|support)(?: lane)? quest")  # la recompensa sale al completarla, no antes
OBJETOS = dict.fromkeys(("scorchclaw pup", "gustwalker hatchling", "mosstomper seedling"), "JUNGLE") | dict.fromkeys(
    (
        "world atlas",
        "runic compass",
        "bounty of worlds",
        "bloodsong",
        "celestial opposition",
        "dream maker",
        "solstice sleigh",
        "zaz'zak's realmspike",
    ),
    "UTILITY",
)


def repartir(equipo: Sequence[str], *fuentes: Mapping[str, str]) -> dict[str, str]:
    """Un rol distinto para cada uno de los cinco: el reparto que más coincide con lo que se sabe de ellos.

    La segunda fuente solo deshace los empates de la primera. Si falta el rol de uno, sale por descarte. Si varios
    repartos encajan igual de bien, no se sabe y no devuelve ninguno.
    """

    def coincidencias(reparto: Sequence[str]) -> list[int]:
        return [
            sum(fuente.get(jugador) == rol for jugador, rol in zip(equipo, reparto, strict=True)) for fuente in fuentes
        ]

    mejor, segundo = sorted(permutations(ROLES), key=coincidencias, reverse=True)[:2]
    return {} if coincidencias(mejor) == coincidencias(segundo) else dict(zip(equipo, mejor, strict=True))


def averiguar(equipo: Sequence[str], fichas: Mapping[str, str], ultimo: Callable[[str], str | None]) -> dict[str, str]:
    """Los de un equipo según la ficha de cada jugador. `ultimo` busca con cuál jugó la última vez, si hace falta."""
    conocidos = {jugador: NOMBRES[ficha.lower()] for jugador, ficha in fichas.items() if ficha.lower() in NOMBRES}
    if reparto := repartir(equipo, conocidos):
        return reparto
    veces = Counter(conocidos.get(jugador) for jugador in equipo)
    dudosos = [j for j in equipo if j not in conocidos or veces[conocidos[j]] > 1]
    return repartir(equipo, conocidos, {jugador: rol for jugador in dudosos if (rol := ultimo(jugador))})


def al_acabar(partida: PartidaVista) -> dict[str, str]:
    """Con qué rol ha jugado cada uno una partida terminada, según los objetos con los que acaba. Puede faltar alguno."""
    roles = {}
    for equipo in partida.equipos:
        delatados = {j.id: rol for j in equipo.jugadores if (rol := _delatado(p.nombre for p in j.inventario))}
        roles |= repartir([jugador.id for jugador in equipo.jugadores], delatados) or delatados
    return roles


def _delatado(objetos: Iterable[str]) -> str | None:
    """Por la misión de rol que ha completado o, si no se ve, por el objeto de jungla o de apoyo."""
    nombres = [objeto.lower() for objeto in objetos]
    misiones = [NOMBRES[mision[1]] for nombre in nombres if (mision := MISION.search(nombre))]
    return next(iter(misiones + [OBJETOS[nombre] for nombre in nombres if nombre in OBJETOS]), None)
