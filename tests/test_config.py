"""Las claves se cargan de `.env` y no aparecen al imprimirlas ni en los errores."""

import pytest
from pydantic import ValidationError

from item_race.config import Claves, FaltaClave


@pytest.fixture(autouse=True)
def entorno_sin_claves(monkeypatch):
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    monkeypatch.delenv("GRID_API_KEY", raising=False)


@pytest.fixture
def env(tmp_path):
    fichero = tmp_path / ".env"
    fichero.write_text("RIOT_API_KEY=secreto-riot\nGRID_API_KEY=\nOTRA=secreto-otra\n")
    return fichero


def test_lee_la_clave_de_env(env):
    assert Claves(_env_file=env).exigir("riot_api_key").get_secret_value() == "secreto-riot"


def test_el_entorno_manda_sobre_env(env, monkeypatch):
    monkeypatch.setenv("RIOT_API_KEY", "secreto-entorno")
    assert Claves(_env_file=env).exigir("riot_api_key").get_secret_value() == "secreto-entorno"


def test_sin_env_solo_falla_al_exigir_la_clave():
    claves = Claves(_env_file=None)
    with pytest.raises(FaltaClave, match="RIOT_API_KEY"):
        claves.exigir("riot_api_key")


def test_una_clave_vacia_cuenta_como_que_falta(env):
    with pytest.raises(FaltaClave, match="GRID_API_KEY"):
        Claves(_env_file=env).exigir("grid_api_key")


def test_las_claves_no_se_imprimen(env):
    claves = Claves(_env_file=env)
    impreso = f"{claves!r} {claves} {claves.riot_api_key} {claves.model_dump()} {claves.model_dump_json()}"
    assert "secreto" not in impreso


def test_un_error_de_validacion_no_muestra_las_claves(env):
    class ConRegion(Claves):
        region: str

    with pytest.raises(ValidationError) as error:
        ConRegion(_env_file=env)
    assert "secreto" not in str(error.value)
