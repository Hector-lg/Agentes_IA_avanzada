"""Cubo sintético del Agente de Soporte (Integrante 2) en DuckDB y la identidad de una corrida."""

from __future__ import annotations

from uuid import uuid4

import pytest

from basecards.copiloto.herramientas.cubo import CuboDuckDB
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.loop_react import config_loop
from basecards.soporte.sintetico import generar_cubo_sintetico

CORTE = 202609


@pytest.fixture(scope="session")
def cubo_df():
    """Todas las cosechas de 202401 a 202609 con 14 MOB por cohorte (se recortan al corte)."""
    return generar_cubo_sintetico(fecha_corte=CORTE, mobs_por_cohorte=14)


@pytest.fixture(scope="session")
def cubo(cubo_df, tmp_path_factory):
    backend = CuboDuckDB.desde_dataframe(cubo_df, CORTE, dir_cache=tmp_path_factory.mktemp("c"))
    yield backend
    backend.cerrar()


@pytest.fixture
def contexto() -> RunContext:
    return RunContext(
        run_id=uuid4(),
        user_id="u-analista",
        roles=["analista"],
        area="riesgo",
        session_id=uuid4(),
        agente="copiloto",
        actuando_por="svc-agente-copiloto",
    )


@pytest.fixture
def config(contexto) -> dict:
    """Config de LangGraph con el RunContext, como la arma la API."""
    return config_loop(contexto=contexto)
