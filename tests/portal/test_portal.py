"""El portal con `streamlit.testing`: login, navegación por etapa según el rol, inicio,
ingesta y tableros del MPDC.

`st.user` se simula con `AppTest.user`; el `[auth]` de `st.login`, con `AppTest.secrets`.
"""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from basecards.modelo.config import ROOT
from basecards.portal import auditoria, cliente, estado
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
    monkeypatch.setattr(auditoria.BackendAPI, "aprobaciones", lambda self, estado: [])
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


def _html(at: AppTest) -> str:
    return " ".join(h.proto.body for h in at.get("html"))


def _enlaces(at: AppTest) -> list[str]:
    return [e.proto.label for e in at.get("page_link")]


NAV_TABLEROS = [
    "`E0` Inicio",
    "`E1` Ingesta",
    "Curvas de vintage",
    "Riesgo × rentabilidad",
    "`E4` Tickets",
    "`E5` Chat y copiloto",
    "`E6` Documentos",
    "`E7` Auditoría",
]
GRUPO_E2 = "<code>E2</code><b>Modelo MPDC</b></div>"


def test_sin_entrar_solo_ofrece_el_login(portal):
    portal.user = {"is_logged_in": False}
    at = portal.run()
    assert not at.exception
    assert [b.label for b in at.button] == ["Entrar"]
    assert not at.subheader
    # Pantalla de entrada con el diseño de la App Banamex: logo, nombre y símbolo de fondo.
    entrada = "".join(h.proto.body for h in at.get("html"))
    assert 'class="bc-entrada"' in entrada and "--bc-simbolo" in entrada


def test_sin_login_configurado_explica_como_arrancarlo(portal):
    del portal.secrets["auth"]
    at = portal.run()
    assert not at.exception
    assert "python -m basecards.portal" in at.error[0].value


def test_inicio_con_el_diseno_del_equipo(portal):
    portal.user = claims("analista")
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == f"Corte {CORTE} · Base Cards"
    html = _html(at)
    for pieza in (
        "Dictamen del corte</p><h2>Apto para reportes</h2>",
        '<p class="bc-ceja">Filas ingeridas</p><div class="bc-valor">1,234</div>',
        '<div class="bc-valor">3 <small>de 29</small></div>',  # C-02, P-03 y R-10
        "<h3>Pipeline de este corte</h3>",
        "<b>Revisión humana</b>",
        "<h3>Requiere tu atención</h3>",
        "R-10 · STRATEGY_SEGMENT fuera del catálogo de su familia",
        "Ingesta guardó base_cards.csv (1,234 filas)",
        f"Fecha de corte {CORTE}",
    ):
        assert pieza in html
    assert "Datos sintéticos" not in html
    assert "**Postgres**" not in [m.value for m in at.markdown]  # el estado técnico es de admin
    assert _enlaces(at) == ["Ver hallazgos E1", "Abrir tickets", *NAV_TABLEROS]
    assert not at.info


def test_menu_por_etapa_con_grupo_y_paginas_que_faltan(portal):
    portal.user = claims("analista")
    at = portal.run()
    sidebar = " ".join(h.proto.body for h in at.sidebar.get("html"))
    assert "<b>Agentes</b>" in sidebar
    assert f'<div class="bc-grupo">{GRUPO_E2}' in sidebar  # cerrado: estamos en el inicio
    assert "<small>pronto</small>" not in sidebar  # ya existen todas las etapas, E0 a E7
    at.switch_page("paginas/mpdc_vintage.py").run()
    sidebar = " ".join(h.proto.body for h in at.sidebar.get("html"))
    assert f'<div class="bc-grupo bc-abierta">{GRUPO_E2}' in sidebar


def test_usuario_en_la_barra_y_token_a_la_api(portal):
    portal.user = claims("analista")
    at = portal.run()
    assert "**Ana Analista**" in [m.value for m in at.sidebar.markdown]
    assert at.sidebar.caption[0].value == "analista · riesgo"
    assert [b.label for b in at.sidebar.button] == ["Salir"]
    assert "**Tu sesión**" not in [m.value for m in at.markdown]
    assert portal.tokens == []
    assert not at.warning


def test_admin_ve_los_servicios_y_su_token_a_la_api(portal):
    portal.user = claims("admin")
    at = portal.run()
    assert not at.exception
    textos = [m.value for m in at.markdown]
    assert "**Postgres**" in textos and "**Tu sesión**" in textos
    assert portal.tokens == ["token-de-ana"]


def test_token_vencido_pide_volver_a_entrar(portal, monkeypatch):
    monkeypatch.setattr(
        cliente, "verificar_token", lambda token, url: ("El token expiró.", "error")
    )
    portal.user = claims("admin")
    at = portal.run()
    assert not at.exception
    assert "La API no aceptó tu token: El token expiró." in at.warning[0].value


def test_inicio_sin_api_explica_como_levantarla(portal, monkeypatch):
    monkeypatch.setattr(
        estado, "salud_servicios", lambda: {"api": "http://x:1", "plataforma": None, "mpdc": None}
    )
    portal.user = claims("admin")
    at = portal.run()
    assert not at.exception
    assert "La API no responde en http://x:1" in at.info[0].value
    assert portal.tokens == []


def test_analista_navega_por_las_etapas(portal):
    portal.user = claims("analista")
    at = portal.run()
    for pagina, titulo in (
        ("paginas/ingesta.py", "Ingesta y validación"),
        ("paginas/mpdc_vintage.py", "Curvas de vintage del MPDC"),
        ("paginas/mpdc_rentabilidad.py", "Riesgo × rentabilidad y calidad del MPDC"),
        ("paginas/tickets.py", "Tickets"),
        ("paginas/documentos.py", "Documentos"),
    ):
        at.switch_page(pagina).run()
        assert not at.exception
        assert at.title[0].value == titulo


def test_ingesta_muestra_los_hallazgos_de_e1(portal):
    portal.user = claims("analista")
    at = portal.run().switch_page("paginas/ingesta.py").run()
    assert not at.exception
    tabla = at.dataframe[0].value
    assert list(tabla["Regla"]) == ["R-10", "P-03", "C-02", "N-01"]  # de la más grave a info
    assert tabla.loc[tabla["Regla"] == "R-10", "Filas"].item() == 600
    assert '<div class="bc-valor">Apto</div>' in _html(at)


def test_ingesta_sin_validacion_lo_avisa(portal, entorno):
    publicar_e1(entorno, dictamen=None)
    (entorno["dir_cortes"] / str(CORTE) / "hallazgos_e1.json").unlink()
    portal.user = claims("analista")
    at = portal.run().switch_page("paginas/ingesta.py").run()
    assert not at.exception
    assert "sin la validación E1" in at.warning[0].value


def test_auditor_no_ve_los_tableros(portal):
    portal.user = claims("auditor")
    at = portal.run()
    assert not at.exception
    assert at.title[0].value == f"Corte {CORTE} · Base Cards"
    assert _enlaces(at) == ["Ver hallazgos E1", "`E0` Inicio", "`E1` Ingesta", "`E7` Auditoría"]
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
    assert at.title[0].value == f"Corte {CORTE} · Base Cards"
    assert "Modo local sin login" in at.sidebar.warning[0].value
    assert not at.sidebar.button
    assert portal.tokens == []


def test_modo_local_deja_elegir_entre_analista_y_lider(portal, monkeypatch):
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    del portal.secrets["auth"]
    at = portal.run()
    assert at.sidebar.selectbox[0].value == "local"
    assert "lider_riesgo" not in at.session_state["usuario"].roles

    at.sidebar.selectbox[0].select("local-lider").run()
    assert not at.exception
    assert at.session_state["usuario"].id == "local-lider"
    assert at.session_state["usuario"].roles == ("lider_riesgo",)
