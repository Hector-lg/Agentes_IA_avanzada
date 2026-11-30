"""El portal con `streamlit.testing`: login, páginas según el rol, inicio y tableros del MPDC.

`st.user` se simula con `AppTest.user`; el `[auth]` de `st.login`, con `AppTest.secrets`.
"""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from basecards.modelo.config import ROOT
from basecards.portal import cliente, estado
from tests.portal.conftest import CORTE, publicar_e1, publicar_e2

APP = str(ROOT / "dashboard" / "app.py")
API_ARRIBA = {
    "api": "http://localhost:8000",
    "plataforma": {"status": "ok", "postgres": "ok", "redis": "ok", "ollama": "ok"},
    "mpdc": {"estado": "ok", "modelo": {"version": 1}, "corte": CORTE},
}
AUTH = {"client_id": "basecards-portal", "server_metadata_url": "http://kc/.well-known"}


def claims(*roles: str) -> dict:
    return {
        "is_logged_in": True,
        "sub": "u-1",
        "name": "Ana Analista",
        "roles": list(roles),
        "area": "riesgo",
        "tokens": {"access": "token-de-ana"},
    }


@pytest.fixture
def portal(entorno, monkeypatch):
    """Corte publicado, la API respondiendo sin red y el login configurado."""
    publicar_e1(entorno)
    publicar_e2(entorno)
    monkeypatch.delenv("PORTAL_SIN_LOGIN", raising=False)
    monkeypatch.setattr(estado, "salud_servicios", lambda: API_ARRIBA)
    tokens: list[str] = []
    monkeypatch.setattr(
        cliente, "verificar_token", lambda token, url: tokens.append(token) or ("aceptado", "ok")
    )
    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["auth"] = AUTH
    at.tokens = tokens
    return at


def _texto(at: AppTest) -> str:
    return " ".join(str(m.value) for m in at.markdown)


def _enlaces(at: AppTest) -> list[str]:
    return [e.proto.label for e in at.get("page_link")]


def test_sin_entrar_solo_ofrece_el_login(portal):
    portal.user = {"is_logged_in": False}
    at = portal.run()
    assert not at.exception
    assert [b.label for b in at.button] == ["Entrar"]
    assert not at.subheader


def test_sin_login_configurado_explica_como_arrancarlo(portal):
    del portal.secrets["auth"]
    at = portal.run()
    assert not at.exception
    assert "python -m basecards.portal" in at.error[0].value


def test_inicio_muestra_el_flujo_del_corte(portal):
    portal.user = claims("analista")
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
    assert _enlaces(at) == ["Curvas de vintage", "Riesgo × rentabilidad"]
    assert not at.info


def test_usuario_en_la_barra_y_token_a_la_api(portal):
    portal.user = claims("analista")
    at = portal.run()
    assert "**Ana Analista**" in [m.value for m in at.sidebar.markdown]
    assert at.sidebar.caption[0].value == "analista · riesgo"
    assert [b.label for b in at.sidebar.button] == ["Salir"]
    assert "**Tu sesión**" in [m.value for m in at.markdown]
    assert portal.tokens == ["token-de-ana"]
    assert not at.warning


def test_token_vencido_pide_volver_a_entrar(portal, monkeypatch):
    monkeypatch.setattr(
        cliente, "verificar_token", lambda token, url: ("El token expiró.", "error")
    )
    portal.user = claims("analista")
    at = portal.run()
    assert not at.exception
    assert "La API no aceptó tu token: El token expiró." in at.warning[0].value


def test_inicio_sin_api_explica_como_levantarla(portal, monkeypatch):
    monkeypatch.setattr(
        estado, "salud_servicios", lambda: {"api": "http://x:1", "plataforma": None, "mpdc": None}
    )
    portal.user = claims("analista")
    at = portal.run()
    assert not at.exception
    assert "La API no responde en http://x:1" in at.info[0].value
    assert portal.tokens == []


def test_analista_navega_a_los_tableros_del_mpdc(portal):
    portal.user = claims("analista")
    at = portal.run()
    for pagina, titulo in (
        ("paginas/mpdc_vintage.py", "Curvas de vintage del MPDC"),
        ("paginas/mpdc_rentabilidad.py", "Riesgo × rentabilidad y calidad del MPDC"),
    ):
        at.switch_page(pagina).run()
        assert not at.exception
        assert at.title[0].value == titulo


def test_auditor_no_ve_los_tableros(portal):
    portal.user = claims("auditor")
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == "Base Cards"
    assert at.metric
    assert _enlaces(at) == []
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page("paginas/mpdc_vintage.py")  # la página ni siquiera existe para su rol


def test_usuario_sin_rol_de_la_plataforma(portal):
    portal.user = claims("svc-agente-copiloto")
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == "Sin acceso"


def test_modo_local_sin_login(portal, monkeypatch):
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    del portal.secrets["auth"]
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == "Base Cards"
    assert "Modo local sin login" in at.sidebar.warning[0].value
    assert not at.sidebar.button
    assert portal.tokens == []
