"""Las filas de la tabla de features con las que se mide, en matrices."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple, cast

import duckdb
import numpy as np

from item_race.baseline import Quien
from item_race.bloques import Inicio
from item_race.catalogo import Catalogo


class Recuento(NamedTuple):
    """Cuántas filas hay y cuántas no se miden."""

    filas: int
    sin_siguiente: int  # la partida acaba antes de que complete otro
    ya_lo_tiene: int  # el siguiente es uno que lleva puesto: lo anulará o venderá, y lo comprará de nuevo


@dataclass(frozen=True)
class Casos:
    """Una fila por jugador e instante. Las matrices tienen una columna por objeto, por orden de identificador."""

    recuento: Recuento
    precios: np.ndarray  # de cada objeto
    partida: np.ndarray  # número de su partida, por fecha
    compra: np.ndarray  # número de la compra que hay que predecir, que suele abarcar varias filas
    primera: np.ndarray  # si es la primera fila de esa compra
    ultima: np.ndarray
    situacion: np.ndarray  # número que comparten las filas con igual campeón, rol, inventario y objeto real
    quienes: list[Quien]
    rol: np.ndarray
    oro: np.ndarray  # sin gastar
    tiene: np.ndarray  # matriz: si ya lo tiene
    avance: np.ndarray  # matriz: el oro que ya lleva puesto en componentes
    real: np.ndarray  # columna del objeto que completó

    @property
    def partidas(self) -> int:
        return int(self.partida[-1]) + 1


def repartir_peso(compra: np.ndarray) -> np.ndarray:
    """Cada compra pesa lo mismo: 1, a partes iguales entre sus filas."""
    return 1 / np.bincount(compra)[compra]


def cargar(bd: duckdb.DuckDBPyConnection, bloque: Iterable[Inicio], catalogo: Catalogo) -> Casos:
    """Las filas de un bloque, a partir de la vista `features`.

    No entran las que no tienen respuesta ni aquellas en las que ya tiene el objeto. Estas últimas son casi todas
    de alguien que acaba de comprarlo y, segundos después, lo anula y lo repite: no queda nada que predecir.
    """
    partidas = [inicio.partida for inicio in bloque]
    recuento = Recuento(
        *bd.execute(
            """SELECT count(*), count(*) - count(siguiente), count(*) FILTER (list_contains(objetos, siguiente))
            FROM features WHERE partida IN (SELECT unnest($1))""",
            [partidas],
        ).fetchall()[0]
    )
    bd.execute(
        """CREATE OR REPLACE TEMP TABLE filas AS
        SELECT
            row_number() OVER (ORDER BY fecha, partida, lado, rol, ms) - 1 AS fila,
            dense_rank() OVER (ORDER BY fecha, partida) - 1 AS orden,
            dense_rank() OVER (ORDER BY fecha, partida, lado, rol, siguiente_ms) - 1 AS compra,
            ms = min(ms) OVER una AS primera,
            ms = max(ms) OVER una AS ultima,
            dense_rank() OVER (ORDER BY campeon, rol, objetos, avance, siguiente) - 1 AS situacion,
            campeon, rol, oro, objetos, avance, siguiente
        FROM features
        WHERE partida IN (SELECT unnest($1)) AND siguiente IS NOT NULL AND NOT list_contains(objetos, siguiente)
        WINDOW una AS (PARTITION BY partida, lado, rol, siguiente_ms)""",
        [partidas],
    )
    fila = cast(
        dict[str, np.ndarray],  # DuckDB declara que alguna columna puede ser de pandas, y estas no lo son
        bd.execute("SELECT * EXCLUDE (objetos, avance) FROM filas ORDER BY fila").fetchnumpy(),
    )
    tienen = bd.execute("SELECT fila, unnest(objetos) AS objeto FROM filas").fetchnumpy()
    avances = bd.execute(
        "SELECT fila, unnest(map_keys(avance)) AS objeto, unnest(map_values(avance)) AS oro FROM filas"
    ).fetchnumpy()

    objetos = sorted(catalogo.completados)
    tiene = np.zeros((len(fila["orden"]), len(objetos)), bool)
    tiene[tienen["fila"], np.searchsorted(objetos, tienen["objeto"])] = True
    avance = np.zeros(tiene.shape, np.float32)
    avance[avances["fila"], np.searchsorted(objetos, avances["objeto"])] = avances["oro"]
    return Casos(
        recuento=recuento,
        precios=np.array([catalogo.completados[objeto].precio for objeto in objetos], np.float32),
        partida=fila["orden"],
        compra=fila["compra"],
        primera=fila["primera"],
        ultima=fila["ultima"],
        situacion=fila["situacion"],
        quienes=list(zip(fila["campeon"], fila["rol"], strict=True)),
        rol=fila["rol"],
        oro=fila["oro"],
        tiene=tiene,
        avance=avance,
        real=np.searchsorted(objetos, fila["siguiente"]),
    )
