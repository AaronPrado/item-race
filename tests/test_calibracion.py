"""La corrección de las probabilidades encuentra la potencia buena, y solo se aplica si sirve."""

import numpy as np
import pytest
from test_metricas import casos

from item_race.baseline import elevar
from item_race.calibracion import calibrar


def test_recupera_la_potencia_que_faltaba():
    """Los objetos salen con unas probabilidades y la predicción las da aplanadas, como si le faltara confianza."""
    azar = np.random.default_rng(0)
    reales = azar.dirichlet(np.full(5, 0.5), 4000)
    salen = np.array([azar.choice(5, p=fila) for fila in reales])
    aplanadas = elevar(reales, 1 / 1.6)
    orden = np.arange(4000)
    calibracion, corregidas = calibrar(aplanadas, casos(orden, orden, salen, precios=[3000] * 5))
    assert calibracion.potencia == pytest.approx(1.6, abs=0.1)
    assert calibracion.despues < calibracion.antes
    assert corregidas == pytest.approx(reales, abs=0.03)
    assert (corregidas.argmax(axis=1) == aplanadas.argmax(axis=1)).all()


def test_no_se_aplica_si_empeora_en_otras_partidas():
    """La primera mitad acierta siempre y la segunda, nunca: lo que aprende cada una perjudica a la otra."""
    probabilidades = np.tile([0.6, 0.4], (100, 1))
    orden = np.arange(100)
    calibracion, quedan = calibrar(probabilidades, casos(orden, orden, np.repeat([0, 1], 50), precios=(3000, 2500)))
    assert calibracion.potencia == 1
    assert calibracion.despues > calibracion.antes
    assert quedan is probabilidades
