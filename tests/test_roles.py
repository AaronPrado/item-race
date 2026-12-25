"""El rol de cada jugador, juntando lo que dice su ficha y lo que jugó la última vez."""

import pytest
from simulacion import acabada

from item_race import roles
from item_race.estado import ROLES
from item_race.snapshots import PartidaVista

EQUIPO = ("ana", "leo", "mar", "noa", "pau")
CORRECTOS = dict(zip(EQUIPO, ROLES, strict=True))
FICHAS = dict(zip(EQUIPO, ("Top", "jungle", "mid", "bot", "support"), strict=True))


def sin(datos, *quienes):
    return {jugador: valor for jugador, valor in datos.items() if jugador not in quienes}


class Ultimo:
    """Con qué rol jugó cada uno la última vez, y por quién se ha preguntado."""

    def __init__(self, conocidos=None):
        self.conocidos = conocidos or {}
        self.preguntados = []

    def __call__(self, jugador):
        self.preguntados.append(jugador)
        return self.conocidos.get(jugador)


@pytest.mark.parametrize("fichas", [FICHAS, sin(FICHAS, "mar")], ids=["todas", "falta una, que sale por descarte"])
def test_con_las_fichas_basta(fichas):
    ultimo = Ultimo()
    assert roles.averiguar(EQUIPO, fichas, ultimo) == CORRECTOS
    assert ultimo.preguntados == []


def test_reconoce_las_dos_maneras_de_llamar_a_un_rol():
    assert roles.averiguar(EQUIPO, FICHAS | {"mar": "Middle", "noa": "bottom", "pau": "utility"}, Ultimo()) == CORRECTOS


@pytest.mark.parametrize(
    ("fichas", "ultimos", "preguntados"),
    [
        pytest.param(sin(FICHAS, "ana", "pau"), {"ana": "TOP", "pau": "UTILITY"}, ["ana", "pau"], id="faltan dos"),
        pytest.param(sin(FICHAS, "ana", "pau"), {"pau": "UTILITY"}, ["ana", "pau"], id="basta con uno de los dos"),
        pytest.param(FICHAS | {"ana": "mid"}, {"ana": "TOP", "mar": "MIDDLE"}, ["ana", "mar"], id="dos con el mismo"),
        pytest.param(FICHAS | {"ana": "coach"}, {}, [], id="uno que no es de juego sale por descarte"),
        pytest.param({}, CORRECTOS, list(EQUIPO), id="sin ninguna ficha"),
    ],
)
def test_si_no_bastan_mira_su_ultima_partida(fichas, ultimos, preguntados):
    ultimo = Ultimo(ultimos)
    assert roles.averiguar(EQUIPO, fichas, ultimo) == CORRECTOS
    assert ultimo.preguntados == preguntados


def test_la_ficha_manda_sobre_la_ultima_partida():
    ultimo = Ultimo({"ana": "BOTTOM", "pau": "UTILITY"})
    assert roles.averiguar(EQUIPO, sin(FICHAS, "ana", "pau"), ultimo) == CORRECTOS


def test_si_varios_repartos_encajan_igual_no_se_inventa_ninguno():
    assert roles.averiguar(EQUIPO, sin(FICHAS, "ana", "pau"), Ultimo()) == {}
    assert roles.averiguar(EQUIPO, sin(FICHAS, "ana", "pau"), Ultimo({"ana": "TOP", "pau": "TOP"})) == {}


def test_los_objetos_del_final_delatan_el_rol():
    partida = acabada(
        {
            "j1": ["Unleashed Teleport (Top Lane Quest Reward)"],
            "j2": ["Gustwalker Hatchling"],  # aún no ha completado la misión
            "j3": ["Mid Lane Quest Reward", "World Atlas"],  # manda la misión
            "j5": ["Zaz'Zak's Realmspike", "Control Ward"],
            "j6": ["Top Lane Quest"],
        }
    )
    # El 4 sale por descarte. Del otro equipo solo se sabe el de uno.
    esperados = {f"j{n}": rol for n, rol in enumerate(ROLES, start=1)} | {"j6": "TOP"}
    assert roles.al_acabar(PartidaVista.model_validate(partida)) == esperados
