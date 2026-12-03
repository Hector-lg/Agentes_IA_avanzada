"""Fixtures para toda la suite."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def metricas_llm_aisladas(tmp_path, monkeypatch):
    """Cada prueba guarda sus llamadas al LLM en su carpeta temporal, no en `artefactos/`."""
    monkeypatch.setenv("METRICAS_LLM", str(tmp_path / "metricas" / "llm_llamadas.jsonl"))
