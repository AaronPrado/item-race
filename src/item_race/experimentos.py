"""Registro de cada evaluación en MLflow, para comparar versiones. Es opcional: sin él, el informe sale igual."""

import os
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from item_race.config import RAIZ
from item_race.evaluacion import Evaluacion, Grupo

CARPETA = RAIZ / "data" / "mlflow"
EXPERIMENTO = "siguiente_objeto"


def registrar(
    evaluacion: Evaluacion, informe: Path, carpeta: Path = CARPETA, avisar: Callable[[str], None] = print
) -> bool:
    """Guarda los ajustes, las métricas y el informe. Devuelve si ha podido."""
    os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"  # si no, envía estadísticas de uso; se lee al importarlo
    try:
        import mlflow
    except ModuleNotFoundError:
        avisar("No se registra en MLflow porque no está instalado. Se instala con «uv sync --group entrenar»")
        return False
    carpeta.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{carpeta / 'mlflow.db'}")
    if mlflow.get_experiment_by_name(EXPERIMENTO) is None:
        mlflow.create_experiment(EXPERIMENTO, artifact_location=(carpeta / "ficheros").as_uri())
    mlflow.set_experiment(EXPERIMENTO)
    grupos = {
        "modelo": evaluacion.general.modelo,
        "baseline": evaluacion.general.baseline,
        "sin_rivales": evaluacion.sin_rivales,
        "sin_el_parche": evaluacion.sin_el_parche,
        "no_vistos": evaluacion.no_vistos.sin_verlos.modelo,
    }
    with mlflow.start_run(run_name=evaluacion.parche):
        mlflow.log_params({"parche": evaluacion.parche, **asdict(evaluacion.ajustes)})
        mlflow.log_metrics({f"{nombre}_{m}": v for nombre, grupo in grupos.items() for m, v in _valores(grupo).items()})
        mlflow.log_artifact(str(informe))
    avisar(f"Registrado en MLflow. Se ve con: uv run mlflow ui --backend-store-uri sqlite:///{carpeta / 'mlflow.db'}")
    return True


def _valores(grupo: Grupo) -> dict[str, float]:
    return {nombre: medida.valor for nombre, medida in grupo.resumen._asdict().items()}
