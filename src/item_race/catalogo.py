"""Catálogo de objetos y campeones de cada parche, a partir de los datos públicos de Data Dragon."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from operator import attrgetter
from pathlib import Path

import httpx
from pydantic import BaseModel, Field, TypeAdapter

from item_race import crudos
from item_race.config import RAIZ
from item_race.parches import ParcheDesconocido, numero_de_cliente

DDRAGON = "https://ddragon.leagueoflegends.com"
CARPETA = RAIZ / "data" / "raw" / "ddragon"
GRIETA = "11"
PRECIO_MINIMO = 2000
ATRIBUTOS = {  # cómo los llama Riot y cómo se llaman aquí
    "FlatPhysicalDamageMod": "daño físico",
    "FlatMagicDamageMod": "poder de habilidad",
    "FlatArmorMod": "armadura",
    "FlatSpellBlockMod": "resistencia mágica",
    "FlatHPPoolMod": "vida",
    "FlatCritChanceMod": "crítico",
    "PercentAttackSpeedMod": "velocidad de ataque",
}
EN_PARTIDAS = {"Fiddlesticks": "FiddleSticks"}  # el único que las partidas de Riot escriben de otra manera


@dataclass(frozen=True)
class Objeto:
    id: int
    nombre: str
    precio: int
    componentes: tuple[int, ...]
    etiquetas: tuple[str, ...] = ()  # para qué sirve, según Riot
    atributos: tuple[float, ...] = (0.0,) * len(ATRIBUTOS)  # cuánto da de cada uno, en el orden de ATRIBUTOS


@dataclass(frozen=True)
class Catalogo:
    version: str
    objetos: dict[int, Objeto]  # todos los de la Grieta, también componentes y consumibles
    completados: dict[int, Objeto]
    usos: dict[int, frozenset[int]]  # de cada componente, los completados en los que entra, aunque no sea directamente
    transformaciones: dict[int, int]  # del objeto transformado al que se compró: de Muramana a Manamune
    nombres: frozenset[str]  # de todos los objetos del parche, también los que no son de la Grieta

    def cuenta(self, objeto: int) -> bool:
        """Si es un objeto completado o un componente de alguno."""
        return objeto in self.completados or objeto in self.usos

    def original(self, objeto: int) -> int:
        """El que se compró, si este es su transformación."""
        return self.transformaciones.get(objeto, objeto)

    def valor(self, objetos: Iterable[int]) -> int:
        return sum(self.objetos[objeto].precio for objeto in objetos)

    def gastar(self, objeto: int, inventario: list[int]) -> list[int]:
        """Quita del inventario lo que la tienda descuenta al comprar un objeto, y lo devuelve.

        Si falta un componente, descuenta los que lo forman.
        """
        gastados = []
        for componente in self.objetos[objeto].componentes:
            if componente in inventario:
                inventario.remove(componente)
                gastados.append(componente)
            else:
                gastados += self.gastar(componente, inventario)
        return gastados


@dataclass(frozen=True)
class Cambios:
    """Diferencias entre los objetos completados de dos parches, por orden alfabético."""

    altas: list[Objeto]
    bajas: list[Objeto]
    precios: list[tuple[Objeto, Objeto]]  # el mismo objeto, antes y después


class _Oro(BaseModel):
    total: int
    purchasable: bool


class _ObjetoDeRiot(BaseModel):
    name: str
    gold: _Oro
    maps: dict[str, bool]
    tags: list[str]
    stats: dict[str, float] = {}
    componentes: list[int] = Field(default=[], alias="from")
    mejoras: list[int] = Field(default=[], alias="into")
    viene_de: int | None = Field(default=None, alias="specialRecipe")


class _Fichero(BaseModel):
    version: str
    data: dict[int, _ObjetoDeRiot]


class _CampeonDeRiot(BaseModel):
    id: str
    name: str


class _FicheroDeCampeones(BaseModel):
    data: dict[str, _CampeonDeRiot]


def cargar(parche: str, carpeta: Path = CARPETA) -> Catalogo:
    return _cargar("item", interpretar, parche, carpeta)


def cargar_campeones(parche: str, carpeta: Path = CARPETA) -> dict[str, str]:
    """De cómo se llama cada campeón a cómo lo escriben las partidas de Riot: de Wukong a MonkeyKing."""
    return _cargar("champion", interpretar_campeones, parche, carpeta)


def _cargar[T](nombre: str, interpretar: Callable[[bytes], T], parche: str, carpeta: Path) -> T:
    """Lo que dice un fichero de Riot en un parche. La primera vez lo descarga y lo guarda tal cual."""
    numero = numero_de_cliente(parche)
    if guardado := next(carpeta.glob(f"{nombre}_{numero}.*.json.gz"), None):
        return interpretar(crudos.leer(guardado))
    version = _version_publicada(numero)
    contenido = _descargar(f"cdn/{version}/data/en_US/{nombre}.json")
    interpretado = interpretar(contenido)  # antes de guardar, para no conservar un fichero ilegible
    crudos.guardar(carpeta / f"{nombre}_{version}.json.gz", contenido)
    return interpretado


def interpretar_campeones(contenido: bytes) -> dict[str, str]:
    campeones = _FicheroDeCampeones.model_validate_json(contenido).data.values()
    return {campeon.name: EN_PARTIDAS.get(campeon.id, campeon.id) for campeon in campeones}


def interpretar(contenido: bytes) -> Catalogo:
    """Lee un item.json y separa los objetos completados del resto."""
    fichero = _Fichero.model_validate_json(contenido)
    # Los identificadores de seis cifras son copias para otros modos de juego.
    grieta = {i: o for i, o in fichero.data.items() if i < 100_000 and o.maps.get(GRIETA)}
    se_compran = {i for i, o in grieta.items() if o.gold.purchasable}
    objetos = {
        i: Objeto(
            i,
            o.name,
            o.gold.total,
            tuple(c for c in o.componentes if c in grieta),
            tuple(o.tags),
            tuple(o.stats.get(atributo, 0.0) for atributo in ATRIBUTOS),
        )
        for i, o in grieta.items()
    }
    completados = {
        i: objetos[i]
        for i, o in grieta.items()
        if i in se_compran
        and o.componentes
        and o.gold.total >= PRECIO_MINIMO
        and "Boots" not in o.tags
        and se_compran.isdisjoint(o.mejoras)
    }
    recetas = {i: _componentes(i, objetos) for i in completados}
    usos = {c: frozenset(i for i in completados if c in recetas[i]) for c in frozenset().union(*recetas.values())}
    # Shattered Armguard es un Seeker's Armguard ya usado. Riot no los relaciona, pero tienen la misma
    # receta y las mismas mejoras, y ninguna receta pide el usado.
    usados = {
        i: original
        for i, o in grieta.items()
        for original in usos
        if i not in usos
        and o.componentes
        and (o.componentes, o.mejoras) == (grieta[original].componentes, grieta[original].mejoras)
    }
    transformados = {i: o.viene_de for i, o in grieta.items() if o.viene_de is not None and o.viene_de in completados}
    nombres = frozenset(o.name for o in fichero.data.values())
    return Catalogo(fichero.version, objetos, completados, usos, transformados | usados, nombres)


def _componentes(objeto: int, objetos: dict[int, Objeto]) -> frozenset[int]:
    """Los de su receta, los de las recetas de estos y así hasta los básicos."""
    directos = objetos[objeto].componentes
    return frozenset(directos).union(*(_componentes(c, objetos) for c in directos))


def comparar(antes: Catalogo, despues: Catalogo) -> Cambios:
    viejos, nuevos = antes.completados, despues.completados
    comunes = _por_nombre(nuevos[i] for i in nuevos.keys() & viejos.keys())
    return Cambios(
        altas=_por_nombre(nuevos[i] for i in nuevos.keys() - viejos.keys()),
        bajas=_por_nombre(viejos[i] for i in viejos.keys() - nuevos.keys()),
        precios=[(viejos[o.id], o) for o in comunes if viejos[o.id].precio != o.precio],
    )


def _por_nombre(objetos: Iterable[Objeto]) -> list[Objeto]:
    return sorted(objetos, key=attrgetter("nombre"))


def _version_publicada(numero: str) -> str:
    versiones = TypeAdapter(list[str]).validate_json(_descargar("api/versions.json"))
    for version in versiones:
        if version.startswith(f"{numero}."):
            return version
    raise ParcheDesconocido(f"Data Dragon no tiene el parche {numero}. El último es {versiones[0]}")


def _descargar(ruta: str) -> bytes:
    respuesta = httpx.get(f"{DDRAGON}/{ruta}", timeout=30)
    respuesta.raise_for_status()
    return respuesta.content
