"""Catálogo de objetos de cada parche, a partir de los datos públicos de Data Dragon."""

import gzip
import re
from collections.abc import Iterable
from dataclasses import dataclass
from operator import attrgetter
from pathlib import Path

import httpx
from pydantic import BaseModel, Field, TypeAdapter

from item_race.config import RAIZ

DDRAGON = "https://ddragon.leagueoflegends.com"
CARPETA = RAIZ / "data" / "raw" / "ddragon"
GRIETA = "11"
PRECIO_MINIMO = 2000


class ParcheDesconocido(Exception):
    """El texto no es un parche o Data Dragon no lo tiene."""


@dataclass(frozen=True)
class Objeto:
    id: int
    nombre: str
    precio: int
    componentes: tuple[int, ...]


@dataclass(frozen=True)
class Catalogo:
    version: str
    objetos: dict[int, Objeto]  # todos los de la Grieta, también componentes y consumibles
    completados: dict[int, Objeto]
    transformaciones: dict[int, int]  # del objeto transformado al que se compró: de Muramana a Manamune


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
    componentes: list[int] = Field(default=[], alias="from")
    mejoras: list[int] = Field(default=[], alias="into")
    viene_de: int | None = Field(default=None, alias="specialRecipe")


class _Fichero(BaseModel):
    version: str
    data: dict[int, _ObjetoDeRiot]


def cargar(parche: str, carpeta: Path = CARPETA) -> Catalogo:
    """Catálogo de un parche. La primera vez descarga el fichero de Riot y lo guarda tal cual."""
    numero = _numero_de_cliente(parche)
    if guardado := next(carpeta.glob(f"item_{numero}.*.json.gz"), None):
        return interpretar(gzip.decompress(guardado.read_bytes()))
    version = _version_publicada(numero)
    contenido = _descargar(f"cdn/{version}/data/en_US/item.json")
    catalogo = interpretar(contenido)  # antes de guardar, para no conservar un fichero ilegible
    _guardar(carpeta / f"item_{version}.json.gz", contenido)
    return catalogo


def interpretar(contenido: bytes) -> Catalogo:
    """Lee un item.json y separa los objetos completados del resto."""
    fichero = _Fichero.model_validate_json(contenido)
    # Los identificadores de seis cifras son copias para otros modos de juego.
    grieta = {i: o for i, o in fichero.data.items() if i < 100_000 and o.maps.get(GRIETA)}
    se_compran = {i for i, o in grieta.items() if o.gold.purchasable}
    objetos = {i: Objeto(i, o.name, o.gold.total, tuple(o.componentes)) for i, o in grieta.items()}
    completados = {
        i: objetos[i]
        for i, o in grieta.items()
        if i in se_compran
        and o.componentes
        and o.gold.total >= PRECIO_MINIMO
        and "Boots" not in o.tags
        and se_compran.isdisjoint(o.mejoras)
    }
    transformaciones = {
        i: o.viene_de for i, o in grieta.items() if o.viene_de is not None and o.viene_de in completados
    }
    return Catalogo(fichero.version, objetos, completados, transformaciones)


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


def _numero_de_cliente(parche: str) -> str:
    """Los datos usan la numeración del cliente: lo que Riot anuncia como 26.24 es 16.24."""
    partes = re.match(r"([0-9]+)\.([0-9]+)(\.|$)", parche)
    if partes is None:
        raise ParcheDesconocido(f"«{parche}» no es un parche. Se escribe como 16.24 o 26.24")
    mayor, menor = int(partes[1]), int(partes[2])
    return f"{mayor - 10 if mayor >= 25 else mayor}.{menor}"


def _version_publicada(numero: str) -> str:
    versiones = TypeAdapter(list[str]).validate_json(_descargar("api/versions.json"))
    for version in versiones:
        if version.startswith(f"{numero}."):
            return version
    raise ParcheDesconocido(f"Data Dragon no tiene el parche {numero}. El último es {versiones[0]}")


def _guardar(destino: Path, contenido: bytes) -> None:
    """Escribe aparte y renombra, para que un corte no deje un fichero a medias."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".tmp")
    temporal.write_bytes(gzip.compress(contenido))
    temporal.replace(destino)


def _descargar(ruta: str) -> bytes:
    respuesta = httpx.get(f"{DDRAGON}/{ruta}", timeout=30)
    respuesta.raise_for_status()
    return respuesta.content
