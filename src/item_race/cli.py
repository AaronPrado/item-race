"""Órdenes de consola: `uv run item-race <orden>`."""

import argparse
import sys
from collections.abc import Sequence
from operator import attrgetter

import httpx

from item_race.bloques import BloquesSolapados, PartidasInsuficientes
from item_race.catalogo import Catalogo, cargar, comparar
from item_race.config import ClaveEnUso, ClaveRechazada, Claves, FaltaClave, SinModelo
from item_race.descarga import descargar
from item_race.parches import ParcheDesconocido
from item_race.riot import Riot, RiotNoResponde
from item_race.tablas import InventariosIncorrectos, SinPartidas, procesar

ERRORES_CON_EXPLICACION = (
    ParcheDesconocido,
    FaltaClave,
    ClaveRechazada,
    ClaveEnUso,
    RiotNoResponde,
    SinPartidas,
    InventariosIncorrectos,
    PartidasInsuficientes,
    BloquesSolapados,
    SinModelo,
)


def main(argumentos: Sequence[str] | None = None) -> int:
    analizador = argparse.ArgumentParser(
        prog="item-race", description="Siguiente objeto de cada campeón en partidas de LoL."
    )
    ordenes = analizador.add_subparsers(metavar="orden", required=True)

    orden = ordenes.add_parser("catalogo", help="objetos completados de un parche, o qué cambia entre dos")
    orden.add_argument("parche", help="por ejemplo, 16.24")
    orden.add_argument("posterior", nargs="?", help="otro parche, para ver qué cambia del primero a este")
    orden.set_defaults(ejecutar=_catalogo)

    orden = ordenes.add_parser("descargar", help="clasificatorias de Riot de uno o varios parches")
    orden.add_argument("parches", nargs="+", metavar="parche", help="por ejemplo, 16.23 16.24")
    orden.add_argument("--partidas", type=int, default=2000, help="cuántas de cada parche (por defecto, 2000)")
    orden.set_defaults(ejecutar=_descargar)

    orden = ordenes.add_parser("procesar", help="convierte las partidas descargadas en tablas para entrenar")
    orden.add_argument("parches", nargs="+", metavar="parche", help="por ejemplo, 16.23 16.24")
    orden.set_defaults(ejecutar=_procesar)

    orden = ordenes.add_parser("evaluar", help="compara el modelo con el baseline en un parche y escribe el informe")
    orden.add_argument("parche", help="por ejemplo, 16.24; se entrena con los anteriores que haya en las tablas")
    orden.set_defaults(ejecutar=_evaluar)

    orden = ordenes.add_parser("entrenar", help="entrena con todas las partidas el modelo que usa «directo»")
    orden.add_argument("parche", help="el de las partidas que se van a predecir, por ejemplo, 16.24")
    orden.set_defaults(ejecutar=_entrenar)

    orden = ordenes.add_parser("directo", help="sigue las partidas profesionales de hoy y predice el siguiente objeto")
    orden.add_argument("--prueba", action="store_true", help="con las partidas viejas que GRID repite en bucle")
    orden.set_defaults(ejecutar=_directo)

    orden = ordenes.add_parser("pagina", help="abre la página que enseña lo que predice «directo»")
    orden.add_argument("--simulada", action="store_true", help="con una partida inventada, sin claves ni datos")
    orden.set_defaults(ejecutar=_pagina)

    opciones = analizador.parse_args(argumentos)
    try:
        opciones.ejecutar(opciones)
    except ERRORES_CON_EXPLICACION as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        print(f"Error al descargar {error.request.url}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cortado", file=sys.stderr)
        return 130
    return 0


def _descargar(opciones: argparse.Namespace) -> None:
    riot = Riot(Claves().exigir("riot_api_key"))
    descargar(riot, opciones.parches, opciones.partidas)
    print(f"Peticiones a Riot: {riot.peticiones}")


def _procesar(opciones: argparse.Namespace) -> None:
    procesar(opciones.parches)


def _evaluar(opciones: argparse.Namespace) -> None:
    from item_race import experimentos  # aquí, porque scikit-learn tarda un segundo y las demás órdenes no lo usan
    from item_race.informe import generar, ruta

    evaluacion = generar(opciones.parche)
    experimentos.registrar(evaluacion, ruta(evaluacion.parche))


def _entrenar(opciones: argparse.Namespace) -> None:
    from item_race.modelo import CARPETA, guardar  # aquí, por lo mismo

    ficha = guardar(opciones.parche)
    print(f"Entrenado con {ficha.total} clasificatorias, {ficha.partidas.get(ficha.parche, 0)} de la {ficha.parche}")
    print(f"Modelo en {CARPETA / ficha.parche}.joblib")


def _directo(opciones: argparse.Namespace) -> None:
    from item_race.directo import seguir  # aquí, por lo mismo
    from item_race.grid import DE_PRUEBA, PROFESIONALES, Grid

    grid = Grid(Claves().exigir("grid_api_key"))
    seguir(grid, DE_PRUEBA if opciones.prueba else PROFESIONALES)
    print(f"Peticiones a GRID: {grid.peticiones}")


def _pagina(opciones: argparse.Namespace) -> None:
    from item_race.pagina import abrir  # aquí, por lo mismo

    abrir(simulada=opciones.simulada)


def _catalogo(opciones: argparse.Namespace) -> None:
    catalogo = cargar(opciones.parche)
    if opciones.posterior:
        _mostrar_cambios(catalogo, cargar(opciones.posterior))
    else:
        _mostrar_completados(catalogo)


def _mostrar_completados(catalogo: Catalogo) -> None:
    print(f"Parche {catalogo.version}: {len(catalogo.completados)} objetos completados")
    for objeto in sorted(catalogo.completados.values(), key=attrgetter("nombre")):
        print(f"  {objeto.precio}  {objeto.nombre}")
    print(f"\nTransformaciones, que cuentan como el mismo objeto: {len(catalogo.transformaciones)}")
    for transformado, original in catalogo.transformaciones.items():
        print(f"  {catalogo.objetos[original].nombre} → {catalogo.objetos[transformado].nombre}")


def _mostrar_cambios(antes: Catalogo, despues: Catalogo) -> None:
    cambios = comparar(antes, despues)
    print(f"Del parche {antes.version} al {despues.version}")
    for titulo, objetos in (("Altas", cambios.altas), ("Bajas", cambios.bajas)):
        print(f"\n{titulo}: {len(objetos)}")
        for objeto in objetos:
            print(f"  {objeto.precio}  {objeto.nombre}")
    print(f"\nCambios de precio: {len(cambios.precios)}")
    for viejo, nuevo in cambios.precios:
        print(f"  {viejo.precio} → {nuevo.precio}  {nuevo.nombre}")
