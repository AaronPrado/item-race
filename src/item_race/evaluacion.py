"""Ajusta el baseline y mide cuánto acierta en partidas posteriores a todas las que ha usado."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path

import duckdb
import numpy as np

from item_race import casos, tablas
from item_race import catalogo as catalogos
from item_race.baseline import Ajustes, Cuenta, ajustar
from item_race.bloques import Bloques, Inicio, repartir
from item_race.calibracion import Calibracion, calibrar, mejor_potencia
from item_race.casos import Casos, Recuento, repartir_peso
from item_race.catalogo import Catalogo
from item_race.estado import ROLES
from item_race.metricas import Notas, Resumen, Tramo, curva, puntuar, remuestrear, resumir
from item_race.parches import numero_de_cliente

# Los valores entre los que se elige.
SIN_PESO = 1  # el parche actual cuenta como los demás: se prueba como referencia, pero no se elige
PESOS = (2, 3, 4, 6, 8)
MEZCLAS = (5, 10, 20)
MINIMOS = (0.0025, 0.005, 0.01)


@dataclass(frozen=True)
class Grupo:
    """Las métricas de una parte de los casos."""

    compras: int
    resumen: Resumen


@dataclass(frozen=True)
class Evaluacion:
    parche: str
    bloques: Bloques
    pruebas: dict[Ajustes, float]  # el log loss de cada combinación en el bloque de selección
    ajustes: Ajustes  # los elegidos
    calibracion: Calibracion
    recuento: Recuento  # del bloque de prueba
    con_el_parche: Grupo  # ajustado también con la primera mitad del parche que se mide
    sin_el_parche: Grupo  # solo con los anteriores
    por_momento: dict[str, Grupo]
    por_rol: dict[str, Grupo]
    por_parche: dict[str, Grupo]
    curva: list[Tramo]


def evaluar(parche: str, carpeta: Path = tablas.CARPETA) -> Evaluacion:
    """Mide en la segunda mitad del parche. Todo lo que se elige sale de los parches anteriores."""
    parche = numero_de_cliente(parche)
    with duckdb.connect() as bd:
        bloques = repartir(_abrir(bd, carpeta), parche)
        anterior = bloques.calibracion[0].parche
        catalogo = catalogos.cargar(anterior)

        cuentas = _contar(bd, bloques.ajuste, anterior)
        pruebas = _probar(cuentas, catalogo, casos.cargar(bd, bloques.seleccion, catalogo))
        ajustes = min((prueba for prueba in pruebas if prueba.peso != SIN_PESO), key=lambda prueba: pruebas[prueba])

        previos = casos.cargar(bd, bloques.calibracion, catalogo)
        calibracion, corregidas = calibrar(_predecir(cuentas, catalogo, ajustes, previos), previos)
        ajustes = replace(ajustes, potencia=calibracion.potencia)

        catalogo = catalogos.cargar(parche)
        nuevos = casos.cargar(bd, bloques.prueba, catalogo)
        anteriores = [*bloques.ajuste, *bloques.seleccion, *bloques.calibracion]
        con, sin = (
            puntuar(_predecir(_contar(bd, partidas, parche), catalogo, ajustes, nuevos), nuevos)
            for partidas in (anteriores + bloques.reajuste, anteriores)
        )

    veces = remuestrear(nuevos.partidas)
    con_el_parche = _agrupar(con, nuevos, veces)
    return Evaluacion(
        parche=parche,
        bloques=bloques,
        pruebas=pruebas,
        ajustes=ajustes,
        calibracion=calibracion,
        recuento=nuevos.recuento,
        con_el_parche=con_el_parche,
        sin_el_parche=_agrupar(sin, nuevos, veces),
        por_momento={
            "Al empezar": _agrupar(con, nuevos, veces, nuevos.primera),
            "Al final": _agrupar(con, nuevos, veces, nuevos.ultima),
        },
        por_rol={rol: _agrupar(con, nuevos, veces, nuevos.rol == rol) for rol in ROLES},
        por_parche={
            anterior: _agrupar(puntuar(corregidas, previos), previos, remuestrear(previos.partidas)),
            parche: con_el_parche,
        },
        curva=curva(con, nuevos, veces),
    )


def _abrir(bd: duckdb.DuckDBPyConnection, carpeta: Path) -> list[Inicio]:
    """Deja las tablas a mano como vistas y devuelve cuándo empezó cada partida."""
    for tabla in ("features", "completados"):
        ficheros = sorted((carpeta / tabla).glob("*.parquet"))
        if not ficheros:
            return []
        bd.read_parquet([str(fichero) for fichero in ficheros]).create_view(tabla)
    return [Inicio(*fila) for fila in bd.execute("SELECT DISTINCT fecha, partida, parche FROM features").fetchall()]


def _contar(bd: duckdb.DuckDBPyConnection, partidas: Sequence[Inicio], actual: str) -> list[Cuenta]:
    filas = bd.execute(
        """WITH ordenados AS (
            SELECT
                campeon, rol, objeto, parche,
                row_number() OVER (PARTITION BY partida, lado, rol ORDER BY ms, objeto) - 1 AS anteriores
            FROM completados
            WHERE partida IN (SELECT unnest($2))
        )
        SELECT campeon, rol, anteriores, objeto, parche = $1, count(*) FROM ordenados GROUP BY ALL ORDER BY ALL""",
        [actual, [inicio.partida for inicio in partidas]],
    ).fetchall()
    return [Cuenta(*fila) for fila in filas]


def _probar(cuentas: Sequence[Cuenta], catalogo: Catalogo, seleccion: Casos) -> dict[Ajustes, float]:
    """El log loss de cada combinación, ya con la potencia que mejor le va, porque así se usará."""
    # Muchas filas repiten situación y dan lo mismo. Con una de cada, que pese por todas, tarda cinco veces menos.
    _, unicas = np.unique(seleccion.situacion, return_index=True)
    peso = np.bincount(seleccion.situacion, repartir_peso(seleccion.compra))
    quienes = [seleccion.quienes[fila] for fila in unicas]
    tiene, avance, real = seleccion.tiene[unicas], seleccion.avance[unicas], seleccion.real[unicas]
    pruebas = {}
    for valores in product((SIN_PESO, *PESOS), MEZCLAS, MINIMOS):
        ajustes = Ajustes(*valores)
        probabilidades = ajustar(cuentas, catalogo, ajustes).probabilidades(quienes, tiene, avance)
        _, pruebas[ajustes] = mejor_potencia(probabilidades, real, peso)
    return pruebas


def _predecir(cuentas: Sequence[Cuenta], catalogo: Catalogo, ajustes: Ajustes, medidos: Casos) -> np.ndarray:
    return ajustar(cuentas, catalogo, ajustes).probabilidades(medidos.quienes, medidos.tiene, medidos.avance)


def _agrupar(notas: Notas, medidos: Casos, veces: np.ndarray, filas: np.ndarray | None = None) -> Grupo:
    compras = medidos.compra if filas is None else medidos.compra[filas]
    return Grupo(len(np.unique(compras)), resumir(notas, medidos, veces, filas))
