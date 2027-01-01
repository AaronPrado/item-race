"""Ajusta el modelo y el baseline, y mide cuánto aciertan en partidas posteriores a todas las que han usado."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from typing import NamedTuple

import duckdb
import numpy as np

from item_race import casos, modelo, tablas
from item_race import catalogo as catalogos
from item_race.baseline import Ajustes, Cuenta, ajustar, contar
from item_race.bloques import Bloques, Inicio, repartir
from item_race.calibracion import Calibracion, calibrar, mejor_potencia
from item_race.casos import Casos, Recuento, repartir_peso
from item_race.catalogo import Catalogo
from item_race.estado import ROLES
from item_race.metricas import Notas, Resumen, Tramo, curva, puntuar, remuestrear, resumir
from item_race.parches import numero_de_cliente

# Los valores entre los que se elige, primero del baseline y después del modelo.
SIN_PESO = 1  # el parche actual cuenta como los demás: se prueba como referencia, pero no se elige
PESOS = (2, 3, 4, 6, 8)
MEZCLAS = (5, 10, 20)
MINIMOS = (0.0025, 0.005, 0.01)
PESOS_DEL_MODELO = (2, 4, 8)
ARBOLES = (100, 175, 250)  # con más apenas mejora, y predecir tarda en proporción
FILAS_PARA_ELEGIR = 2  # de cada compra; con todas tarda cuatro veces más

NO_VISTOS = 8  # los objetos más completados, que se quitan del entrenamiento como si aún no existieran
TANDAS = 2  # en las que se quitan, para que no falten todos a la vez


@dataclass(frozen=True)
class Grupo:
    """Las métricas de una parte de los casos."""

    compras: int
    resumen: Resumen


class Pareja(NamedTuple):
    """Los dos, medidos en los mismos casos."""

    modelo: Grupo
    baseline: Grupo


@dataclass(frozen=True)
class NoVistos:
    """Qué pasa si se quitan del entrenamiento unos objetos, como si aún no existieran."""

    objetos: list[str]
    sin_verlos: Pareja  # cuando el siguiente es uno de ellos
    habiendolos_visto: Pareja  # en esos mismos casos, con el entrenamiento completo
    resto: Pareja  # cuando el siguiente es otro: apostar siempre por lo nuevo saldría mal aquí
    resto_habiendolos_visto: Pareja


@dataclass(frozen=True)
class Evaluacion:
    parche: str
    bloques: Bloques
    pruebas: dict[modelo.Ajustes, float]  # el log loss de cada combinación en el bloque de selección
    ajustes: modelo.Ajustes  # los elegidos
    ajustes_del_baseline: Ajustes
    calibracion: Calibracion
    recuento: Recuento  # del bloque de prueba
    general: Pareja
    sin_rivales: Grupo  # el modelo, entrenado sin saber contra quién juega cada uno
    sin_el_parche: Grupo  # el modelo, entrenado solo con los parches anteriores
    no_vistos: NoVistos
    por_momento: dict[str, Pareja]
    por_rol: dict[str, Pareja]
    por_parche: dict[str, Grupo]
    curva: list[Tramo]


def evaluar(parche: str, carpeta: Path = tablas.CARPETA, avisar: Callable[[str], None] = print) -> Evaluacion:
    """Mide en la segunda mitad del parche. Todo lo que se elige sale de los parches anteriores."""
    parche = numero_de_cliente(parche)
    with duckdb.connect() as bd:
        bloques = repartir(tablas.abrir(bd, carpeta), parche)
        anterior = bloques.calibracion[0].parche
        catalogo = catalogos.cargar(anterior)
        cuentas = contar(bd, bloques.ajuste, anterior)
        previos = casos.cargar(bd, bloques.calibracion, catalogo)
        del_baseline = _ajustar_baseline(cuentas, catalogo, casos.cargar(bd, bloques.seleccion, catalogo), previos)

        avisar("Eligiendo los ajustes del modelo")
        pruebas, elegido = _elegir_modelo(bd, bloques, anterior, catalogo)
        avisar("Calibrando")
        previos = casos.cargar(bd, bloques.calibracion, catalogo, por_compra=FILAS_PARA_ELEGIR)
        calibracion, corregidas = calibrar(elegido.probabilidades(previos), previos)
        ajustes = replace(elegido.ajustes, potencia=calibracion.potencia)

        catalogo = catalogos.cargar(parche)
        nuevos = casos.cargar(bd, bloques.prueba, catalogo)
        anteriores = [*bloques.ajuste, *bloques.seleccion, *bloques.calibracion]
        todas = anteriores + bloques.reajuste
        avisar("Midiendo el modelo en la prueba")
        notas = puntuar(modelo.entrenar(bd, todas, parche, catalogo, ajustes).probabilidades(nuevos), nuevos)
        avisar("Midiéndolo sin la composición rival")
        sin_rivales = modelo.entrenar(bd, todas, parche, catalogo, ajustes, con_rivales=False)
        notas_sin_rivales = puntuar(sin_rivales.probabilidades(nuevos), nuevos)
        avisar(f"Midiéndolo sin partidas de la {parche}")
        sin_parche = modelo.entrenar(bd, anteriores, parche, catalogo, ajustes)
        notas_sin_parche = puntuar(sin_parche.probabilidades(nuevos), nuevos)
        cuentas = contar(bd, todas, parche)
        notas_del_baseline = puntuar(ajustar(cuentas, catalogo, del_baseline).probabilidades(nuevos), nuevos)
        avisar("Midiéndolo con objetos que no ha visto")
        columnas, sin_verlos = _sin_ver(bd, todas, parche, catalogo, ajustes, cuentas, del_baseline, nuevos)

    veces = remuestrear(nuevos.partidas)

    def comparar(filas: np.ndarray | None = None) -> Pareja:
        return Pareja(_agrupar(notas, nuevos, veces, filas), _agrupar(notas_del_baseline, nuevos, veces, filas))

    suyas = np.isin(nuevos.real, columnas)
    objetos = [catalogo.completados[objeto].nombre for objeto in sorted(catalogo.completados)]
    general = comparar()
    return Evaluacion(
        parche=parche,
        bloques=bloques,
        pruebas=pruebas,
        ajustes=ajustes,
        ajustes_del_baseline=del_baseline,
        calibracion=calibracion,
        recuento=nuevos.recuento,
        general=general,
        sin_rivales=_agrupar(notas_sin_rivales, nuevos, veces),
        sin_el_parche=_agrupar(notas_sin_parche, nuevos, veces),
        no_vistos=NoVistos(
            objetos=[objetos[columna] for columna in columnas],
            sin_verlos=Pareja(*(_agrupar(unas, nuevos, veces, suyas) for unas in sin_verlos)),
            habiendolos_visto=comparar(suyas),
            resto=Pareja(*(_agrupar(unas, nuevos, veces, ~suyas) for unas in sin_verlos)),
            resto_habiendolos_visto=comparar(~suyas),
        ),
        por_momento={"Al empezar": comparar(nuevos.primera), "Al final": comparar(nuevos.ultima)},
        por_rol={rol: comparar(nuevos.rol == rol) for rol in ROLES},
        por_parche={
            anterior: _agrupar(puntuar(corregidas, previos), previos, remuestrear(previos.partidas)),
            parche: general.modelo,
        },
        curva=curva(notas, nuevos, veces),
    )


def _ajustar_baseline(cuentas: Sequence[Cuenta], catalogo: Catalogo, seleccion: Casos, previos: Casos) -> Ajustes:
    """Los mejores en el bloque de selección, con la potencia que sale del de calibración."""
    pruebas = _probar(cuentas, catalogo, seleccion)
    ajustes = min((prueba for prueba in pruebas if prueba.peso != SIN_PESO), key=lambda prueba: pruebas[prueba])
    calibracion, _ = calibrar(ajustar(cuentas, catalogo, ajustes).probabilidades(previos), previos)
    return replace(ajustes, potencia=calibracion.potencia)


def _elegir_modelo(
    bd: duckdb.DuckDBPyConnection, bloques: Bloques, parche: str, catalogo: Catalogo
) -> tuple[dict[modelo.Ajustes, float], modelo.Modelo]:
    """El log loss de cada peso y número de árboles en el bloque de selección, y el mejor modelo."""
    seleccion = casos.cargar(bd, bloques.seleccion, catalogo, por_compra=FILAS_PARA_ELEGIR)
    vale, filas = repartir_peso(seleccion.compra), np.arange(len(seleccion.real))
    pruebas: dict[modelo.Ajustes, float] = {}
    mejor = None
    for peso in (SIN_PESO, *PESOS_DEL_MODELO):
        uno = modelo.entrenar(bd, bloques.ajuste, parche, catalogo, modelo.Ajustes(peso, max(ARBOLES)))
        for arboles, probabilidades in zip(ARBOLES, uno.por_arboles(seleccion, ARBOLES), strict=True):
            ajustes = modelo.Ajustes(peso, arboles)
            perdida = -np.log(probabilidades[filas, seleccion.real])
            pruebas[ajustes] = float(np.average(perdida, weights=vale))
            if peso != SIN_PESO and (mejor is None or pruebas[ajustes] < pruebas[mejor.ajustes]):
                mejor = replace(uno, ajustes=ajustes)
    assert mejor is not None  # siempre hay algún peso entre los que elegir
    return pruebas, mejor


def _sin_ver(
    bd: duckdb.DuckDBPyConnection,
    partidas: Sequence[Inicio],
    parche: str,
    catalogo: Catalogo,
    ajustes: modelo.Ajustes,
    cuentas: Sequence[Cuenta],
    del_baseline: Ajustes,
    medidos: Casos,
) -> tuple[list[int], tuple[Notas, Notas]]:
    """Las columnas de los objetos más completados, y cómo salen el modelo y el baseline si no los han visto.

    Si el siguiente es uno de ellos, la fila se mide en la tanda que lo quita. Las demás se reparten por partidas.
    """
    objetos = sorted(catalogo.completados)
    veces = np.zeros(len(objetos))
    for cuenta in cuentas:
        if cuenta.objeto in catalogo.completados:
            veces[objetos.index(cuenta.objeto)] += cuenta.veces
    elegidas = np.argsort(-veces, kind="stable")[:NO_VISTOS].tolist()
    salidas = [np.empty(medidos.tiene.shape, np.float32) for _ in range(2)]
    tanda_de = medidos.partida % TANDAS
    for puesto, columna in enumerate(elegidas):
        tanda_de[medidos.real == columna] = puesto % TANDAS
    for tanda in range(TANDAS):
        quitadas = elegidas[tanda::TANDAS]
        filas = np.flatnonzero(tanda_de == tanda)
        if not len(filas):
            continue
        suyas = medidos.elegir(filas)
        sin_verlos = modelo.entrenar(bd, partidas, parche, catalogo, ajustes, sin_objetos=quitadas)
        fuera = {objetos[columna] for columna in quitadas}
        quedan = [cuenta for cuenta in cuentas if cuenta.objeto not in fuera]
        salidas[0][filas] = sin_verlos.probabilidades(suyas)
        salidas[1][filas] = ajustar(quedan, catalogo, del_baseline).probabilidades(suyas)
    return elegidas, (puntuar(salidas[0], medidos), puntuar(salidas[1], medidos))


def _probar(cuentas: Sequence[Cuenta], catalogo: Catalogo, seleccion: Casos) -> dict[Ajustes, float]:
    """El log loss de cada combinación, ya con la potencia que mejor le va, porque así se usará."""
    # Muchas filas repiten situación y dan lo mismo. Con una de cada, que pese por todas, tarda cinco veces menos.
    _, unicas = np.unique(seleccion.situacion, return_index=True)
    peso = np.bincount(seleccion.situacion, repartir_peso(seleccion.compra))
    distintas, real = seleccion.elegir(unicas), seleccion.real[unicas]
    pruebas = {}
    for valores in product((SIN_PESO, *PESOS), MEZCLAS, MINIMOS):
        ajustes = Ajustes(*valores)
        probabilidades = ajustar(cuentas, catalogo, ajustes).probabilidades(distintas)
        _, pruebas[ajustes] = mejor_potencia(probabilidades, real, peso)
    return pruebas


def _agrupar(notas: Notas, medidos: Casos, veces: np.ndarray, filas: np.ndarray | None = None) -> Grupo:
    compras = medidos.compra if filas is None else medidos.compra[filas]
    return Grupo(len(np.unique(compras)), resumir(notas, medidos, veces, filas))
