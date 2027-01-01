"""Tablas Parquet para entrenar, a partir de las partidas descargadas."""

import json
import signal
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from itertools import batched
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb

from item_race import catalogo as catalogos
from item_race import crudos, descarga, etiquetas, features, timeline
from item_race.bloques import Inicio
from item_race.catalogo import Catalogo
from item_race.config import RAIZ
from item_race.estado import PUESTOS, Partida
from item_race.parches import numero_de_cliente

CARPETA = RAIZ / "data" / "tablas"
INVENTARIOS_CORRECTOS = 0.995  # por debajo, las features no son de fiar
PARTIDAS_POR_GRUPO = 50

_PARTIDA = {"parche": "VARCHAR", "fecha": "TIMESTAMPTZ", "partida": "VARCHAR"}
_JUGADOR = {"lado": "VARCHAR", "rol": "VARCHAR", "campeon": "VARCHAR"}
_PROPIAS = {
    "oro": "INTEGER",
    "componentes": "INTEGER",
    "acumulado": "INTEGER",
    "oro_total": "INTEGER",
    "ingresos": "DOUBLE",
    "experiencia": "INTEGER",
    "completados": "INTEGER",
    "falta": "INTEGER",
    "desde_ultimo": "DOUBLE",
}
COLUMNAS = {
    # Una fila por jugador e instante, con lo que había en ese momento.
    "estado": _PARTIDA
    | {"ms": "INTEGER"}
    | _JUGADOR
    | {"oro": "INTEGER", "oro_total": "INTEGER", "experiencia": "INTEGER", "inventario": "INTEGER[]"},
    # Una fila por objeto completado.
    "completados": _PARTIDA | _JUGADOR | {"ms": "INTEGER", "objeto": "INTEGER"},
    # Una fila por jugador e instante, con las features y lo que hay que predecir.
    "features": _PARTIDA
    | {"ms": "INTEGER"}
    | _JUGADOR
    | {"minuto": "DOUBLE"}
    | _PROPIAS
    | {"objetos": "INTEGER[]", "avance": "MAP(INTEGER, INTEGER)", "rivales": "VARCHAR[]"}
    | {"siguiente": "INTEGER", "siguiente_ms": "INTEGER"},
}


class SinPartidas(Exception):
    """Faltan las partidas descargadas de un parche, o las tablas que salen de ellas."""


class InventariosIncorrectos(Exception):
    """El inventario final reconstruido no coincide con el de Riot en demasiados jugadores."""


def procesar(
    parches: Sequence[str],
    crudas: Path = descarga.CARPETA,
    carpeta: Path = CARPETA,
    avisar: Callable[[str], None] = print,
) -> None:
    """Genera de nuevo las tablas de cada parche. Sustituye las anteriores solo si todo ha ido bien."""
    for parche in dict.fromkeys(map(numero_de_cliente, parches)):
        with closing(descarga.Manifiesto(crudas / "manifiesto.sqlite")) as manifiesto:
            partidas = manifiesto.partidas(parche)
        if not partidas:
            raise SinPartidas(f"No hay partidas descargadas del parche {parche}")
        carpeta.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=carpeta, prefix="temporal_") as temporal:
            avisar(_procesar_parche(parche, partidas, crudas, carpeta, Path(temporal)))


def abrir(bd: duckdb.DuckDBPyConnection, carpeta: Path) -> list[Inicio]:
    """Deja las tablas a mano como vistas y devuelve cuándo empezó cada partida."""
    for tabla in ("features", "completados"):
        ficheros = sorted((carpeta / tabla).glob("*.parquet"))
        if not ficheros:
            raise SinPartidas("Aún no hay tablas. Se crean con «descargar» y «procesar»")
        bd.read_parquet([str(fichero) for fichero in ficheros]).create_view(tabla)
    return [Inicio(*fila) for fila in bd.execute("SELECT DISTINCT fecha, partida, parche FROM features").fetchall()]


def _procesar_parche(parche: str, partidas: list[tuple[str, int]], crudas: Path, carpeta: Path, temporal: Path) -> str:
    grupos = list(batched(partidas, PARTIDAS_POR_GRUPO, strict=False))
    trabajo = partial(_procesar_grupo, parche, catalogos.cargar(parche), crudas, temporal)
    with ProcessPoolExecutor(
        mp_context=get_context("spawn"),  # DuckDB usa hilos, y duplicar un proceso que los tiene puede bloquearlo
        initializer=signal.signal,
        initargs=(signal.SIGINT, signal.SIG_IGN),  # Ctrl+C lo atiende solo el principal; si no, se quedan esperando
    ) as procesos:
        correctos, jugadores = map(sum, zip(*procesos.map(trabajo, range(len(grupos)), grupos), strict=True))
    resumen = (
        f"{parche}: {jugadores // len(PUESTOS)} partidas de {len(partidas)}. "
        f"Inventario final correcto en {correctos} jugadores de {jugadores}"
    )
    if correctos < INVENTARIOS_CORRECTOS * jugadores:
        raise InventariosIncorrectos(f"{resumen}. Las tablas no se han cambiado")
    with duckdb.connect() as bd:
        for tabla, columnas in COLUMNAS.items():
            partes = bd.read_json(f"{temporal}/{tabla}_*.jsonl", columns=columnas, format="newline_delimited")
            partes.write_parquet(f"{temporal}/{tabla}", compression="zstd")
    for tabla in COLUMNAS:
        (carpeta / tabla).mkdir(exist_ok=True)
        (temporal / tabla).replace(carpeta / tabla / f"{parche}.parquet")
    return resumen


def _procesar_grupo(
    parche: str, catalogo: Catalogo, crudas: Path, destino: Path, numero: int, grupo: Iterable[tuple[str, int]]
) -> tuple[int, int]:
    """Escribe una parte de cada tabla. Devuelve en cuántos jugadores cuadra el inventario final, y el total."""
    tablas: dict[str, list[dict[str, Any]]] = {tabla: [] for tabla in COLUMNAS}
    correctos = jugadores = 0
    for identificador, inicio in grupo:
        descargada = timeline.Descargada.model_validate_json(crudos.leer(descarga.ruta(crudas, parche, identificador)))
        try:
            partida = timeline.interpretar(descargada, catalogo)
        except timeline.RolesIncompletos:
            continue
        correctos += timeline.inventarios_correctos(descargada, partida, catalogo)
        jugadores += len(partida.campeones)
        comunes = {
            "parche": parche,
            "fecha": datetime.fromtimestamp(inicio / 1000, UTC).isoformat(),
            "partida": identificador,
        }
        for tabla, filas in _filas(partida, catalogo).items():
            tablas[tabla] += [comunes | fila for fila in filas]
    for tabla, filas in tablas.items():
        # DuckDB lee JSON mucho más deprisa de lo que convierte listas de Python.
        with (destino / f"{tabla}_{numero:04}.jsonl").open("w") as fichero:
            fichero.writelines(f"{json.dumps(fila)}\n" for fila in filas)
    return correctos, jugadores


def _filas(partida: Partida, catalogo: Catalogo) -> dict[str, list[dict[str, Any]]]:
    """Lo que aporta una partida a cada tabla."""
    final = partida.instantes[-1]

    def quien(lado: str, rol: str) -> dict[str, str]:
        return {"lado": lado, "rol": rol, "campeon": partida.campeones[lado, rol]}

    def con_etiquetas(fila: dict[str, Any], ms: int) -> dict[str, Any]:
        siguiente = etiquetas.siguiente(partida, (fila["lado"], fila["rol"]), ms)
        return {"ms": ms, **fila} | {
            "siguiente": siguiente and siguiente.objeto,
            "siguiente_ms": siguiente and siguiente.ms,
        }

    return {
        "estado": [
            {
                "ms": instante.ms,
                **quien(*puesto),
                "oro": jugador.oro,
                "oro_total": jugador.oro_total,
                "experiencia": jugador.experiencia,
                "inventario": jugador.inventario,
            }
            for instante in partida.instantes
            for puesto, jugador in instante.jugadores.items()
        ],
        "completados": [
            {**quien(*puesto), **asdict(compra)}
            for puesto, jugador in final.jugadores.items()
            for compra in jugador.completados
        ],
        "features": [
            con_etiquetas(fila, instante.ms)
            for instante in partida.instantes[:-1]  # el último es el final: ya no hay nada que predecir
            for fila in features.calcular(partida.hasta(instante.ms), catalogo)
        ],
    }
