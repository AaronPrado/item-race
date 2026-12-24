"""Descarga de clasificatorias de Riot. Un manifiesto permite cortarla y seguir donde estaba."""

import hashlib
import random
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from item_race import crudos
from item_race.config import RAIZ
from item_race.parches import numero_de_cliente, ventana
from item_race.riot import Riot

CARPETA = RAIZ / "data" / "raw" / "riot"
DIVISIONES = ("challenger", "grandmaster", "master")
POR_JUGADOR = 10  # en cada parche, para que unos pocos jugadores no dominen los datos
DURACION_MINIMA = 15 * 60  # segundos; las más cortas son partidas anuladas o abandonadas
AVISAR_CADA = 50


class _Info(BaseModel):
    version: str = Field(alias="gameVersion")
    duracion: int = Field(alias="gameDuration")
    inicio: int = Field(alias="gameStartTimestamp")  # milisegundos desde 1970


class _Partida(BaseModel):
    info: _Info


class Manifiesto:
    """Qué se hizo con cada partida: guardarla, con su hora de inicio y su hash, o descartarla y por qué.

    Riot identifica a cada jugador de forma distinta según la clave: si cambia, los cupos empiezan de cero.
    """

    def __init__(self, ruta: Path) -> None:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        self._bd = sqlite3.connect(ruta, autocommit=True)
        self._bd.execute(
            """CREATE TABLE IF NOT EXISTS partidas (
                id TEXT PRIMARY KEY,
                parche TEXT NOT NULL,
                jugador TEXT NOT NULL,
                inicio INTEGER,
                duracion INTEGER,
                sha256 TEXT,
                descarte TEXT
            ) STRICT"""
        )

    def close(self) -> None:
        self._bd.close()

    def __contains__(self, identificador: str) -> bool:
        return self._bd.execute("SELECT 1 FROM partidas WHERE id = ?", [identificador]).fetchone() is not None

    def guardadas(self, parche: str) -> int:
        consulta = "SELECT count(*) FROM partidas WHERE parche = ? AND descarte IS NULL"
        return self._bd.execute(consulta, [parche]).fetchone()[0]

    def partidas(self, parche: str) -> list[tuple[str, int]]:
        """Las guardadas de un parche, de la más antigua a la más reciente, con su hora de inicio."""
        consulta = "SELECT id, inicio FROM partidas WHERE parche = ? AND descarte IS NULL ORDER BY inicio, id"
        return self._bd.execute(consulta, [parche]).fetchall()

    def de_jugador(self, parche: str, jugador: str) -> int:
        consulta = "SELECT count(*) FROM partidas WHERE parche = ? AND jugador = ?"
        return self._bd.execute(consulta, [parche, jugador]).fetchone()[0]

    def anotar(self, identificador: str, parche: str, jugador: str, info: _Info, sha256: str) -> None:
        fila = [identificador, parche, jugador, info.inicio, info.duracion, sha256]
        self._bd.execute("INSERT OR REPLACE INTO partidas VALUES (?, ?, ?, ?, ?, ?, NULL)", fila)

    def descartar(self, identificador: str, parche: str, jugador: str, motivo: str) -> None:
        fila = [identificador, parche, jugador, motivo]
        self._bd.execute("INSERT OR REPLACE INTO partidas VALUES (?, ?, ?, NULL, NULL, NULL, ?)", fila)


def descargar(
    riot: Riot,
    parches: Sequence[str],
    por_parche: int,
    carpeta: Path = CARPETA,
    avisar: Callable[[str], None] = print,
) -> None:
    """Completa cada parche hasta tener `por_parche` partidas. Las que ya están no se vuelven a pedir."""
    ventanas = {numero_de_cliente(parche): ventana(parche) for parche in parches}
    with closing(Manifiesto(carpeta / "manifiesto.sqlite")) as manifiesto:
        for parche, (desde, hasta) in ventanas.items():
            for identificador, jugador in _pendientes(riot, manifiesto, parche, por_parche, desde, hasta):
                if motivo := _descargar_una(riot, manifiesto, carpeta, identificador, parche, jugador):
                    manifiesto.descartar(identificador, parche, jugador, motivo)
                elif (hechas := manifiesto.guardadas(parche)) % AVISAR_CADA == 0:
                    avisar(f"{datetime.now(UTC).astimezone():%H:%M}  {parche}: {hechas} de {por_parche}")
            avisar(f"{parche}: {manifiesto.guardadas(parche)} partidas de {por_parche}")


def ruta(carpeta: Path, parche: str, identificador: str) -> Path:
    return carpeta / parche / f"{identificador}.json.gz"


def _pendientes(
    riot: Riot, manifiesto: Manifiesto, parche: str, objetivo: int, desde: datetime, hasta: datetime
) -> Iterator[tuple[str, str]]:
    """Partidas sin pedir y el jugador del que salen, hasta que el parche esté completo."""
    if manifiesto.guardadas(parche) >= objetivo:
        return
    azar = random.Random(parche)
    for jugador in _jugadores(riot, azar):
        cupo = POR_JUGADOR - manifiesto.de_jugador(parche, jugador)
        if cupo <= 0:
            continue
        nuevas = [i for i in riot.ids_de_partidas(jugador, desde, hasta) if i not in manifiesto]
        for identificador in azar.sample(nuevas, min(cupo, len(nuevas))):
            yield identificador, jugador
            if manifiesto.guardadas(parche) >= objetivo:
                return


def _jugadores(riot: Riot, azar: random.Random) -> Iterator[str]:
    """De la división más alta a la más baja, y al azar dentro de cada una."""
    for division in DIVISIONES:
        jugadores = riot.jugadores(division)
        azar.shuffle(jugadores)
        yield from jugadores


def _descargar_una(
    riot: Riot, manifiesto: Manifiesto, carpeta: Path, identificador: str, parche: str, jugador: str
) -> str | None:
    """Guarda la partida con su timeline, o devuelve por qué no sirve."""
    partida = riot.partida(identificador)
    if partida is None:
        return "no existe"
    try:
        info = _Partida.model_validate_json(partida).info
    except ValidationError:
        return "ilegible"
    if info.duracion < DURACION_MINIMA:
        return "corta"
    if not info.version.startswith(f"{parche}."):
        return "otro parche"
    timeline = riot.timeline(identificador)
    if timeline is None:
        return "sin timeline"
    contenido = b'{"partida":' + partida + b',"timeline":' + timeline + b"}"
    crudos.guardar(ruta(carpeta, parche, identificador), contenido)
    manifiesto.anotar(identificador, parche, jugador, info, hashlib.sha256(contenido).hexdigest())
    return None
