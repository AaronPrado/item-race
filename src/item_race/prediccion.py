"""Lo que se enseña de cada campeón: los objetos que más probablemente completará y el oro que le falta para ellos."""

from dataclasses import dataclass

import numpy as np

from item_race import features
from item_race.catalogo import Catalogo, Objeto
from item_race.estado import Partida
from item_race.situaciones import Predictor, reunir

CANDIDATOS = 3


@dataclass(frozen=True)
class Candidato:
    objeto: Objeto
    probabilidad: float
    oro_restante: int  # cero si ya le llega


@dataclass(frozen=True)
class Prediccion:
    lado: str
    rol: str
    campeon: str
    candidatos: tuple[Candidato, ...]  # del más probable al menos


def predecir(partida: Partida, catalogo: Catalogo, predictor: Predictor) -> list[Prediccion]:
    """Una por jugador, en el último instante de la partida."""
    filas = features.calcular(partida, catalogo)
    objetos = [catalogo.completados[objeto] for objeto in sorted(catalogo.completados)]
    probabilidades = predictor.probabilidades(reunir(filas, catalogo))
    return [
        Prediccion(
            fila["lado"],
            fila["rol"],
            fila["campeon"],
            tuple(
                Candidato(
                    objetos[columna],
                    float(suyas[columna]),
                    max(features.oro_restante(objetos[columna], fila["avance"], fila["oro"]), 0),
                )
                for columna in np.argsort(-suyas, kind="stable")[:CANDIDATOS]
                if suyas[columna] > 0  # los que ya tiene están a cero
            ),
        )
        for fila, suyas in zip(filas, probabilidades, strict=True)
    ]
