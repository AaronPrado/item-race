"""Cliente de la API de Riot: respeta los límites y reintenta los fallos pasajeros."""

import time
from collections.abc import Callable
from datetime import datetime

import httpx
from pydantic import BaseModel, SecretStr, TypeAdapter

from item_race.limitador import Limitador

# 20 por segundo y 100 cada 2 minutos en cada servidor, con margen por el retraso de la red.
LIMITES = ((20, 1.2), (100, 121.0))
CLASIFICATORIA_INDIVIDUAL = 420
INTENTOS = 12  # con las esperas de _pausa, aguanta un corte de unos 20 minutos
IDS_POR_PETICION = 100


class ClaveRechazada(Exception):
    """Riot no admite la clave."""


class RiotNoResponde(Exception):
    """Se han agotado los reintentos."""


class _Puesto(BaseModel):
    puuid: str


class _Liga(BaseModel):
    entries: list[_Puesto]


class Riot:
    def __init__(
        self,
        clave: SecretStr,
        servidor: str = "euw1",
        region: str = "europe",
        *,
        transporte: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        cabeceras = {"X-Riot-Token": clave.get_secret_value(), "User-Agent": "item-race"}
        self._http = httpx.Client(headers=cabeceras, timeout=30, transport=transporte)
        self._limitadores = {host: Limitador(*LIMITES, dormir=dormir) for host in (servidor, region)}
        self._servidor = servidor
        self._region = region
        self._dormir = dormir
        self.peticiones = 0

    def jugadores(self, division: str) -> list[str]:
        """Identificadores de los jugadores de una división: challenger, grandmaster o master."""
        contenido = self._pedir(self._servidor, f"/lol/league/v4/{division}leagues/by-queue/RANKED_SOLO_5x5")
        return [puesto.puuid for puesto in _Liga.model_validate_json(contenido or b'{"entries": []}').entries]

    def ids_de_partidas(self, jugador: str, desde: datetime, hasta: datetime) -> list[str]:
        """Clasificatorias individuales de un jugador entre dos fechas; las 100 más recientes si hay más."""
        contenido = self._pedir(
            self._region,
            f"/lol/match/v5/matches/by-puuid/{jugador}/ids",
            queue=CLASIFICATORIA_INDIVIDUAL,
            startTime=int(desde.timestamp()),
            endTime=int(hasta.timestamp()),
            count=IDS_POR_PETICION,
        )
        return TypeAdapter(list[str]).validate_json(contenido or b"[]")

    def partida(self, identificador: str) -> bytes | None:
        return self._pedir(self._region, f"/lol/match/v5/matches/{identificador}")

    def timeline(self, identificador: str) -> bytes | None:
        return self._pedir(self._region, f"/lol/match/v5/matches/{identificador}/timeline")

    def _pedir(self, host: str, ruta: str, **parametros: str | int) -> bytes | None:
        """El JSON tal como llega, o None si Riot no lo tiene."""
        for intento in range(INTENTOS):
            self._limitadores[host].esperar()
            self.peticiones += 1
            try:
                respuesta = self._http.get(f"https://{host}.api.riotgames.com{ruta}", params=parametros)
            except httpx.TransportError:
                self._dormir(_pausa(intento))
                continue
            if respuesta.status_code == httpx.codes.NOT_FOUND:
                return None
            if respuesta.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
                raise ClaveRechazada(
                    "Riot rechaza la clave. Las de desarrollo caducan a las 24 horas: "
                    "renuévala en https://developer.riotgames.com y repite la orden"
                )
            if respuesta.status_code == httpx.codes.TOO_MANY_REQUESTS:
                self._dormir(float(respuesta.headers.get("Retry-After", _pausa(intento))))
            elif respuesta.is_server_error:
                self._dormir(_pausa(intento))
            else:
                return respuesta.raise_for_status().content
        raise RiotNoResponde(f"Riot no responde tras {INTENTOS} intentos. Repite la orden más tarde")


def _pausa(intento: int) -> float:
    return min(2.0**intento, 300)
