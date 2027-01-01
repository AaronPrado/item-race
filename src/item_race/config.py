"""Claves de las API de Riot y GRID, y los errores que comparten varias órdenes."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

RAIZ = Path(__file__).resolve().parents[2]


class FaltaClave(Exception):
    """La clave no está ni en el entorno ni en `.env`."""


class ClaveRechazada(Exception):
    """La API no admite la clave."""


class ClaveEnUso(Exception):
    """Otro proceso pide datos con la misma clave, y entre los dos pasarían de sus límites."""


class SinModelo(Exception):
    """No hay ningún modelo entrenado que sirva."""


class Claves(BaseSettings):
    """Se leen del entorno o de `.env`. Son opcionales: cada parte exige solo la que usa."""

    model_config = SettingsConfigDict(
        env_file=RAIZ / ".env",
        env_ignore_empty=True,
        extra="ignore",
        # SecretStr no basta: si otro campo falla, el error muestra todos los valores leídos.
        hide_input_in_errors=True,
    )

    riot_api_key: SecretStr | None = None
    grid_api_key: SecretStr | None = None

    def exigir(self, nombre: Literal["riot_api_key", "grid_api_key"]) -> SecretStr:
        clave = getattr(self, nombre)
        if clave is None:
            raise FaltaClave(f"Falta {nombre.upper()} en .env")
        return clave
