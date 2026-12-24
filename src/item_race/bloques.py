"""Reparto de las partidas en bloques por parche y fecha, para no medir con lo que ya se usó para ajustar.

La unidad es la partida: todos sus instantes, con los diez jugadores, van al mismo bloque.
"""

from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise
from typing import NamedTuple


class Inicio(NamedTuple):
    """Cuándo empezó una partida. Se ordenan por fecha."""

    fecha: datetime
    partida: str
    parche: str


class Bloques(NamedTuple):
    """De más antiguo a más reciente. El parche actual es el que se mide."""

    ajuste: list[Inicio]  # los parches anteriores, salvo los tres últimos cuartos del último
    seleccion: list[Inicio]  # el segundo cuarto de ese último
    calibracion: list[Inicio]  # su segunda mitad
    reajuste: list[Inicio]  # la primera mitad del parche actual
    prueba: list[Inicio]  # la segunda


class PartidasInsuficientes(Exception):
    """No hay partidas para llenar los cinco bloques."""


class BloquesSolapados(Exception):
    """Un bloque contiene partidas anteriores a las del bloque previo."""


def repartir(partidas: Iterable[Inicio], parche: str) -> Bloques:
    """Los bloques con los que se mide un parche. Las partidas de parches posteriores no entran en ninguno."""
    por_parche: dict[str, list[Inicio]] = {}
    for inicio in sorted(partidas):
        por_parche.setdefault(inicio.parche, []).append(inicio)
    en_orden = list(por_parche)  # del más antiguo al más reciente
    previos = en_orden[: en_orden.index(parche)] if parche in por_parche else []
    if not previos:
        raise PartidasInsuficientes(
            f"Hacen falta partidas del parche {parche} y de alguno anterior, ya convertidas en tablas con «procesar»"
        )
    actual, ultimo = por_parche[parche], por_parche[previos[-1]]
    cuarto, mitad = len(ultimo) // 4, len(ultimo) // 2
    bloques = Bloques(
        ajuste=[inicio for previo in previos[:-1] for inicio in por_parche[previo]] + ultimo[:cuarto],
        seleccion=ultimo[cuarto:mitad],
        calibracion=ultimo[mitad:],
        reajuste=actual[: len(actual) // 2],
        prueba=actual[len(actual) // 2 :],
    )
    if not all(bloques):
        raise PartidasInsuficientes(f"Muy pocas partidas para medir el parche {parche}: algún bloque queda vacío")
    for antes, despues in pairwise(bloques):
        if max(antes).fecha > min(despues).fecha:
            raise BloquesSolapados(
                f"La partida {min(despues).partida} es anterior a {max(antes).partida}, que está en el bloque previo"
            )
    return bloques
