"""Espaciado de peticiones para no pasar de los límites de una API."""

import time
from collections import deque
from collections.abc import Callable


class Limitador:
    """Deja pasar como mucho `maximo` peticiones en cada `segundos`, para todos los límites a la vez."""

    def __init__(
        self,
        *limites: tuple[int, float],
        reloj: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._limites = limites
        self._usos: deque[float] = deque(maxlen=max(maximo for maximo, _ in limites))
        self._reloj = reloj
        self._dormir = dormir

    def esperar(self) -> None:
        """Vuelve cuando ya se puede hacer la siguiente petición."""
        turnos = [self._usos[-maximo] + segundos for maximo, segundos in self._limites if len(self._usos) >= maximo]
        espera = max(turnos, default=0) - self._reloj()
        if espera > 0:
            self._dormir(espera)
        self._usos.append(self._reloj())
