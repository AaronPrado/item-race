"""Numeración y fechas de los parches."""

import re
from datetime import UTC, date, datetime, time

# Día en que cada parche entra en EUW, de madrugada. Es el siguiente al del calendario oficial,
# que va en hora del Pacífico. Hay que añadir los nuevos:
# https://support.riotgames.com/en-us/league-of-legends/gameplay/patch-schedule-league-of-legends
SALIDAS = {
    "16.21": date(2026, 10, 21),
    "16.22": date(2026, 11, 4),
    "16.23": date(2026, 11, 18),
    "16.24": date(2026, 12, 9),
    "17.1": date(2027, 1, 7),
}


class ParcheDesconocido(Exception):
    """El texto no es un parche o no hay datos de él."""


def numero_de_cliente(parche: str) -> str:
    """Los datos usan la numeración del cliente: lo que Riot anuncia como 26.24 es 16.24."""
    partes = re.match(r"([0-9]+)\.([0-9]+)(\.|$)", parche)
    if partes is None:
        raise ParcheDesconocido(f"«{parche}» no es un parche. Se escribe como 16.24 o 26.24")
    mayor, menor = int(partes[1]), int(partes[2])
    return f"{mayor - 10 if mayor >= 25 else mayor}.{menor}"


def ventana(parche: str) -> tuple[datetime, datetime]:
    """Desde el mediodía del día de salida, cuando ya está en todas partes, hasta la víspera del siguiente."""
    numero = numero_de_cliente(parche)
    if numero not in SALIDAS:
        raise ParcheDesconocido(f"Falta la fecha del parche {numero} en parches.py")
    salida = SALIDAS[numero]
    siguiente = min((dia for dia in SALIDAS.values() if dia > salida), default=date.max)
    return datetime.combine(salida, time(12), UTC), datetime.combine(siguiente, time(), UTC)
