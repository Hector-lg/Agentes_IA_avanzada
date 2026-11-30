"""El portal abre en el inicio y navega a los tableros del MPDC (`streamlit.testing`)."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from basecards.modelo.config import ROOT
from basecards.portal import estado
from tests.portal.conftest import CORTE, publicar_e1, publicar_e2

APP = str(ROOT / "dashboard" / "app.py")
API_ARRIBA = {
    "api": "http://localhost:8000",
    "plataforma": {"status": "ok", "postgres": "ok", "redis": "ok", "ollama": "ok"},
    "mpdc": {"estado": "ok", "modelo": {"version": 1}, "corte": CORTE},
}


@pytest.fixture
def portal(entorno, monkeypatch):
    """Corte publicado y la API respondiendo, sin red."""
    publicar_e1(entorno)
    publicar_e2(entorno)
    monkeypatch.setattr(estado, "salud_servicios", lambda: API_ARRIBA)
    st.cache_data.clear()
    return AppTest.from_file(APP, default_timeout=60)


def _texto(at: AppTest) -> str:
    return " ".join(str(m.value) for m in at.markdown)


def test_inicio_muestra_el_flujo_del_corte(portal):
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == "Base Cards"
    assert f"Corte {CORTE}: E1 → E2 → E3" in [s.value for s in at.subheader]
    texto = _texto(at)
    for titulo in ("E1 · Ingesta y validación", "E2 · Curva esperada (MPDC)", "E3 · Agente de"):
        assert titulo in texto
    metricas = {m.label: m.value for m in at.metric}
    assert metricas["Filas"] == "1,234"
    assert int(metricas["Hallazgos K-01"]) > 0
    assert "**Postgres**" in [m.value for m in at.markdown]
    assert not at.info


def test_inicio_sin_api_explica_como_levantarla(portal, monkeypatch):
    monkeypatch.setattr(
        estado, "salud_servicios", lambda: {"api": "http://x:1", "plataforma": None, "mpdc": None}
    )
    at = portal.run()
    assert not at.exception
    assert "La API no responde en http://x:1" in at.info[0].value


def test_navega_a_los_tableros_del_mpdc(portal):
    at = portal.run()
    for pagina, titulo in (
        ("paginas/mpdc_vintage.py", "Curvas de vintage del MPDC"),
        ("paginas/mpdc_rentabilidad.py", "Riesgo × rentabilidad y calidad del MPDC"),
    ):
        at.switch_page(pagina).run()
        assert not at.exception
        assert at.title[0].value == titulo
