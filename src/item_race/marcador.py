"""Lo que enseña la página: la última predicción de cada partida en juego, en SQLite."""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from item_race.prediccion import Prediccion

ESQUEMA = """
BEGIN;
DROP TABLE IF EXISTS predicciones;
DROP TABLE IF EXISTS partidas;
CREATE TABLE partidas (  -- una fila por serie con una partida en juego
    serie TEXT PRIMARY KEY,
    numero INTEGER NOT NULL,  -- de la partida dentro de la serie
    equipo_a TEXT NOT NULL,  -- el azul
    equipo_b TEXT NOT NULL,
    segundos INTEGER NOT NULL,  -- de juego
    generada TEXT NOT NULL,  -- cuándo estaba así la partida, según GRID: su directo va unos cinco minutos por detrás
    recibida TEXT NOT NULL  -- cuándo llegó; si hace mucho, el recolector se ha parado
) STRICT;
CREATE TABLE predicciones (  -- hasta tres filas por campeón
    serie TEXT NOT NULL,
    lado TEXT NOT NULL,
    rol TEXT NOT NULL,
    campeon TEXT NOT NULL,
    puesto INTEGER NOT NULL,  -- 1 es el objeto más probable
    objeto TEXT NOT NULL,
    probabilidad REAL NOT NULL,
    oro_restante INTEGER NOT NULL,
    PRIMARY KEY (serie, lado, rol, puesto)
) STRICT;
COMMIT;
"""


@dataclass(frozen=True)
class Marca:
    """Cómo va una partida."""

    numero: int
    equipo_a: str
    equipo_b: str
    segundos: int
    generada: datetime
    recibida: datetime


class Marcador:
    """En modo WAL la página puede leer mientras se escribe, y cada predicción aparece entera o no aparece.

    Empieza vacío: lo que hubiera es de una ejecución anterior y puede no valer ya.
    """

    def __init__(self, ruta: Path) -> None:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        self._bd = sqlite3.connect(ruta)
        self._bd.execute("PRAGMA journal_mode = WAL")
        self._bd.executescript(ESQUEMA)

    def close(self) -> None:
        self._bd.close()

    def publicar(self, serie: str, marca: Marca, predicciones: Iterable[Prediccion]) -> None:
        """Sustituye lo que hubiera de esa serie."""
        fechas = [fecha.isoformat(timespec="seconds") for fecha in (marca.generada, marca.recibida)]
        partida = [serie, marca.numero, marca.equipo_a, marca.equipo_b, marca.segundos, *fechas]
        filas = [
            [serie, p.lado, p.rol, p.campeon, puesto, c.objeto.nombre, c.probabilidad, c.oro_restante]
            for p in predicciones
            for puesto, c in enumerate(p.candidatos, start=1)
        ]
        with self._bd:
            self._borrar(serie)
            self._bd.execute("INSERT INTO partidas VALUES (?, ?, ?, ?, ?, ?, ?)", partida)
            self._bd.executemany("INSERT INTO predicciones VALUES (?, ?, ?, ?, ?, ?, ?, ?)", filas)

    def quitar(self, serie: str) -> None:
        """Cuando ya no tiene ninguna partida en juego."""
        with self._bd:
            self._borrar(serie)

    def _borrar(self, serie: str) -> None:
        for tabla in ("partidas", "predicciones"):
            self._bd.execute(f"DELETE FROM {tabla} WHERE serie = ?", [serie])
