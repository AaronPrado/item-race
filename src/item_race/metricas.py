"""Cuánto acierta una predicción, con intervalos que remuestrean partidas completas.

Las filas de una partida se parecen entre sí. Si se remuestrearan sueltas, los intervalos saldrían demasiado estrechos.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from item_race.casos import Casos, repartir_peso

REMUESTREOS = 2000
TRAMOS = 10  # de confianza, para la curva de calibración
TRAMO_MINIMO = 0.001  # parte de los casos; con menos, el intervalo del acierto no dice nada


@dataclass(frozen=True)
class Medida:
    """Un valor y los que habrían salido con otras partidas."""

    valor: float
    remuestreos: np.ndarray

    @property
    def intervalo(self) -> tuple[float, float]:
        """Al 95 %."""
        bajo, alto = np.nanpercentile(self.remuestreos, [2.5, 97.5])
        return float(bajo), float(alto)

    def __sub__(self, otra: "Medida") -> "Medida":
        """La diferencia entre dos predicciones de las mismas partidas, con su propio intervalo."""
        return Medida(self.valor - otra.valor, self.remuestreos - otra.remuestreos)


class Resumen(NamedTuple):
    log_loss: Medida
    primero: Medida  # cuántas veces acierta el más probable
    tres: Medida  # cuántas está entre los tres más probables
    ece: Medida  # diferencia media entre la confianza en el más probable y lo que acierta
    oro: Medida  # error medio del oro restante, contando los aciertos como cero
    oro_si_falla: Medida  # error mediano cuando el más probable no es el real


class Tramo(NamedTuple):
    """Un punto de la curva de calibración."""

    desde: float
    hasta: float
    parte: float  # de todos los casos, los que caen aquí
    confianza: float
    acierto: Medida


@dataclass(frozen=True)
class Notas:
    """Cómo sale cada fila."""

    perdida: np.ndarray  # menos el logaritmo de la probabilidad que dio al objeto real
    puesto: np.ndarray  # del objeto real entre los más probables, desde 0
    confianza: np.ndarray  # la probabilidad del primero
    error_oro: np.ndarray  # entre el oro restante del primero y el del real, tal como los enseña la página


def puntuar(probabilidades: np.ndarray, casos: Casos) -> Notas:
    filas, columnas = np.arange(len(casos.real)), np.arange(len(casos.precios))
    suya = probabilidades[filas, casos.real]
    # Los empates se deshacen por orden de identificador, como hace argmax.
    empatados = (probabilidades == suya[:, None]) & (columnas < casos.real[:, None])
    previsto = probabilidades.argmax(axis=1)

    def restante(objeto: np.ndarray) -> np.ndarray:
        """Lo mismo que `features.oro_restante`, pero cero si le sobra oro."""
        return np.maximum(casos.precios[objeto] - casos.avance[filas, objeto] - casos.oro, 0)

    return Notas(
        perdida=-np.log(suya),
        puesto=((probabilidades > suya[:, None]) | empatados).sum(axis=1),
        confianza=probabilidades[filas, previsto],
        error_oro=np.abs(restante(previsto) - restante(casos.real)),
    )


def remuestrear(partidas: int) -> np.ndarray:
    """Cuántas veces sale cada partida (columnas) en cada remuestreo (filas). Siempre los mismos."""
    azar = np.random.default_rng(0)
    return azar.multinomial(partidas, np.full(partidas, 1 / partidas), REMUESTREOS).astype(float)


def resumir(notas: Notas, casos: Casos, veces: np.ndarray, filas: np.ndarray | None = None) -> Resumen:
    """Las métricas de todas las filas o de algunas. Cada compra pesa lo mismo, tenga las filas que tenga."""
    sumar = _Sumador(casos, filas)
    acierta, falla = notas.puesto == 0, notas.puesto > 0
    total = sumar(np.ones(len(notas.puesto)))

    def media(valores: np.ndarray) -> Medida:
        return _medir(np.hstack([sumar(valores), total]), _media, veces)

    desvios = sumar(notas.confianza - acierta, _tramo(notas), TRAMOS)
    errores = np.unique(notas.error_oro)

    def mediana(sumas: np.ndarray) -> np.ndarray:
        """El menor error que cubre la mitad del peso."""
        acumulado = sumas.cumsum(axis=1)
        mitad = acumulado[:, -1:] / 2
        return np.where(mitad[:, 0] > 0, errores[(acumulado < mitad).sum(axis=1)], np.nan)

    return Resumen(
        log_loss=media(notas.perdida),
        primero=media(acierta),
        tres=media(notas.puesto < 3),
        ece=_medir(np.hstack([desvios, total]), _media, veces),
        oro=media(notas.error_oro),
        oro_si_falla=_medir(sumar(falla, np.searchsorted(errores, notas.error_oro), len(errores)), mediana, veces),
    )


def curva(notas: Notas, casos: Casos, veces: np.ndarray) -> list[Tramo]:
    """De cada tramo de confianza, la que da y lo que acierta. Los que casi no tienen casos no salen."""
    sumar, tramo = _Sumador(casos, None), _tramo(notas)
    pesos, confianzas, aciertos = (
        sumar(valores, tramo, TRAMOS) for valores in (np.ones(len(tramo)), notas.confianza, notas.puesto == 0)
    )
    partes = pesos.sum(axis=0) / pesos.sum()
    return [
        Tramo(
            desde=n / TRAMOS,
            hasta=(n + 1) / TRAMOS,
            parte=float(partes[n]),
            confianza=float(confianzas[:, n].sum() / pesos[:, n].sum()),
            acierto=_medir(np.stack([aciertos[:, n], pesos[:, n]], axis=1), _media, veces),
        )
        for n in range(TRAMOS)
        if partes[n] >= TRAMO_MINIMO
    ]


class _Sumador:
    """Suma por partida lo que vale cada fila, ya ponderado."""

    def __init__(self, casos: Casos, filas: np.ndarray | None) -> None:
        self._filas = np.ones(len(casos.compra), bool) if filas is None else filas
        self._partida = casos.partida[self._filas]
        self._partidas = casos.partidas
        self._peso = repartir_peso(casos.compra[self._filas])

    def __call__(self, valores: np.ndarray, columna: np.ndarray | None = None, columnas: int = 1) -> np.ndarray:
        """Una fila por partida. Si se da la columna de cada valor, suma cada una por separado."""
        posicion = self._partida * columnas + (0 if columna is None else columna[self._filas])
        sumas = np.bincount(posicion, self._peso * valores[self._filas], self._partidas * columnas)
        return sumas.reshape(self._partidas, columnas)


def _medir(sumas: np.ndarray, estadistico: Callable[[np.ndarray], np.ndarray], veces: np.ndarray) -> Medida:
    """El valor con todas las partidas y con cada remuestreo."""
    return Medida(float(estadistico(sumas.sum(axis=0, keepdims=True))[0]), estadistico(veces @ sumas))


def _media(sumas: np.ndarray) -> np.ndarray:
    """Suma las columnas en valor absoluto y divide entre la última, que es el peso.

    Con una columna es la media y con una por tramo de confianza, el ECE. Los remuestreos en los que no sale
    ningún caso quedan en NaN, que los intervalos no cuentan.
    """
    valores, peso = np.abs(sumas[:, :-1]).sum(axis=1), sumas[:, -1]
    return np.divide(valores, peso, out=np.full(len(peso), np.nan), where=peso > 0)


def _tramo(notas: Notas) -> np.ndarray:
    return np.minimum((notas.confianza * TRAMOS).astype(int), TRAMOS - 1)
