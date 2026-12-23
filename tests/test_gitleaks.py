"""gitleaks detecta las claves de Riot y de GRID con las reglas de `.gitleaks.toml`."""

import json
import random
import shutil
import string
import subprocess
from uuid import UUID

import pytest

from item_race.config import RAIZ

GITLEAKS = shutil.which("gitleaks") or ""
pytestmark = pytest.mark.skipif(not GITLEAKS, reason="gitleaks no está en el PATH; GitHub Actions sí lo instala")

# Se generan al vuelo: una clave escrita aquí bloquearía el commit de este fichero.
azar = random.Random(0)
CLAVE_RIOT = f"RGAPI-{UUID(int=azar.getrandbits(128), version=4)}"
CLAVE_GRID = "".join(azar.choices(string.ascii_letters + string.digits, k=40))
HASH_DE_COMMIT = f"{azar.getrandbits(160):040x}"


@pytest.mark.parametrize(
    ("texto", "reglas"),
    [
        (CLAVE_RIOT, ["riot-api-key"]),
        (CLAVE_GRID, ["grid-api-key"]),
        (HASH_DE_COMMIT, []),
    ],
    ids=["riot", "grid", "hash de commit"],
)
def test_reglas_propias(texto, reglas, tmp_path):
    (tmp_path / "notas.txt").write_text(f"apuntes: {texto}\n")
    orden = [GITLEAKS, "dir", tmp_path, "--config", RAIZ / ".gitleaks.toml", "--report-format", "json", "-r", "-"]
    resultado = subprocess.run(orden, capture_output=True, text=True, check=False)
    assert [aviso["RuleID"] for aviso in json.loads(resultado.stdout)] == reglas
    assert resultado.returncode == bool(reglas)
