"""Corrección de las probabilidades: elevarlas todas a la misma potencia y repartirlas de nuevo.

Es un solo número y no cambia el orden de los objetos, así que tampoco cuánto se acierta.
"""

from typing import NamedTuple

import numpy as np
from scipy.optimize import minimize_scalar

from item_race.baseline import elevar
from item_race.casos import Casos, repartir_peso

POTENCIAS = (0.5, 3.0)  # entre las que se busca


class Calibracion(NamedTuple):
    potencia: float  # 1 si no se aplica
    antes: float  # log loss sin corregir
    despues: float  # corregido


def calibrar(probabilidades: np.ndarray, casos: Casos) -> tuple[Calibracion, np.ndarray]:
    """Busca la potencia y la aplica solo si mejora el log loss. Devuelve también las probabilidades que quedan.

    La que se ajusta con unas partidas siempre mejora el suyo. Por eso se comprueba en otras: cada mitad del
    bloque se corrige con la potencia que sale de la otra. La definitiva sale del bloque entero.
    """
    peso, primera = repartir_peso(casos.compra), casos.partida < casos.partidas // 2
    corregidas = np.empty_like(probabilidades)
    for mitad in (primera, ~primera):
        potencia, _ = mejor_potencia(probabilidades[~mitad], casos.real[~mitad], peso[~mitad])
        corregidas[mitad] = elevar(probabilidades[mitad], potencia)
    antes, despues = (_log_loss(p, casos.real, peso) for p in (probabilidades, corregidas))
    if despues >= antes:
        return Calibracion(1.0, antes, despues), probabilidades
    potencia, _ = mejor_potencia(probabilidades, casos.real, peso)
    return Calibracion(potencia, antes, despues), corregidas


def mejor_potencia(probabilidades: np.ndarray, real: np.ndarray, peso: np.ndarray) -> tuple[float, float]:
    """La que da menor log loss, y ese log loss."""
    with np.errstate(divide="ignore"):  # los objetos que ya tiene están a cero, y a cero se quedan
        logaritmos = np.log(probabilidades)
    del_real = logaritmos[np.arange(len(real)), real]

    def log_loss(potencia: float) -> float:
        # Con float() la potencia no pasa la matriz a doble precisión, que tarda el doble.
        totales = np.exp(float(potencia) * logaritmos).sum(axis=1)
        return float(np.average(np.log(totales) - potencia * del_real, weights=peso))

    mejor = minimize_scalar(log_loss, bounds=POTENCIAS, method="bounded", options={"xatol": 1e-3})
    return float(mejor.x), float(mejor.fun)


def _log_loss(probabilidades: np.ndarray, real: np.ndarray, peso: np.ndarray) -> float:
    return float(np.average(-np.log(probabilidades[np.arange(len(real)), real]), weights=peso))
