"""Baseline del siguiente objeto: lo que suele completar cada campeón, según lo que ya lleva comprado."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from item_race.catalogo import Catalogo
from item_race.estado import ROLES

NUMEROS = 4  # el primer objeto de cada jugador, el segundo, el tercero y los demás, que son pocos y van juntos
SUELO = 0.1  # veces que se da por completado cada objeto en cada rol y número, para que ninguno se quede en cero

type Quien = tuple[str, str]  # campeón y rol


class Cuenta(NamedTuple):
    """Cuántas veces ha completado un objeto un campeón en un rol."""

    campeon: str
    rol: str
    anteriores: int  # cuántos había completado antes
    objeto: int
    actual: bool  # si son partidas del parche que se predice
    veces: int


@dataclass(frozen=True)
class Ajustes:
    """Lo que no sale de contar y hay que elegir."""

    peso: float  # cuánto cuenta una partida del parche actual por cada una de los anteriores
    mezcla: float  # cuántos objetos completados por el campeón pesan tanto como lo habitual en su rol; más de 0
    minimo: float  # la parte del precio que se supone puesta en los objetos sin empezar
    potencia: float = 1.0  # a la que se elevan las probabilidades; más de 1 da más confianza a las altas


@dataclass(frozen=True)
class Baseline:
    """Los vectores y las matrices tienen una columna por objeto completado, por orden de identificador."""

    ajustes: Ajustes
    precios: np.ndarray
    por_rol: dict[str, np.ndarray]  # frecuencias, con una fila por número de objeto
    por_campeon: dict[Quien, np.ndarray]

    def probabilidades(self, quienes: Sequence[Quien], tiene: np.ndarray, avance: np.ndarray) -> np.ndarray:
        """Una fila por jugador, que suma 1. Los objetos que ya tiene quedan en cero."""
        distintos = {quien: n for n, quien in enumerate(dict.fromkeys(quienes))}
        frecuencias = np.array([self.por_campeon.get(quien, self.por_rol[quien[1]]) for quien in distintos])
        numero = np.minimum(tiene.sum(axis=1), NUMEROS - 1)
        puntos = frecuencias[[distintos[quien] for quien in quienes], numero]
        puntos *= np.maximum(avance / self.precios, self.ajustes.minimo)
        puntos[tiene] = 0
        return elevar(puntos, self.ajustes.potencia)


def ajustar(cuentas: Iterable[Cuenta], catalogo: Catalogo, ajustes: Ajustes) -> Baseline:
    """Calcula las frecuencias. Los objetos que ya no están en el catálogo del parche actual no cuentan."""
    columna = {objeto: n for n, objeto in enumerate(sorted(catalogo.completados))}
    roles = {rol: np.full((NUMEROS, len(columna)), SUELO) for rol in ROLES}
    campeones: defaultdict[Quien, np.ndarray] = defaultdict(lambda: np.zeros((NUMEROS, len(columna))))
    for cuenta in cuentas:
        if cuenta.objeto in columna:
            sitio = min(cuenta.anteriores, NUMEROS - 1), columna[cuenta.objeto]
            veces = cuenta.veces * (ajustes.peso if cuenta.actual else 1)
            roles[cuenta.rol][sitio] += veces
            campeones[cuenta.campeon, cuenta.rol][sitio] += veces
    por_rol = {rol: veces / veces.sum(axis=1, keepdims=True) for rol, veces in roles.items()}
    return Baseline(
        ajustes=ajustes,
        precios=np.array([catalogo.completados[objeto].precio for objeto in columna], np.float32),
        por_rol={rol: frecuencias.astype(np.float32) for rol, frecuencias in por_rol.items()},
        por_campeon={
            (campeon, rol): (
                (veces + ajustes.mezcla * por_rol[rol]) / (veces.sum(axis=1, keepdims=True) + ajustes.mezcla)
            ).astype(np.float32)
            for (campeon, rol), veces in campeones.items()
        },
    )


def elevar(puntos: np.ndarray, potencia: float) -> np.ndarray:
    """Eleva cada fila a una potencia y la reparte para que sume 1. No cambia el orden de los objetos."""
    elevados = puntos if potencia == 1 else puntos**potencia
    return elevados / elevados.sum(axis=1, keepdims=True)
