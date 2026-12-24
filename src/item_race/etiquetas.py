"""Lo que hay que predecir: el siguiente objeto que completa cada jugador.

Se saca de la partida entera. Las features no pueden usar nada de aquí.
"""

from item_race.estado import Compra, Partida, Puesto


def siguiente(partida: Partida, puesto: Puesto, ms: int) -> Compra | None:
    """El primer objeto que completa a partir de ese momento, o None si no llega a completar otro."""
    completados = partida.instantes[-1].jugadores[puesto].completados
    return next((compra for compra in completados if compra.ms >= ms), None)
