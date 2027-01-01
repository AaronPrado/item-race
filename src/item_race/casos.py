"""Las filas de la tabla de features con las que se mide, en matrices."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple, cast

import duckdb
import numpy as np

from item_race.bloques import Inicio
from item_race.catalogo import Catalogo
from item_race.situaciones import PROPIAS, Situaciones


class Recuento(NamedTuple):
    """Cuántas filas hay y cuántas no se miden."""

    filas: int
    sin_siguiente: int  # la partida acaba antes de que complete otro
    ya_lo_tiene: int  # el siguiente es uno que lleva puesto: lo anulará o venderá, y lo comprará de nuevo


@dataclass(frozen=True)
class Casos(Situaciones):
    """Las situaciones de un bloque, con lo que hizo falta saber después para medirlas."""

    recuento: Recuento
    precios: np.ndarray  # de cada objeto
    partida: np.ndarray  # número de su partida, por fecha
    nombres: np.ndarray  # el identificador de cada partida, por su número
    parches: np.ndarray  # el parche de cada partida, por su número
    compra: np.ndarray  # número de la compra que hay que predecir, que suele abarcar varias filas
    primera: np.ndarray  # si es la primera fila de esa compra
    ultima: np.ndarray
    situacion: np.ndarray  # número que comparten las filas con igual campeón, rol, inventario y objeto real
    rol: np.ndarray
    oro: np.ndarray  # sin gastar
    real: np.ndarray  # columna del objeto que completó

    @property
    def partidas(self) -> int:
        return int(self.partida[-1]) + 1


def repartir_peso(compra: np.ndarray) -> np.ndarray:
    """Cada compra pesa lo mismo: 1, a partes iguales entre sus filas."""
    return 1 / np.bincount(compra)[compra]


def cargar(
    bd: duckdb.DuckDBPyConnection, bloque: Iterable[Inicio], catalogo: Catalogo, por_compra: int | None = None
) -> Casos:
    """Las filas de un bloque, a partir de la vista `features`.

    No entran las que no tienen respuesta ni aquellas en las que ya tiene el objeto. Estas últimas son casi todas
    de alguien que acaba de comprarlo y, segundos después, lo anula y lo repite: no queda nada que predecir.

    Para entrenar basta con unas pocas filas de cada compra, elegidas al azar: las demás casi se repiten. Tampoco
    entran entonces los objetos que ya no están en el catálogo, que es el del parche que se predice.
    """
    objetos = sorted(catalogo.completados)
    partidas = [inicio.partida for inicio in bloque]
    recuento = Recuento(
        *bd.execute(
            """SELECT count(*), count(*) - count(siguiente), count(*) FILTER (list_contains(objetos, siguiente))
            FROM features WHERE partida IN (SELECT unnest($1))""",
            [partidas],
        ).fetchall()[0]
    )
    bd.execute(
        f"""CREATE OR REPLACE TEMP TABLE filas AS
        SELECT * REPLACE (row_number() OVER (ORDER BY fila) - 1 AS fila) FROM (SELECT
            row_number() OVER (ORDER BY fecha, partida, lado, rol, ms) - 1 AS fila,
            dense_rank() OVER (ORDER BY fecha, partida) - 1 AS orden,
            dense_rank() OVER (ORDER BY fecha, partida, lado, rol, siguiente_ms) - 1 AS compra,
            ms = min(ms) OVER una AS primera,
            ms = max(ms) OVER una AS ultima,
            dense_rank() OVER (ORDER BY campeon, rol, objetos, avance, siguiente) - 1 AS situacion,
            partida, parche, campeon, rol, objetos, avance, rivales, siguiente, {", ".join(PROPIAS)}
        FROM features
        WHERE partida IN (SELECT unnest($1)) AND list_contains($2, siguiente) AND NOT list_contains(objetos, siguiente)
        WINDOW una AS (PARTITION BY partida, lado, rol, siguiente_ms)
        QUALIFY $3 IS NULL OR row_number() OVER (
            PARTITION BY partida, lado, rol, siguiente_ms ORDER BY hash(partida, lado, rol, ms)
        ) <= $3)""",
        [partidas, objetos, por_compra],
    )
    fila = cast(
        dict[str, np.ndarray],  # DuckDB declara que alguna columna puede ser de pandas, y estas no lo son
        bd.execute(
            "SELECT * EXCLUDE (objetos, avance, rivales, partida, parche) FROM filas ORDER BY fila"
        ).fetchnumpy(),
    )
    tienen = bd.execute(
        """SELECT * FROM (SELECT fila, unnest(objetos) AS objeto FROM filas) WHERE list_contains($1, objeto)""",
        [objetos],
    ).fetchnumpy()
    avances = bd.execute(
        """SELECT * FROM (
            SELECT fila, unnest(map_keys(avance)) AS objeto, unnest(map_values(avance)) AS oro FROM filas
        ) WHERE list_contains($1, objeto)""",
        [objetos],
    ).fetchnumpy()
    nombres = bd.execute("SELECT DISTINCT orden, partida, parche FROM filas ORDER BY orden").fetchnumpy()
    rivales = bd.execute("SELECT unnest(rivales) AS campeon FROM filas ORDER BY fila").fetchnumpy()["campeon"]

    tiene = np.zeros((len(fila["orden"]), len(objetos)), bool)
    tiene[tienen["fila"], np.searchsorted(objetos, tienen["objeto"])] = True
    avance = np.zeros(tiene.shape, np.float32)
    avance[avances["fila"], np.searchsorted(objetos, avances["objeto"])] = avances["oro"]
    return Casos(
        recuento=recuento,
        precios=np.array([catalogo.completados[objeto].precio for objeto in objetos], np.float32),
        partida=fila["orden"],
        nombres=np.asarray(nombres["partida"]),
        parches=np.asarray(nombres["parche"]),
        compra=fila["compra"],
        primera=fila["primera"],
        ultima=fila["ultima"],
        situacion=fila["situacion"],
        quienes=list(zip(fila["campeon"], fila["rol"], strict=True)),
        rol=fila["rol"],
        oro=fila["oro"],
        tiene=tiene,
        avance=avance,
        propias=np.stack([fila[propia] for propia in PROPIAS], axis=1).astype(np.float32),
        rivales=np.asarray(rivales).reshape(len(tiene), -1),
        real=np.searchsorted(objetos, fila["siguiente"]),
    )
