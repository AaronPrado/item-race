"""Modelo del siguiente objeto: puntúa cada uno que el campeón aún no tiene y reparte el 100 % entre todos.

Cada candidato es una fila, con su precio, lo que falta para él, las frecuencias y los rivales. Unos árboles dicen
cómo de probable es cada uno por separado, y esas probabilidades se reparten para que sumen 1. Como el modelo no sabe
de qué objeto se trata, sino cómo es, puede puntuar también los que no ha visto nunca.
"""

import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from zlib import crc32

import duckdb
import joblib
import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier

from item_race import casos, frecuencias, tablas
from item_race import catalogo as catalogos
from item_race.baseline import ELEGIDOS as DEL_BASELINE
from item_race.baseline import elevar
from item_race.bloques import Inicio
from item_race.casos import Casos, repartir_peso
from item_race.catalogo import ATRIBUTOS, Catalogo
from item_race.config import RAIZ, SinModelo
from item_race.frecuencias import MEZCLA_JUNTOS, NUMEROS, TIPOS, Compras, Frecuencias, Objetos
from item_race.parches import numero_de_cliente
from item_race.situaciones import PROPIAS, Situaciones

CARPETA = RAIZ / "data" / "modelos"

DE_RIVALES = ("contra_todos", "contra_uno", "contra_linea", *(f"rivales_{tipo}" for tipo in TIPOS))
SIN_FRECUENCIA = (  # lo que no se sabe de un objeto que nadie ha completado todavía
    "frecuencia",
    "frecuencia_rol",
    "con_lo_que_tiene",
    "con_lo_que_tiene_rol",
    "baseline",
    "ventaja",
    "puesto",
    "contra_todos",
    "contra_uno",
    "contra_linea",
)
COLUMNAS = (
    *("frecuencia", "frecuencia_rol", "con_lo_que_tiene", "con_lo_que_tiene_rol", "datos"),
    *("precio", "avance", "parte", "falta", "sobra", "ventaja_parte", "empezados"),
    *("baseline", "ventaja", "puesto", "mejor_otro"),
    *("afinidad", "ventaja_afinidad", *ATRIBUTOS.values()),
    *("oro", "minuto", "numero", "rol"),
    *DE_RIVALES,
)

POR_COMPRA = 2  # filas de cada compra con las que se entrena
GRUPOS = 8  # en los que se reparten las partidas para que ninguna se vea a sí misma en las frecuencias
NUEVOS = 0.1  # parte de los objetos que se esconden en cada partida, para aprender a puntuar los no vistos
DESCARTES = 8  # cuántos objetos que no completó se ven por cada uno que sí, aproximadamente
A_LA_VEZ = 4000  # filas que se preparan de una vez
HILOS = 8
ARBOLES = {  # elegidos con la 16.22 y la 16.23
    "learning_rate": 0.25,
    "max_leaf_nodes": 31,
    "min_samples_leaf": 1000,
    "l2_regularization": 50.0,
}


@dataclass(frozen=True)
class Ajustes:
    """Lo que se elige midiendo."""

    peso: float  # cuánto cuenta una partida del parche actual por cada una de los anteriores
    arboles: int
    potencia: float = 1.0  # a la que se elevan las probabilidades; 1 si no se corrigen


ELEGIDOS = Ajustes(peso=2, arboles=250)


@dataclass(frozen=True)
class Ficha:
    """De dónde ha salido un modelo."""

    parche: str  # para el que se ha entrenado
    entrenado: str  # cuándo
    partidas: dict[str, int]  # cuántas de cada parche
    ajustes: Ajustes
    columnas: tuple[str, ...]
    scikit_learn: str  # un modelo solo se puede leer con la versión que lo escribió

    @property
    def total(self) -> int:
        return sum(self.partidas.values())


@dataclass(frozen=True)
class Modelo:
    ajustes: Ajustes
    columnas: tuple[str, ...]
    etiquetas: tuple[str, ...]  # las que conocen las frecuencias
    objetos: Objetos
    frecuencias: Frecuencias
    arboles: HistGradientBoostingClassifier
    equilibrio: float  # por cuánto se ha multiplicado el peso de los que no se completaron

    def para(self, catalogo: Catalogo) -> "Modelo":
        """El mismo, para predecir las partidas de otro parche, que puede tener objetos nuevos y otros precios."""
        objetos = Objetos.de(catalogo, self.etiquetas)
        return replace(self, objetos=objetos, frecuencias=self.frecuencias.recolocar(self.objetos.ids, objetos.ids))

    def probabilidades(self, situaciones: Situaciones) -> np.ndarray:
        """Una fila por situación, que suma 1. Los objetos que ya tiene quedan en cero."""
        return self.por_arboles(situaciones, (self.ajustes.arboles,))[0]

    def por_arboles(self, situaciones: Situaciones, cantidades: Sequence[int]) -> list[np.ndarray]:
        """Lo que predice con solo los primeros árboles, para cada cantidad."""
        libres = ~situaciones.tiene
        salidas = [np.zeros(libres.shape, np.float32) for _ in cantidades]

        def preparar(filas: np.ndarray) -> np.ndarray:
            matrices = _candidatos(situaciones.elegir(filas), self.objetos, self.frecuencias)
            return _apilar(matrices, self.columnas, np.nonzero(libres[filas]))

        trozos = np.array_split(np.arange(len(libres)), -(-len(libres) // A_LA_VEZ))
        with ThreadPoolExecutor(HILOS) as hilos:
            for desde in range(0, len(trozos), HILOS):  # no todos a la vez, que no caben en memoria
                estos = trozos[desde : desde + HILOS]
                filas = np.concatenate(estos)
                donde = np.nonzero(libres[filas])
                candidatos = np.concatenate(list(hilos.map(preparar, estos)))
                for salida, puntos in zip(salidas, self._puntuar(candidatos, cantidades), strict=True):
                    salida[filas[donde[0]], donde[1]] = puntos
        return [elevar(salida, self.ajustes.potencia) for salida in salidas]

    def _puntuar(self, candidatos: np.ndarray, cantidades: Sequence[int]) -> list[np.ndarray]:
        if tuple(cantidades) == (self.arboles.n_iter_,):
            return [self._desequilibrar(self.arboles.predict_proba(candidatos))]
        etapas = islice(enumerate(self.arboles.staged_predict_proba(candidatos), start=1), max(cantidades))
        return [self._desequilibrar(puntos) for n, puntos in etapas if n in cantidades]

    def _desequilibrar(self, puntos: np.ndarray) -> np.ndarray:
        """De la probabilidad con los dos grupos igualados a la de verdad."""
        no, si = puntos[:, 0], puntos[:, 1] * self.equilibrio
        return si / (si + no)


def entrenar(
    bd: duckdb.DuckDBPyConnection,
    partidas: Sequence[Inicio],
    parche: str,
    catalogo: Catalogo,
    ajustes: Ajustes,
    *,
    con_rivales: bool = True,
    sin_objetos: Sequence[int] = (),
) -> Modelo:
    """Lo ajusta con esas partidas para predecir las del parche, cuyo catálogo es el que se da.

    `sin_objetos` son los que se quitan, por su columna, como si nadie los hubiera completado nunca.
    """
    etiquetas = tuple(sorted({etiqueta for objeto in catalogo.completados.values() for etiqueta in objeto.etiquetas}))
    objetos = Objetos.de(catalogo, etiquetas)
    compras = frecuencias.leer(bd, partidas, catalogo)
    compras = compras.elegir(~np.isin(compras.objeto, sin_objetos))
    ejemplos = casos.cargar(bd, partidas, catalogo, por_compra=POR_COMPRA)
    columnas = tuple(columna for columna in COLUMNAS if con_rivales or columna not in DE_RIVALES)
    candidatos, acierta, peso = _ejemplos(ejemplos, compras, objetos, etiquetas, parche, ajustes.peso, columnas)
    # Solo se completa uno de cada cien candidatos. Con ese desequilibrio, los primeros árboles darían pasos tan grandes
    # que las probabilidades rebotarían de un árbol a otro. Se iguala el peso de los dos grupos y se deshace al predecir.
    equilibrio = 1.0 if acierta.all() else float(peso[acierta].sum() / peso[~acierta].sum())
    peso = np.where(acierta, peso, peso * equilibrio)
    arboles = HistGradientBoostingClassifier(
        max_iter=ajustes.arboles,
        early_stopping=False,  # apartaría filas al azar, también de partidas con las que entrena
        random_state=0,
        **ARBOLES,
    ).fit(candidatos, acierta, sample_weight=peso)
    todas = frecuencias.contar(compras, objetos, etiquetas, parche, ajustes.peso)
    return Modelo(ajustes, columnas, etiquetas, objetos, todas, arboles, equilibrio)


def _ejemplos(
    ejemplos: Casos,
    compras: Compras,
    objetos: Objetos,
    etiquetas: Sequence[str],
    parche: str,
    peso: float,
    columnas: Sequence[str],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Una fila por candidato, si fue el que completó y cuánto pesa.

    Las frecuencias de cada grupo de partidas salen de las demás, para que ninguna se vea a sí misma.
    """
    azar = np.random.default_rng(0)
    grupo = np.array([crc32(nombre.encode()) % GRUPOS for nombre in ejemplos.nombres])[ejemplos.partida]
    distintas, cual = np.unique(compras.partida, return_inverse=True)
    grupo_de_compra = np.array([crc32(nombre.encode()) % GRUPOS for nombre in distintas.tolist()], int)[cual]
    escondidos = azar.random((ejemplos.partidas, len(objetos.ids))) < NUEVOS
    disponibles = _disponibles(compras, ejemplos.parches, len(objetos.ids))
    quedan = np.isin(ejemplos.real, compras.objeto)  # los objetos que se han quitado tampoco pueden ser la respuesta
    vale = repartir_peso(ejemplos.compra) * np.where(ejemplos.parches == parche, peso, 1.0)[ejemplos.partida]

    def preparar(tarea: tuple[np.ndarray, Frecuencias, int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        filas, sin_ellas, semilla = tarea
        partida, real = ejemplos.partida[filas], ejemplos.real[filas]
        oculto = escondidos[partida] | ~sin_ellas.vistos
        matrices = _candidatos(ejemplos.elegir(filas), objetos, sin_ellas, oculto)
        # De los que no completó se ven sobre todo los que lo parecían. Cada uno pesa por todos los que representa.
        parecido = np.nan_to_num(np.exp(matrices["baseline"]))
        minimo = DESCARTES / len(objetos.ids) / 1.5
        probabilidad = np.clip(3 * DESCARTES * parecido + minimo, 0, 1)
        probabilidad = np.where(oculto, np.maximum(probabilidad, 0.3), probabilidad)
        probabilidad[ejemplos.tiene[filas] | ~disponibles[partida]] = 0
        probabilidad[np.arange(len(filas)), real] = 1
        fila, columna = np.nonzero(np.random.default_rng(semilla).random(probabilidad.shape) < probabilidad)
        return (
            _apilar(matrices, columnas, (fila, columna)),
            real[fila] == columna,
            (vale[filas][fila] / probabilidad[fila, columna]).astype(np.float32),
        )

    def tareas():
        for n in range(GRUPOS):
            filas = np.flatnonzero(quedan & (grupo == n))
            if len(filas):
                sin_ellas = frecuencias.contar(compras.elegir(grupo_de_compra != n), objetos, etiquetas, parche, peso)
                for trozo in np.array_split(filas, -(-len(filas) // A_LA_VEZ)):
                    yield trozo, sin_ellas, int(trozo[0])

    with ThreadPoolExecutor(HILOS) as hilos:
        candidatos, acierta, pesos = zip(*hilos.map(preparar, tareas()), strict=True)
    return np.concatenate(candidatos), np.concatenate(acierta), np.concatenate(pesos)


def _disponibles(compras: Compras, parches: np.ndarray, objetos: int) -> np.ndarray:
    """Qué objetos existían ya en cada partida: los que alguien ha completado en su parche o en uno anterior."""
    orden = {parche: n for n, parche in enumerate(dict.fromkeys(parches.tolist()))}  # las partidas van por fecha
    estreno = np.full(objetos, len(orden))
    np.minimum.at(estreno, compras.objeto, [orden.get(parche, 0) for parche in compras.parche.tolist()])
    return estreno <= np.array([orden[parche] for parche in parches.tolist()])[:, None]


def _candidatos(
    situaciones: Situaciones, objetos: Objetos, sabido: Frecuencias, oculto: np.ndarray | None = None
) -> dict[str, np.ndarray]:
    """Lo que se sabe de cada objeto en cada situación: una matriz por columna, con una fila por situación.

    Los que están ocultos se tratan como si nadie los hubiera completado nunca.
    """
    tiene, avance = situaciones.tiene, situaciones.avance
    forma = tiene.shape
    oculto = np.broadcast_to(~sabido.vistos, forma) if oculto is None else oculto
    campeon, rol, rivales = sabido.puestos(situaciones.quienes, situaciones.rivales)
    numero = np.minimum(tiene.sum(axis=1), NUMEROS - 1)
    minuto, oro, componentes = (situaciones.propias[:, [PROPIAS.index(p)]] for p in ("minuto", "oro", "componentes"))

    def repartir(frecuencia: np.ndarray, fuera: np.ndarray) -> np.ndarray:
        quedan = np.where(fuera, 0, frecuencia)
        return quedan / np.maximum(quedan.sum(axis=1, keepdims=True), 1e-12)

    de_campeon = sabido.campeon[campeon, rol, numero]
    frecuencia, frecuencia_rol = repartir(de_campeon, oculto), repartir(sabido.rol[rol, numero], oculto)
    parte = avance / objetos.precios
    baseline = repartir(frecuencia * np.maximum(parte, DEL_BASELINE.minimo), tiene)
    juntos, juntos_rol = _con_lo_que_tiene(tiene, campeon, rol, de_campeon, sabido)
    sin_nada = ~tiene.any(axis=1)
    afinidad = _parecido(sabido.gustos[campeon, rol], objetos.etiquetas)
    contra = sabido.rival[rivales]
    mayor = np.abs(contra).argmax(axis=1)[:, None]
    mejor_otro = _mejor_de_los_demas(baseline)
    with np.errstate(divide="ignore"):  # los ocultos y los que ya tiene están a cero, y no se usan
        log_frecuencia, log_rol, log_baseline = np.log(frecuencia), np.log(frecuencia_rol), np.log(baseline)
    juntos[sin_nada], juntos_rol[sin_nada] = log_frecuencia[sin_nada], log_rol[sin_nada]
    matrices = {
        "frecuencia": log_frecuencia,
        "frecuencia_rol": log_rol,
        "con_lo_que_tiene": juntos,
        "con_lo_que_tiene_rol": juntos_rol,
        "datos": sabido.partidas[campeon, rol, numero][:, None],
        "precio": objetos.precios,
        "avance": avance,
        "parte": parte,
        "falta": objetos.precios - avance - oro,
        "sobra": componentes - avance,  # lo que valen los componentes que no sirven para este
        "ventaja_parte": parte - _mejor_de_los_demas(np.where(tiene, -1, parte)),
        "empezados": (avance > 0).sum(axis=1)[:, None],
        "baseline": log_baseline,
        "ventaja": log_baseline - np.log(np.maximum(mejor_otro, 1e-12)),
        "puesto": np.argsort(np.argsort(-baseline, axis=1, kind="stable"), axis=1),
        "mejor_otro": mejor_otro,
        "afinidad": afinidad,
        "ventaja_afinidad": afinidad - np.where(tiene, 0, afinidad).max(axis=1, keepdims=True),
        "oro": oro,
        "minuto": minuto,
        "numero": numero[:, None],
        "rol": rol[:, None],
        "contra_todos": contra.sum(axis=1),
        "contra_uno": np.take_along_axis(contra, mayor, axis=1)[:, 0],
        "contra_linea": sabido.rival_de_linea[rivales[np.arange(len(rol)), rol]],
    }
    matrices |= {nombre: objetos.atributos[:, n] for n, nombre in enumerate(ATRIBUTOS.values())}
    estilo = sabido.estilo[rivales].mean(axis=1)
    matrices |= {f"rivales_{tipo}": estilo[:, [n]] for n, tipo in enumerate(TIPOS)}
    matrices |= {nombre: np.where(oculto, np.nan, matrices[nombre]) for nombre in SIN_FRECUENCIA}
    return {nombre: np.broadcast_to(matriz, forma) for nombre, matriz in matrices.items()}


def _con_lo_que_tiene(
    tiene: np.ndarray, campeon: np.ndarray, rol: np.ndarray, habitual: np.ndarray, sabido: Frecuencias
) -> tuple[np.ndarray, np.ndarray]:
    """El logaritmo de la frecuencia de quienes ya tenían lo mismo, de media entre los objetos que tiene."""
    suyos, de_rol = np.zeros(tiene.shape, np.float32), np.zeros(tiene.shape, np.float32)
    fila, objeto = np.nonzero(tiene)
    if len(fila):
        veces = sabido.juntos[campeon[fila], rol[fila], objeto]
        mezcladas = (veces + MEZCLA_JUNTOS * habitual[fila]) / (veces.sum(axis=1, keepdims=True) + MEZCLA_JUNTOS)
        filas, desde, cuantos = np.unique(fila, return_index=True, return_counts=True)
        for salida, frecuencia in ((suyos, mezcladas), (de_rol, sabido.juntos_rol[rol[fila], objeto])):
            logaritmo = np.log(np.maximum(frecuencia, 1e-12))
            salida[filas] = np.add.reduceat(logaritmo, desde) / cuantos[:, None]
    return suyos, de_rol


def _mejor_de_los_demas(valores: np.ndarray) -> np.ndarray:
    """Para cada objeto, el mayor valor de los otros de su fila."""
    segundo, primero = np.partition(valores, -2, axis=1)[:, -2:].T
    return np.where(valores == primero[:, None], segundo[:, None], primero[:, None])


def _parecido(gustos: np.ndarray, etiquetas: np.ndarray) -> np.ndarray:
    """Coseno entre lo que suele comprar cada campeón y para qué sirve cada objeto."""
    normas = np.linalg.norm(gustos, axis=1)[:, None] * np.linalg.norm(etiquetas, axis=1)
    return gustos @ etiquetas.T / np.maximum(normas, 1e-12)


def _apilar(
    matrices: dict[str, np.ndarray], columnas: Sequence[str], donde: tuple[np.ndarray, np.ndarray]
) -> np.ndarray:
    """Solo los candidatos que se piden, uno por fila."""
    return np.stack([matrices[columna][donde] for columna in columnas], axis=1).astype(np.float32)


def guardar(parche: str, origen: Path = tablas.CARPETA, carpeta: Path = CARPETA) -> Ficha:
    """Entrena con todas las partidas de las tablas y deja el modelo en un fichero, con su ficha al lado."""
    parche = numero_de_cliente(parche)
    with duckdb.connect() as bd:
        partidas = sorted(tablas.abrir(bd, origen))
        modelo = entrenar(bd, partidas, parche, catalogos.cargar(parche), ELEGIDOS)
    por_parche = dict.fromkeys((inicio.parche for inicio in partidas), 0)
    for inicio in partidas:
        por_parche[inicio.parche] += 1
    ficha = Ficha(
        parche=parche,
        entrenado=datetime.now(UTC).isoformat(timespec="seconds"),
        partidas=por_parche,
        ajustes=modelo.ajustes,
        columnas=modelo.columnas,
        scikit_learn=sklearn.__version__,
    )
    carpeta.mkdir(parents=True, exist_ok=True)
    temporal = carpeta / f"{parche}.temporal"
    joblib.dump(modelo, temporal, compress=3)
    temporal.replace(carpeta / f"{parche}.joblib")
    (carpeta / f"{parche}.json").write_text(
        json.dumps(asdict(ficha), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return ficha


def cargar(carpeta: Path = CARPETA, parche: str | None = None) -> tuple[Modelo, Ficha]:
    """El entrenado para ese parche o, si no hay, el del último parche que haya."""
    fichas = {fichero.stem: fichero for fichero in carpeta.glob("*.json")}
    if not fichas:
        raise SinModelo("Aún no hay ningún modelo. Se crea con «entrenar»")
    elegido = parche or ""
    if elegido not in fichas:
        elegido = max(fichas, key=lambda nombre: [int(n) for n in nombre.split(".")])
    datos = json.loads(fichas[elegido].read_text(encoding="utf-8"))
    ajustes, columnas = Ajustes(**datos["ajustes"]), tuple(datos["columnas"])
    ficha = Ficha(**datos | {"ajustes": ajustes, "columnas": columnas})
    if ficha.scikit_learn != sklearn.__version__:
        raise SinModelo(
            f"El modelo de la {elegido} es de scikit-learn {ficha.scikit_learn} y está instalada la "
            f"{sklearn.__version__}. Hay que repetir «entrenar {elegido}»"
        )
    return joblib.load(carpeta / f"{elegido}.joblib"), ficha
