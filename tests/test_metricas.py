"""Las métricas dan lo mismo que a mano, y los intervalos remuestrean partidas completas."""

from math import log, sqrt

import numpy as np
import pytest
from simulacion import CATALOGO, ESPADA, MANDOBLE, MARTILLO, MINUTO, compra, leida

from item_race import features
from item_race.casos import Casos, Recuento
from item_race.metricas import curva, puntuar, remuestrear, resumir
from item_race.timeline import interpretar


def casos(partida, compra, real, *, oro=0, avance=None, precios=(3000, 2500, 2800, 3200)):
    """Una fila por elemento, solo con lo que usan las métricas."""
    filas = len(real)
    return Casos(
        recuento=Recuento(filas, 0, 0),
        precios=np.array(precios),
        partida=np.array(partida),
        nombres=np.array([f"EUW1_{n}" for n in range(max(partida) + 1)]),
        parches=np.array(["16.24"] * (max(partida) + 1)),
        compra=np.array(compra),
        primera=np.ones(filas, bool),
        ultima=np.ones(filas, bool),
        situacion=np.arange(filas),
        quienes=[("Ana", "TOP")] * filas,
        rol=np.array(["TOP"] * filas),
        oro=np.broadcast_to(oro, filas),
        tiene=np.zeros((filas, len(precios)), bool),
        avance=np.zeros((filas, len(precios))) if avance is None else np.array(avance),
        propias=np.zeros((filas, 3)),
        rivales=np.array([["Berta"] * 5] * filas),
        real=np.array(real),
    )


def medir(probabilidades, medidos, filas=None):
    return resumir(puntuar(np.array(probabilidades), medidos), medidos, remuestrear(medidos.partidas), filas)


def de_aciertos(acierta, partida=None, compra=None):
    """Una fila por elemento que acierta o falla, siempre con la misma confianza."""
    orden = np.arange(len(acierta))
    medidos = casos(orden if partida is None else partida, orden if compra is None else compra, np.where(acierta, 0, 1))
    return medir([[0.7, 0.1, 0.1, 0.1]] * len(acierta), medidos)


def ancho(medida):
    bajo, alto = medida.intervalo
    return alto - bajo


# La primera compra tiene dos filas y la segunda, una: pesan 1/2, 1/2 y 1.
PROBABILIDADES = [[0.55, 0.25, 0.2, 0.0], [0.1, 0.62, 0.18, 0.1], [0.41, 0.3, 0.19, 0.1]]
MEDIDOS = casos(
    partida=[0, 0, 1],
    compra=[0, 0, 1],
    real=[0, 0, 3],
    oro=[100, 100, 3100],
    avance=[[0, 0, 0, 0], [0, 875, 0, 0], [0, 0, 0, 0]],
)


def test_metricas_a_mano():
    resumen = medir(PROBABILIDADES, MEDIDOS)
    assert resumen.log_loss.valor == pytest.approx((-log(0.55) / 2 - log(0.1) / 2 - log(0.1)) / 2)
    assert resumen.primero.valor == pytest.approx(0.5 / 2)
    assert resumen.tres.valor == pytest.approx((0.5 + 0.5) / 2)
    assert resumen.ece.valor == pytest.approx((abs(0.55 - 1) / 2 + 0.62 / 2 + 0.41) / 2)
    # En la segunda fila le faltan 2900 para el real y 1525 para el previsto. En la tercera, 100 y nada: le sobran 100.
    assert resumen.oro.valor == pytest.approx(((2900 - 1525) / 2 + 100) / 2)
    assert resumen.oro_si_falla.valor == 100  # pesa el doble que el otro fallo


def test_metricas_de_algunas_filas():
    """El reparto del peso se rehace: la única fila que queda de la primera compra vale por toda ella."""
    resumen = medir(PROBABILIDADES, MEDIDOS, np.array([True, False, True]))
    assert resumen.primero.valor == pytest.approx(0.5)
    assert resumen.log_loss.valor == pytest.approx((-log(0.55) - log(0.1)) / 2)


def test_en_un_empate_va_delante_el_de_menor_identificador():
    medidos = casos([0, 1, 2, 3], [0, 1, 2, 3], real=[0, 1, 2, 3])
    assert puntuar(np.full((4, 4), 0.25), medidos).puesto.tolist() == [0, 1, 2, 3]


def test_el_oro_restante_es_el_de_las_features():
    """Las dos cuentas tienen que decir lo mismo, salvo que la página no enseña oro de sobra."""
    partida = interpretar(leida(compra(200_000, MARTILLO), compra(300_000, ESPADA), compra(1, MANDOBLE, 6)), CATALOGO)
    filas = features.calcular(partida.hasta(10 * MINUTO), CATALOGO)
    objetos = [CATALOGO.completados[objeto] for objeto in sorted(CATALOGO.completados)]
    previsto, real = 0, 1  # Manamune y Filo
    for fila in filas:
        for oro in (fila["oro"], 2000, 5000):
            medidos = casos(
                [0], [0], [real], oro=oro, precios=[o.precio for o in objetos],
                avance=[[fila["avance"].get(o.id, 0) for o in objetos]],
            )  # fmt: skip
            uno, otro = (max(features.oro_restante(objetos[n], fila["avance"], oro), 0) for n in (previsto, real))
            assert puntuar(np.array([[0.7, 0.1, 0.1, 0.1]]), medidos).error_oro.tolist() == [abs(uno - otro)]


def test_el_intervalo_es_el_que_da_la_teoria():
    """Con un caso por partida, el del acierto es el de una proporción."""
    acierta = np.random.default_rng(1).random(1000) < 0.6
    medida = de_aciertos(acierta).primero
    esperado = 2 * 1.96 * sqrt(medida.valor * (1 - medida.valor) / 1000)
    assert ancho(medida) == pytest.approx(esperado, rel=0.05)
    assert medida.intervalo[0] < medida.valor < medida.intervalo[1]


def test_repetir_casos_dentro_de_una_partida_no_estrecha_el_intervalo():
    acierta = np.random.default_rng(2).random(100) < 0.6
    una = de_aciertos(acierta).primero
    partida = np.repeat(np.arange(100), 10)
    en_diez_filas = de_aciertos(np.repeat(acierta, 10), partida, compra=partida).primero
    en_diez_compras = de_aciertos(np.repeat(acierta, 10), partida).primero
    en_diez_partidas = de_aciertos(np.repeat(acierta, 10)).primero
    assert en_diez_filas.intervalo == pytest.approx(una.intervalo)
    assert en_diez_compras.intervalo == pytest.approx(una.intervalo)
    assert ancho(en_diez_partidas) < ancho(una) / 2


def test_la_diferencia_se_mide_en_las_mismas_partidas():
    """Dos predicciones que solo se distinguen en un caso: por separado varían mucho más que su diferencia."""
    acierta = np.random.default_rng(3).random(200) < 0.6
    casi = acierta.copy()
    casi[np.flatnonzero(acierta)[0]] = False
    una, otra = de_aciertos(acierta).primero, de_aciertos(casi).primero
    diferencia = una - otra
    assert diferencia.valor == pytest.approx(1 / 200)
    assert diferencia.intervalo[0] >= 0
    assert ancho(diferencia) < ancho(una) / 4


def test_curva_de_calibracion():
    probabilidades = [[0.55, 0.45], [0.58, 0.42], [0.95, 0.05], [1.0, 0.0]]
    medidos = casos([0, 1, 2, 3], [0, 1, 2, 3], real=[0, 1, 0, 0], precios=(3000, 2500))
    notas, veces = puntuar(np.array(probabilidades), medidos), remuestrear(4)
    tramos = curva(notas, medidos, veces)
    assert [(t.desde, t.hasta, t.parte) for t in tramos] == [(0.5, 0.6, 0.5), (0.9, 1.0, 0.5)]
    assert [t.confianza for t in tramos] == pytest.approx([0.565, 0.975])
    assert [t.acierto.valor for t in tramos] == [0.5, 1]
    ece = sum(t.parte * abs(t.confianza - t.acierto.valor) for t in tramos)
    assert resumir(notas, medidos, veces).ece.valor == pytest.approx(ece)


def test_la_curva_se_salta_los_tramos_casi_vacios():
    orden = np.arange(2000)
    probabilidades = np.tile([0.55, 0.45], (2000, 1))
    probabilidades[0] = [0.95, 0.05]
    medidos = casos(orden, orden, real=orden % 2, precios=(3000, 2500))
    assert [t.desde for t in curva(puntuar(probabilidades, medidos), medidos, remuestrear(2000))] == [0.5]
