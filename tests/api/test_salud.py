"""``GET /health`` (issue 08).

Las sondas están reemplazadas: no se abre Postgres, Redis, Ollama ni MLflow.
"""

from __future__ import annotations

import pytest

from basecards.api.rutas_salud import sondear_mlflow
from basecards.plataforma.config import Settings
from tests.api.conftest import sondas_fijas


def test_todo_ok_cuando_mlflow_no_esta(fabrica) -> None:
    with fabrica() as cliente:
        respuesta = cliente.get("/health")
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["status"] == "ok"
    assert cuerpo["postgres"] == "ok"
    assert cuerpo["redis"] == "ok"
    assert cuerpo["ollama"] == "ok"
    assert cuerpo["mlflow"] == "omitido"
    assert cuerpo["auditoria"] in {"postgres", "memoria"}
    assert cuerpo["aprobaciones"] in {"postgres", "memoria"}
    assert cuerpo["rag"] in {"postgres", "memoria"}


@pytest.mark.parametrize("caido", ["postgres", "redis", "ollama", "mlflow"])
def test_cada_dependencia_caida_se_ve_en_el_cuerpo(fabrica, caido: str) -> None:
    with fabrica(sondas=sondas_fijas(**{caido: "error"})) as cliente:
        respuesta = cliente.get("/health")
    assert respuesta.status_code == 503
    cuerpo = respuesta.json()
    assert cuerpo["status"] == "degradado"
    assert cuerpo[caido] == "error"


def test_mlflow_sin_uri_se_omite() -> None:
    settings = Settings(_env_file=None, perfil="S", mlflow_tracking_uri="  ")
    assert sondear_mlflow(settings) == "omitido"


def test_salud_no_exige_credencial(fabrica) -> None:
    with fabrica() as cliente:
        assert cliente.get("/health").status_code == 200
