"""Cliente de las API de GRID: respeta los límites y no enseña lo que recibe.

Central Data dice qué series hay y quién es cada jugador. Series State, cómo va una serie ahora mismo.
"""

import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, NamedTuple

import httpx
from pydantic import AliasPath, Field, SecretStr, ValidationError

from item_race.config import ClaveRechazada
from item_race.limitador import Limitador
from item_race.snapshots import DeGrid

CENTRAL = "https://api-op.grid.gg/central-data/graphql"
ESTADO = "https://api-op.grid.gg/live-data-feed/series-state/graphql"

# Con margen por el retraso de la red.
LIMITE_CENTRAL = (20, 61.0)
LIMITE_ESTADO = (180, 61.0)
TURNO = 10.2  # segundos entre dos peticiones de una misma serie, que admite 6 por minuto
PLAZO = 10  # segundos que se espera una respuesta; después hay otro turno

LOL = "3"
PROFESIONALES = "ESPORTS"
DE_PRUEBA = "LOOPFEED"  # partidas viejas que GRID repite en bucle, como si fueran en directo
POR_PAGINA = 50  # el máximo; hay tres o cuatro series al día

SERIES = """
query ($filtro: SeriesFilter!, $cuantas: Int!, $orden: OrderDirection!) {
  allSeries(first: $cuantas, filter: $filtro, orderBy: StartTimeScheduled, orderDirection: $orden) {
    edges { node { id startTimeScheduled } }
  }
}"""
SERIE = """
query ($serie: ID!) {
  seriesState(id: $serie) {
    finished
    updatedAt
    games {
      id
      sequenceNumber
      started
      finished
      clock { currentSeconds }
      titleVersion { name }
      teams {
        name
        side
        players {
          id
          participationStatus
          character { name }
          money
          inventory { items { name quantity } }
          ... on GamePlayerStateLol { totalMoneyEarned experiencePoints }
        }
      }
    }
  }
}"""


class GridNoResponde(Exception):
    """No ha llegado lo que se pedía. Se puede volver a intentar en el turno siguiente."""


class Programada(NamedTuple):
    serie: str
    inicio: datetime


class _Extension(DeGrid):
    tipo: str = Field(default="", alias="errorType")
    detalle: str = Field(default="", alias="errorDetail")


class _Error(DeGrid):
    extension: _Extension = Field(default=_Extension(), alias="extensions")


class _Respuesta(DeGrid):
    datos: dict[str, Any] | None = Field(default=None, alias="data")
    errores: list[_Error] = Field(default=[], alias="errors")


class _Nodo(DeGrid):
    # Con el identificador se nombra una carpeta que luego se borra: no puede llevar a otro sitio.
    id: str = Field(pattern=r"^\w+$", validation_alias=AliasPath("node", "id"))
    inicio: datetime = Field(validation_alias=AliasPath("node", "startTimeScheduled"))


class _Encontradas(DeGrid):
    nodos: list[_Nodo] = Field(validation_alias=AliasPath("allSeries", "edges"))


class Grid:
    def __init__(
        self,
        clave: SecretStr,
        *,
        transporte: httpx.BaseTransport | None = None,
        reloj: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(headers={"x-api-key": clave.get_secret_value()}, timeout=PLAZO, transport=transporte)
        self._central = Limitador(LIMITE_CENTRAL, reloj=reloj, dormir=dormir)
        self._estado = Limitador(LIMITE_ESTADO, reloj=reloj, dormir=dormir)
        self._turnos = defaultdict(lambda: Limitador((1, TURNO), reloj=reloj, dormir=dormir))  # el de cada serie
        self.peticiones = 0

    def series(self, tipo: str, desde: datetime, hasta: datetime) -> list[Programada]:
        """Las de LoL programadas entre dos fechas, por orden."""
        return self._buscar({"types": [tipo], "startTimeScheduled": _entre(desde, hasta)}, POR_PAGINA, "ASC")

    def anteriores(self, jugador: str, hasta: datetime, cuantas: int) -> list[Programada]:
        """Las últimas series profesionales que ha jugado, de la más reciente a la más antigua."""
        filtro = {
            "types": [PROFESIONALES],
            "livePlayerIds": {"in": [jugador]},
            "startTimeScheduled": _entre(None, hasta),
        }
        return self._buscar(filtro, cuantas, "DESC")

    def fichas(self, jugadores: Sequence[str]) -> dict[str, str]:
        """El rol que figura en la ficha de cada jugador, tal como lo escribe GRID. Falta el de quien no lo tiene."""
        variables = {f"j{n}": jugador for n, jugador in enumerate(jugadores)}
        campos = " ".join(f"{nombre}: player(id: ${nombre}) {{ roles {{ name }} }}" for nombre in variables)
        self._central.esperar()
        _, datos = self._pedir(
            CENTRAL, f"query ({', '.join(f'${n}: ID!' for n in variables)}) {{ {campos} }}", variables
        )
        return {
            jugador: ficha["roles"][0]["name"]
            for nombre, jugador in variables.items()
            if (ficha := datos.get(nombre)) and ficha["roles"]
        }

    def estado(self, serie: str) -> bytes | None:
        """El JSON tal como llega, o None si GRID no tiene nada de esa serie. Espera a que le toque el turno."""
        self._estado.esperar()
        self._turnos[serie].esperar()
        contenido, datos = self._pedir(ESTADO, SERIE, {"serie": serie})
        return contenido if datos.get("seriesState") else None  # GRID omite los campos sin valor

    def _buscar(self, filtro: dict[str, Any], cuantas: int, orden: str) -> list[Programada]:
        self._central.esperar()
        variables = {"filtro": {"titleId": LOL} | filtro, "cuantas": cuantas, "orden": orden}
        _, datos = self._pedir(CENTRAL, SERIES, variables)
        return [Programada(nodo.id, nodo.inicio) for nodo in _Encontradas.model_validate(datos).nodos]

    def _pedir(self, url: str, consulta: str, variables: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
        """El JSON tal como llega y sus datos. GRID contesta con un 200 también cuando rechaza la petición."""
        self.peticiones += 1
        try:
            respuesta = self._http.post(url, json={"query": consulta, "variables": variables})
            leida = _Respuesta.model_validate_json(respuesta.content)
        except httpx.RequestError as error:
            raise GridNoResponde(type(error).__name__) from None
        except ValidationError:
            raise GridNoResponde(f"HTTP {respuesta.status_code} sin datos") from None
        if any(error.extension.tipo == "UNAUTHENTICATED" for error in leida.errores):
            raise ClaveRechazada("GRID rechaza la clave. Puede haber caducado: revisa GRID_API_KEY en .env")
        if leida.datos is None or (leida.errores and not any(leida.datos.values())):
            detalles = sorted({error.extension.detalle or "error" for error in leida.errores})
            raise GridNoResponde(f"HTTP {respuesta.status_code} {', '.join(detalles)}")
        return respuesta.content, leida.datos


def _entre(desde: datetime | None, hasta: datetime) -> dict[str, str]:
    limites = {"gte": desde, "lte": hasta}
    return {nombre: fecha.isoformat(timespec="seconds") for nombre, fecha in limites.items() if fecha}
