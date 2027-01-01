"""Lo que ve un modelo de cada jugador en un instante, en matrices. Es lo mismo al entrenar, al medir y en directo."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from item_race.catalogo import Catalogo

type Quien = tuple[str, str]  # campeón y rol

# Las features del jugador que usa el modelo y que no dependen del objeto. `ingresos` y `desde_ultimo` no mejoran el
# acierto, y en directo son imprecisas si el recolector empieza tarde.
PROPIAS = ("minuto", "oro", "componentes")


@dataclass(frozen=True)
class Situaciones:
    """Una fila por jugador e instante. `tiene` y `avance` llevan una columna por objeto, por identificador."""

    quienes: list[Quien]
    tiene: np.ndarray  # si ya lo tiene
    avance: np.ndarray  # el oro que ya lleva puesto en componentes
    propias: np.ndarray  # una columna por cada una de PROPIAS
    rivales: np.ndarray  # los cinco campeones enemigos, en el orden de ROLES

    def elegir(self, filas: np.ndarray) -> "Situaciones":
        """Solo esas filas, por su número."""
        return Situaciones(
            [self.quienes[fila] for fila in filas],
            self.tiene[filas],
            self.avance[filas],
            self.propias[filas],
            self.rivales[filas],
        )


class Predictor(Protocol):
    """Lo que tienen en común el baseline y el modelo."""

    def probabilidades(self, situaciones: Situaciones) -> np.ndarray:
        """Una fila por situación, que suma 1. Los objetos que ya tiene quedan en cero."""
        ...


def reunir(filas: Sequence[dict[str, Any]], catalogo: Catalogo) -> Situaciones:
    """Las de una partida, a partir de lo que devuelve `features.calcular`."""
    objetos = sorted(catalogo.completados)
    return Situaciones(
        quienes=[(fila["campeon"], fila["rol"]) for fila in filas],
        tiene=np.array([[objeto in fila["objetos"] for objeto in objetos] for fila in filas]),
        avance=np.array([[fila["avance"].get(objeto, 0) for objeto in objetos] for fila in filas], np.float32),
        propias=np.array([[fila[propia] for propia in PROPIAS] for fila in filas], np.float32),
        rivales=np.array([fila["rivales"] for fila in filas]),
    )
