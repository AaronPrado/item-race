"""Features: lo único que ven los modelos, calculado igual para entrenar que en directo."""

from typing import Any

from item_race.catalogo import Catalogo, Objeto
from item_race.estado import LADOS, ROLES, Partida, Puesto

MINUTO = 60_000  # ms
VENTANA = 4 * MINUTO  # para los ingresos recientes


def calcular(partida: Partida, catalogo: Catalogo) -> list[dict[str, Any]]:
    """Una fila por jugador en el último instante: lo que tiene y lo que le falta.

    La partida llega cortada en ese instante, así que nada posterior puede influir.
    """
    ahora = partida.instantes[-1]
    # Los cinco campeones del otro equipo, en el orden de ROLES: así se sabe cuál es el rival de línea.
    rivales = {lado: [partida.campeones[otro, rol] for rol in ROLES] for lado, otro in (LADOS, LADOS[::-1])}
    filas = []
    for (lado, rol), campeon in partida.campeones.items():
        inventario = ahora.jugadores[lado, rol].inventario
        avance = _avance(inventario, catalogo)
        filas.append(
            {
                "lado": lado,
                "rol": rol,
                "campeon": campeon,
                "minuto": ahora.ms / MINUTO,
                **_propias(partida, (lado, rol), avance, catalogo),
                "objetos": _completados(inventario, catalogo),
                "avance": avance,
                "rivales": rivales[lado],
            }
        )
    return filas


def oro_restante(objeto: Objeto, avance: dict[int, int], oro: int) -> int:
    """Lo que le falta por ganar para completarlo, contando los componentes que ya tiene. Es negativo si le sobra."""
    return objeto.precio - avance.get(objeto.id, 0) - oro


def _propias(partida: Partida, puesto: Puesto, avance: dict[int, int], catalogo: Catalogo) -> dict[str, float]:
    ahora = partida.instantes[-1]
    antes = next((i for i in reversed(partida.instantes) if i.ms <= ahora.ms - VENTANA), partida.instantes[0])
    jugador = ahora.jugadores[puesto]
    ganado = jugador.oro_total - antes.jugadores[puesto].oro_total
    objetos = _completados(jugador.inventario, catalogo)
    componentes = catalogo.valor(jugador.inventario) - catalogo.valor(objetos)
    posibles = [objeto for objeto in catalogo.completados.values() if objeto.id not in objetos]
    ultimo = jugador.completados[-1].ms if jugador.completados else 0
    return {
        "oro": jugador.oro,
        "componentes": componentes,  # lo que valen
        "acumulado": jugador.oro + componentes,
        "oro_total": jugador.oro_total,
        "ingresos": ganado * MINUTO / (ahora.ms - antes.ms) if ganado else 0.0,  # por minuto, los recientes
        "experiencia": jugador.experiencia,
        "completados": len(objetos),
        "falta": min(oro_restante(objeto, avance, jugador.oro) for objeto in posibles),  # para el más cercano
        "desde_ultimo": (ahora.ms - ultimo) / MINUTO,  # minutos desde que completó uno, o desde el principio
    }


def _avance(inventario: tuple[int, ...], catalogo: Catalogo) -> dict[int, int]:
    """El oro que ya lleva puesto en cada completado para el que tiene algún componente."""
    posibles = {objeto for componente in inventario for objeto in catalogo.usos.get(componente, ())}
    return {
        objeto: catalogo.valor(catalogo.gastar(objeto, list(inventario)))
        for objeto in sorted(posibles.difference(inventario))
    }


def _completados(inventario: tuple[int, ...], catalogo: Catalogo) -> list[int]:
    return [objeto for objeto in inventario if objeto in catalogo.completados]
