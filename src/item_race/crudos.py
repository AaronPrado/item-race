"""Datos tal como llegan de cada fuente, comprimidos y sin modificar."""

import gzip
from pathlib import Path


def guardar(destino: Path, contenido: bytes) -> None:
    """Escribe aparte y renombra, para que un corte no deje un fichero a medias."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".tmp")
    temporal.write_bytes(gzip.compress(contenido))
    temporal.replace(destino)


def leer(ruta: Path) -> bytes:
    return gzip.decompress(ruta.read_bytes())
