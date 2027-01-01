"""Lo que se completa en las clasificatorias: cada campeón, con cada objeto ya comprado y contra cada rival."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple

import duckdb
import numpy as np

from item_race.baseline import NUMEROS, SUELO
from item_race.bloques import Inicio
from item_race.catalogo import ATRIBUTOS, Catalogo
from item_race.estado import ROLES
from item_race.situaciones import Quien

# Cuántos objetos completados pesan tanto como lo habitual, cuando hay pocos datos de algo.
MEZCLA = 10  # de un campeón en un rol, según el número de objeto
MEZCLA_TOTAL = 5  # de un campeón en un rol, con todos sus objetos
MEZCLA_JUNTOS = 5  # de un campeón que ya tiene cierto objeto
MEZCLA_JUNTOS_ROL = 20  # de un rol en el que ya se tiene cierto objeto
MEZCLA_RIVAL = 20  # de los que juegan contra un campeón

DESCONOCIDO = ""  # un campeón sin partidas: se usa lo habitual en su rol
TIPOS = ("habilidad", "físico", "defensa", "crítico")  # de lo que compra cada campeón, para describir a los rivales


@dataclass(frozen=True)
class Objetos:
    """Lo que dice el catálogo de cada objeto completado, por orden de identificador."""

    ids: np.ndarray
    precios: np.ndarray
    etiquetas: np.ndarray  # una columna por etiqueta: 1 si la tiene
    atributos: np.ndarray  # una columna por cada uno de ATRIBUTOS

    @classmethod
    def de(cls, catalogo: Catalogo, etiquetas: Sequence[str]) -> "Objetos":
        objetos = [catalogo.completados[objeto] for objeto in sorted(catalogo.completados)]
        return cls(
            np.array([objeto.id for objeto in objetos]),
            np.array([objeto.precio for objeto in objetos], np.float32),
            np.array([[etiqueta in objeto.etiquetas for etiqueta in etiquetas] for objeto in objetos], np.float32),
            np.array([objeto.atributos for objeto in objetos], np.float32).reshape(-1, len(ATRIBUTOS)),
        )


@dataclass(frozen=True)
class Compras:
    """Los objetos completados en unas partidas, uno por fila."""

    nombres: np.ndarray  # los campeones, por orden; el primero es DESCONOCIDO
    partida: np.ndarray  # su identificador
    parche: np.ndarray
    campeon: np.ndarray  # su posición en `nombres`
    rol: np.ndarray  # su posición en ROLES
    numero: np.ndarray  # cuántos había completado antes, hasta NUMEROS - 1
    objeto: np.ndarray  # su columna
    previos: np.ndarray  # matriz: los que ya había completado
    rivales: np.ndarray  # matriz: los cinco campeones enemigos, por su posición en `nombres`

    def elegir(self, cuales: np.ndarray) -> "Compras":
        return replace(
            self,
            partida=self.partida[cuales],
            parche=self.parche[cuales],
            campeon=self.campeon[cuales],
            rol=self.rol[cuales],
            numero=self.numero[cuales],
            objeto=self.objeto[cuales],
            previos=self.previos[cuales],
            rivales=self.rivales[cuales],
        )


def leer(bd: duckdb.DuckDBPyConnection, partidas: Iterable[Inicio], catalogo: Catalogo) -> Compras:
    """Las de esas partidas, a partir de las vistas `features` y `completados`.

    No cuentan los objetos que ya no están en el catálogo, que es el del parche que se predice.
    """
    objetos = sorted(catalogo.completados)
    bd.execute(
        """CREATE OR REPLACE TEMP TABLE compras AS
        WITH enfrentados AS (
            SELECT partida, lado, rol, any_value(rivales) AS rivales
            FROM features WHERE partida IN (SELECT unnest($1)) GROUP BY ALL
        ), ordenados AS (
            SELECT
                fecha, partida, parche, lado, rol, campeon, objeto,
                row_number() OVER una - 1 AS numero,
                list(objeto) OVER (una ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS previos
            FROM completados WHERE partida IN (SELECT unnest($1))
            WINDOW una AS (PARTITION BY partida, lado, rol ORDER BY ms, objeto)
        )
        SELECT row_number() OVER (ORDER BY fecha, partida, lado, rol, numero) - 1 AS fila, *
        FROM ordenados JOIN enfrentados USING (partida, lado, rol)
        WHERE list_contains($2, objeto)""",
        [[inicio.partida for inicio in partidas], objetos],
    )
    fila = bd.execute("SELECT partida, parche, campeon, rol, numero, objeto FROM compras ORDER BY fila").fetchnumpy()
    rivales = np.asarray(bd.execute("SELECT unnest(rivales) AS c FROM compras ORDER BY fila").fetchnumpy()["c"], str)
    antes = bd.execute(
        "SELECT * FROM (SELECT fila, unnest(previos) AS objeto FROM compras) WHERE list_contains($1, objeto)",
        [objetos],
    ).fetchnumpy()
    campeones = np.asarray(fila["campeon"], str)
    nombres = np.unique(np.concatenate([[DESCONOCIDO], campeones, rivales]))
    previos = np.zeros((len(campeones), len(objetos)), bool)
    previos[antes["fila"], np.searchsorted(objetos, antes["objeto"])] = True
    return Compras(
        nombres=nombres,
        partida=np.asarray(fila["partida"], str),
        parche=np.asarray(fila["parche"], str),
        campeon=np.searchsorted(nombres, campeones),
        rol=np.array([ROLES.index(rol) for rol in fila["rol"]], int),
        numero=np.minimum(fila["numero"], NUMEROS - 1),
        objeto=np.searchsorted(objetos, fila["objeto"]),
        previos=previos,
        rivales=np.searchsorted(nombres, rivales).reshape(len(campeones), len(ROLES)),
    )


class Puestos(NamedTuple):
    """Quién juega en cada situación, con números."""

    campeon: np.ndarray
    rol: np.ndarray
    rivales: np.ndarray


@dataclass(frozen=True)
class Frecuencias:
    """La última dimensión de cada matriz son los objetos, y las primeras dicen de qué son las frecuencias."""

    nombres: np.ndarray  # los campeones, como en Compras
    vistos: np.ndarray  # si alguien ha completado ese objeto
    partidas: np.ndarray  # [campeón, rol, número] cuántos objetos ha completado; sin la dimensión de los objetos
    campeon: np.ndarray  # [campeón, rol, número]
    rol: np.ndarray  # [rol, número]
    juntos: np.ndarray  # [campeón, rol, objeto que ya tiene] cuántas veces, sin repartir
    juntos_rol: np.ndarray  # [rol, objeto que ya tiene]
    rival: np.ndarray  # [campeón enemigo] logaritmo de cuántas veces más de lo esperado se completa contra él
    rival_de_linea: np.ndarray  # lo mismo, si es el de línea
    estilo: np.ndarray  # [campeón, TIPOS] qué parte de lo que compra es de cada tipo
    gustos: np.ndarray  # [campeón, rol, etiqueta] cuánto compra de cada etiqueta

    def puestos(self, quienes: Sequence[Quien], rivales: np.ndarray) -> Puestos:
        posicion = {nombre: n for n, nombre in enumerate(self.nombres.tolist())}
        nadie = posicion[DESCONOCIDO]
        return Puestos(
            np.array([posicion.get(campeon, nadie) for campeon, _ in quienes]),
            np.array([ROLES.index(rol) for _, rol in quienes]),
            np.array([[posicion.get(rival, nadie) for rival in suyos] for suyos in rivales.tolist()]),
        )

    def recolocar(self, antes: np.ndarray, despues: np.ndarray) -> "Frecuencias":
        """Las mismas, con los objetos de otro catálogo. Los que no estaban quedan como no vistos."""
        if np.array_equal(antes, despues):
            return self
        comunes, de, a = np.intersect1d(antes, despues, return_indices=True)

        def mover(matriz: np.ndarray, vacio: float = 0) -> np.ndarray:
            nueva = np.full((*matriz.shape[:-1], len(despues)), vacio, matriz.dtype)
            nueva[..., a] = matriz[..., de]
            return nueva

        def mover_dos(matriz: np.ndarray) -> np.ndarray:
            return np.swapaxes(mover(np.swapaxes(mover(matriz), -1, -2)), -1, -2)

        # Con un objeto que nadie tenía antes, lo habitual es lo de siempre en el rol.
        juntos_rol = mover_dos(self.juntos_rol)
        nuevos = np.setdiff1d(np.arange(len(despues)), a)
        juntos_rol[:, nuevos] = mover(self.rol).mean(axis=1)[:, None]
        return replace(
            self,
            vistos=mover(self.vistos) if len(comunes) else np.zeros(len(despues), bool),
            campeon=mover(self.campeon),
            rol=mover(self.rol),
            juntos=mover_dos(self.juntos),
            juntos_rol=juntos_rol,
            rival=mover(self.rival),
            rival_de_linea=mover(self.rival_de_linea),
        )


def contar(compras: Compras, objetos: Objetos, etiquetas: Sequence[str], actual: str, peso: float) -> Frecuencias:
    """Las frecuencias de esas compras. Cada una del parche actual cuenta como `peso` de las demás."""
    campeones, roles, n = len(compras.nombres), len(ROLES), len(objetos.ids)
    vale = np.where(compras.parche == actual, peso, 1.0)
    campeon, rol, numero, objeto = compras.campeon, compras.rol, compras.numero, compras.objeto

    del_rol = np.full((roles, NUMEROS, n), SUELO)
    np.add.at(del_rol, (rol, numero, objeto), vale)
    del_campeon = np.zeros((campeones, roles, NUMEROS, n))
    np.add.at(del_campeon, (campeon, rol, numero, objeto), vale)
    por_rol = _repartir(del_rol)
    partidas = del_campeon.sum(axis=-1)
    por_campeon = _mezclar(del_campeon, por_rol, MEZCLA)
    rol_total = _repartir(del_rol.sum(axis=1))
    total = _mezclar(del_campeon.sum(axis=2), rol_total, MEZCLA_TOTAL)

    fila, tenia = np.nonzero(compras.previos)
    juntos = np.zeros((campeones, roles, n, n), np.float32)
    np.add.at(juntos, (campeon[fila], rol[fila], tenia, objeto[fila]), vale[fila])

    # Lo esperado es lo que suele completar cada uno, sin mirar contra quién juega.
    esperado = _repartir(np.where(compras.previos, 0, por_campeon[campeon, rol, numero])) * vale[:, None]
    observado = np.zeros_like(esperado)
    observado[np.arange(len(objeto)), objeto] = vale
    enemigos = compras.rivales
    de_linea = enemigos[np.arange(len(rol)), rol]
    contra = _comparar([(enemigos[:, k], observado, esperado) for k in range(roles)], campeones)
    contra_linea = _comparar([(de_linea, observado, esperado)], campeones)

    tipos = _tipos(objetos, etiquetas)
    comprado = del_campeon.sum(axis=(1, 2))
    return Frecuencias(
        nombres=compras.nombres,
        vistos=np.bincount(objeto, minlength=n) > 0,
        partidas=partidas.astype(np.float32),
        campeon=por_campeon.astype(np.float32),
        rol=por_rol.astype(np.float32),
        juntos=juntos,
        juntos_rol=_mezclar(juntos.sum(axis=0), rol_total[:, None], MEZCLA_JUNTOS_ROL).astype(np.float32),
        rival=contra,
        rival_de_linea=contra_linea,
        estilo=((comprado @ tipos + 2 * tipos.mean(axis=0)) / (comprado.sum(axis=1, keepdims=True) + 2)).astype(
            np.float32
        ),
        gustos=(total @ objetos.etiquetas).astype(np.float32),
    )


def _comparar(grupos: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray]], campeones: int) -> np.ndarray:
    """De cada rival, el logaritmo de lo observado entre lo esperado, que es cero si juega poca gente contra él."""
    visto = np.zeros((campeones, grupos[0][1].shape[1]))
    previsto = np.zeros_like(visto)
    for rival, observado, esperado in grupos:
        orden = np.argsort(rival, kind="stable")
        quien, desde = np.unique(rival[orden], return_index=True)
        if len(quien):
            visto[quien] += np.add.reduceat(observado[orden], desde)
            previsto[quien] += np.add.reduceat(esperado[orden], desde)
    return np.log((visto + MEZCLA_RIVAL) / (previsto + MEZCLA_RIVAL)).astype(np.float32)


def _tipos(objetos: Objetos, etiquetas: Sequence[str]) -> np.ndarray:
    """Una columna por cada uno de TIPOS. Defensivo es el que protege y no da daño."""

    def tiene(*buscadas: str) -> np.ndarray:
        cuales = [n for n, etiqueta in enumerate(etiquetas) if etiqueta in buscadas]
        return objetos.etiquetas[:, cuales].any(axis=1)

    habilidad, fisico = tiene("SpellDamage"), tiene("Damage")
    defensa = tiene("Health", "Armor", "MagicResist") & ~habilidad & ~fisico
    return np.stack([habilidad, fisico, defensa, tiene("CriticalStrike")], axis=1).astype(float)


def _repartir(veces: np.ndarray) -> np.ndarray:
    return veces / np.maximum(veces.sum(axis=-1, keepdims=True), 1e-12)


def _mezclar(veces: np.ndarray, habitual: np.ndarray, mezcla: float) -> np.ndarray:
    return (veces + mezcla * habitual) / (veces.sum(axis=-1, keepdims=True) + mezcla)
