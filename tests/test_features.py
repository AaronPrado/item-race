"""Las features salen solo de lo que ya ha pasado."""

import copy

import pytest
from simulacion import (
    CATALOGO,
    CUCHILLA,
    DAGA,
    ESPADA,
    FILO,
    MANAMUNE,
    MANDOBLE,
    MARTILLO,
    MINUTO,
    RELOJ,
    anulacion,
    compra,
    eventos_al_azar,
    leida,
    partida,
    venta,
)

from item_race import features
from item_race.estado import PUESTOS
from item_race.timeline import Descargada, interpretar


def en_minuto(minuto, *eventos):
    entera = interpretar(leida(*eventos), CATALOGO)
    return {(f["lado"], f["rol"]): f for f in features.calcular(entera.hasta(minuto * MINUTO), CATALOGO)}


def cortar(datos, marcos):
    """Lo que habría dado Riot si la partida se hubiera descargado en ese momento."""
    cortados = copy.deepcopy(datos)
    del cortados["timeline"]["info"]["frames"][marcos:]
    for participante in cortados["partida"]["info"]["participants"]:
        participante |= {f"item{n}": 0 for n in range(6)}
    return Descargada.model_validate(cortados)


@pytest.mark.parametrize("semilla", range(8))
def test_cortar_la_partida_en_cualquier_instante_no_cambia_las_features(semilla):
    datos = partida(eventos_al_azar(semilla), finales={j: [FILO, MARTILLO] for j in range(1, 11)})
    entera = interpretar(Descargada.model_validate(datos), CATALOGO)
    for marcos, instante in enumerate(entera.instantes, start=1):
        cortada = interpretar(cortar(datos, marcos), CATALOGO)
        assert features.calcular(cortada, CATALOGO) == features.calcular(entera.hasta(instante.ms), CATALOGO)


def test_una_fila_por_jugador():
    assert list(en_minuto(5)) == list(PUESTOS)


def test_features_de_un_jugador():
    eventos = [compra(300_000, FILO), compra(400_000, MARTILLO), compra(410_000, ESPADA), compra(420_000, ESPADA)]
    fila = en_minuto(10, *eventos)["A", "TOP"]
    assert (fila["campeon"], fila["minuto"]) == ("Campeón 1", 10)
    assert (fila["oro"], fila["componentes"], fila["acumulado"]) == (100, 1750, 1850)
    assert (fila["oro_total"], fila["experiencia"]) == (500 + 10 * 310, 10 * 401)
    assert (fila["completados"], fila["objetos"], fila["desde_ultimo"]) == (1, [FILO], 5)
    # Le sirven el martillo para los dos y una de las dos espadas para el Manamune.
    assert fila["avance"] == {CUCHILLA: 1050, MANAMUNE: 1400}
    assert fila["falta"] == 2900 - 1400 - 100


def test_los_rivales_son_los_del_otro_equipo_por_orden_de_rol():
    filas = features.calcular(interpretar(leida(), CATALOGO), CATALOGO)
    azules, rojos = [f"Campeón {j}" for j in range(1, 6)], [f"Campeón {j}" for j in range(6, 11)]
    assert {fila["lado"]: fila["rivales"] for fila in filas} == {"A": rojos, "B": azules}
    assert all(len(fila["rivales"]) == 5 and fila["campeon"] not in fila["rivales"] for fila in filas)


def test_sin_componentes_le_falta_el_mas_barato():
    fila = en_minuto(10)["A", "TOP"]
    assert (fila["avance"], fila["falta"]) == ({}, 2900 - 100)


def test_los_ingresos_son_los_de_los_ultimos_cuatro_minutos():
    datos = partida(minutos=12)
    for marco in datos["timeline"]["info"]["frames"]:
        marco["participantFrames"]["1"]["totalGold"] = 500 + 100 * marco["timestamp"] ** 2 // MINUTO**2
    entera = interpretar(Descargada.model_validate(datos), CATALOGO)

    def ingresos(minuto):
        return features.calcular(entera.hasta(minuto * MINUTO), CATALOGO)[0]["ingresos"]

    assert ingresos(0) == 0
    assert ingresos(3) == 100 * 3**2 / 3  # aún no han pasado cuatro: desde el principio
    assert ingresos(10) == 100 * (10**2 - 6**2) / 4


def test_oro_restante_para_cada_objeto():
    fila = en_minuto(10, compra(300_000, MANDOBLE), compra(400_000, DAGA))["A", "TOP"]

    def restante(objeto, oro):
        return features.oro_restante(CATALOGO.completados[objeto], fila["avance"], oro)

    assert restante(FILO, fila["oro"]) == 3500 - 1300 - 100
    assert restante(CUCHILLA, fila["oro"]) == 3000 - 250 - 100
    assert restante(RELOJ, fila["oro"]) == 3250 - 100  # sin ningún componente
    assert restante(FILO, 2500) == -300  # ya le llega, y le sobra


def test_lo_vendido_no_se_tiene_pero_sigue_contando_el_tiempo():
    fila = en_minuto(10, compra(300_000, FILO), venta(420_000, FILO))["A", "TOP"]
    assert (fila["completados"], fila["objetos"], fila["desde_ultimo"]) == (0, [], 5)


def test_una_compra_que_se_anulara_se_ve_hasta_entonces():
    eventos = [compra(9 * MINUTO + 50_000, FILO), anulacion(10 * MINUTO + 20_000, compra=FILO)]
    antes, despues = (en_minuto(minuto, *eventos)["A", "TOP"] for minuto in (10, 11))
    assert (antes["completados"], antes["desde_ultimo"]) == (1, pytest.approx(1 / 6))
    assert (despues["completados"], despues["desde_ultimo"]) == (0, 11)
