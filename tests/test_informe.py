"""Los números del informe se leen bien: coma decimal, punto de millar y signo solo al comparar."""

import numpy as np
import pytest

from item_race.evaluacion import Grupo, Pareja
from item_race.informe import DECIMAL, ENTERO, PORCENTAJE, supera
from item_race.metricas import Medida, Resumen


def medida(valor, bajo, alto):
    """Una medida cuyo intervalo al 95 % es ese."""
    return Medida(valor, np.interp(np.linspace(0, 100, 1001), [2.5, 97.5], [bajo, alto]))


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (ENTERO.numero(26231), "26.231"),
        (ENTERO.medida(medida(140.6, 137.7, 143.4)), "141 (138 a 143)"),
        (DECIMAL.medida(medida(1.3146, 1.294, 1.337)), "1,315 (1,294 a 1,337)"),
        (DECIMAL.diferencia(medida(-0.045, -0.052, -0.039)), "−0,045 (−0,052 a −0,039)"),
        (PORCENTAJE.medida(medida(0.6161, 0.6102, 0.6216)), "61,6 % (61,0 a 62,2)"),
        (PORCENTAJE.diferencia(medida(0.0053, -0.0012, 0.0067)), "+0,5 puntos (−0,1 a +0,7)"),
        (PORCENTAJE.diferencia(medida(0.0001, -0.0001, 0.0002)), "0,0 puntos (0,0 a 0,0)"),
    ],
)
def test_formato(texto, esperado):
    assert texto == esperado


def grupo(log_loss, primero, ruido=0.01, ruido_del_acierto=0.01):
    """Cada remuestreo mueve igual al modelo y al baseline, salvo por el ruido que se pida."""
    azar = np.random.default_rng(0).normal(0, 1, 1000)
    nada = medida(0, 0, 0)
    return Grupo(
        100,
        Resumen(
            Medida(log_loss, log_loss + ruido * azar),
            Medida(primero, primero - ruido_del_acierto * azar),
            nada,
            nada,
            nada,
            nada,
        ),
    )


@pytest.mark.parametrize(
    ("modelo", "esperado"),
    [
        (grupo(0.8, 0.74), True),
        (grupo(1.2, 0.74), False),  # acierta más, pero con peores probabilidades
        (grupo(0.8, 0.60), False),
        (grupo(0.99, 0.74, ruido=0.1), False),  # mejora, pero un intervalo llega a cero
        (grupo(0.8, 0.67, ruido_del_acierto=0.1), False),
    ],
)
def test_solo_supera_al_baseline_si_mejora_las_dos_sin_dudas(modelo, esperado):
    assert supera(Pareja(modelo, grupo(1.0, 0.66))) == esperado
