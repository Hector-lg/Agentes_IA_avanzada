"""E7 · Auditoría: roles, cliente de `/aprobaciones` y `/auditoria`, ejemplo local y página."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from basecards.plataforma import policy
from basecards.plataforma.auditoria import verificar_cadena
from basecards.portal import auditoria, sesion
from basecards.portal.cliente import ClienteAPI, SesionExpirada
from tests.portal import test_portal
from tests.portal.test_portal import claims

PAGINA = "paginas/auditoria.py"
portal = test_portal.portal  # el portal con el corte publicado y la API simulada
PENDIENTE = {"id": "a1", "estado": "pendiente", "rol_requerido": "analista", "agente": "copiloto"}


def usuario(*roles: str) -> sesion.Usuario:
    return sesion.Usuario("u", "U", roles, "riesgo", token="tok")


def test_roles_como_la_politica():
    lectura = policy._ROLES_LECTURA_HTTP
    assert auditoria.ROLES_BITACORA == lectura["auditoria_leer"] == lectura["auditoria_verificar"]
    assert auditoria.ROLES_EXPORTAR == lectura["auditoria_exportar"]
    assert auditoria.ROLES_PAGINA == lectura["aprobaciones_leer"] == sesion.ACCESO["auditoria"]


def test_quien_decide_y_quien_lee():
    assert auditoria.puede_resolver(usuario("analista"), PENDIENTE)
    assert not auditoria.puede_resolver(usuario("lider_riesgo"), PENDIENTE)  # pide analista
    assert not auditoria.puede_resolver(usuario("auditor", "admin"), PENDIENTE)
    assert not auditoria.puede_resolver(usuario("analista"), {**PENDIENTE, "estado": "aprobada"})
    assert auditoria.ve_bitacora(usuario("admin")) and not auditoria.ve_bitacora(
        usuario("analista")
    )
    assert auditoria.puede_exportar(usuario("auditor")) and not auditoria.puede_exportar(
        usuario("admin")
    )


def test_decision_y_resumen():
    assert auditoria.error_de_decision("aprobar", None) is None
    assert "por qué" in auditoria.error_de_decision("rechazar", "  ")
    assert auditoria.error_de_decision("rechazar", "cifra sin evidencia") is None
    assert auditoria.titulo_resumen("alto") == "Riesgo alto"
    assert auditoria.titulo_resumen("Confianza baja") == "Confianza baja"
    assert auditoria.titulo_resumen(None) == "Propuesta del agente"


def api_falsa(manejador) -> tuple[auditoria.BackendAPI, list[httpx.Request]]:
    pedidas: list[httpx.Request] = []

    def transporte(peticion: httpx.Request) -> httpx.Response:
        pedidas.append(peticion)
        return manejador(peticion)

    cliente = httpx.Client(transport=httpx.MockTransport(transporte))
    return auditoria.BackendAPI(ClienteAPI("tok", "http://api", cliente=cliente)), pedidas


def test_api_lee_y_decide_con_el_token():
    def responder(p: httpx.Request) -> httpx.Response:
        if p.method == "POST":
            return httpx.Response(200, json={"id": "a1", "estado": "rechazada"})
        if p.url.path == "/auditoria/exportar":
            return httpx.Response(200, content=b'{"id": 1}\n')
        if p.url.path == "/auditoria/verificar":
            return httpx.Response(200, json={"integra": True, "filas_revisadas": 3})
        if p.url.path == "/auditoria":
            return httpx.Response(200, json={"filas": [], "siguiente_id": None})
        return httpx.Response(200, json=[PENDIENTE])

    api, pedidas = api_falsa(responder)
    assert api.aprobaciones("pendiente") == [PENDIENTE]
    assert api.resolver("a1", "rechazar", " sin evidencia ")["estado"] == "rechazada"
    desde = datetime(2026, 12, 1, tzinfo=UTC)
    api.bitacora(limite=50, usuario="", agente="copiloto", desde=desde, desde_id=None)
    assert api.verificar()["integra"]
    assert api.exportar() == b'{"id": 1}\n'
    assert {p.headers["Authorization"] for p in pedidas} == {"Bearer tok"}
    assert pedidas[0].url.params["estado"] == "pendiente"
    assert json.loads(pedidas[1].content) == {
        "decision": "rechazar",
        "comentarios": "sin evidencia",
    }
    assert dict(pedidas[2].url.params) == {
        "limite": "50",
        "agente": "copiloto",
        "desde": "2026-12-01T00:00:00+00:00",
    }


@pytest.mark.parametrize(
    ("codigo", "cuerpo", "mensaje"),
    [
        (404, {"detail": "No encontrado."}, "ya no existe"),
        (409, {"detail": "La aprobación ya estaba resuelta."}, "ya estaba resuelta"),
        (503, {"detail": "El grafo de esta aprobación no está cargado."}, "no está cargado"),
        (422, {"detail": [{"msg": "rechazar exige un comentario"}]}, "exige un comentario"),
    ],
)
def test_api_explica_lo_que_falla(codigo, cuerpo, mensaje):
    api, _ = api_falsa(lambda p: httpx.Response(codigo, json=cuerpo))
    with pytest.raises(auditoria.ErrorAuditoria, match=mensaje):
        api.resolver("a1", "aprobar", None)


def test_api_sin_sesion_o_sin_red():
    api, _ = api_falsa(lambda p: httpx.Response(401, json={"detail": "Token expirado."}))
    with pytest.raises(SesionExpirada):
        api.verificar()

    def sin_red(p: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red")

    api, _ = api_falsa(sin_red)
    with pytest.raises(auditoria.ErrorAuditoria, match="La API no respondió"):
        api.aprobaciones("pendiente")
    api, pedidas = api_falsa(lambda p: httpx.Response(200, json={}))
    with pytest.raises(auditoria.ErrorAuditoria, match="por qué"):
        api.resolver("a1", "rechazar", "")
    assert pedidas == []  # el rechazo sin comentario ni siquiera llega a la API


def test_ejemplo_local_con_cadena_real():
    ejemplo = auditoria.BackendEjemplo("local")
    assert verificar_cadena(ejemplo._filas) is None
    assert ejemplo.verificar() | {"verificado_en": ""} == {
        "integra": True,
        "filas_revisadas": 4,
        "fila_rota": None,
        "verificado_en": "",
    }
    pendientes = ejemplo.aprobaciones("pendiente")
    assert [f["resumen"] for f in pendientes] == ["medio", "Riesgo alto: el memo pide escalar"]
    ejemplo.resolver(pendientes[0]["id"], "aprobar", None)
    assert len(ejemplo.aprobaciones("pendiente")) == 1
    assert ejemplo.verificar()["filas_revisadas"] == 5 and ejemplo.verificar()["integra"]
    with pytest.raises(auditoria.ErrorAuditoria, match="ya estaba resuelta"):
        ejemplo.resolver(pendientes[0]["id"], "rechazar", "tarde")
    pagina = ejemplo.bitacora(limite=2)
    assert [f["id"] for f in pagina["filas"]] == [5, 4] and pagina["siguiente_id"] == 4
    assert [f["id"] for f in ejemplo.bitacora(limite=2, desde_id=4)["filas"]] == [3, 2]
    assert all(
        f["usuario"] == "luis.ejemplo" for f in ejemplo.bitacora(usuario="luis.ejemplo")["filas"]
    )
    tabla = auditoria.tabla_bitacora(ejemplo.bitacora()["filas"])
    assert list(tabla.columns)[:4] == ["Fecha", "Usuario", "Agente", "Herramienta"]
    assert "negada (prohibida)" in set(tabla["Decisión"])
    assert set(tabla["Agente"]) == {"Copiloto", "Agente de Soporte"}
    assert auditoria.nombre_agente("agente x actuando en nombre de usuario y") == "x"
    assert len(ejemplo.exportar().decode().splitlines()) == 5


class ApiDePrueba(auditoria.BackendEjemplo):
    """La API con login, sin red: los mismos datos que el ejemplo, sin la marca de ejemplo."""

    ejemplo = False


@pytest.fixture
def con_api(portal, monkeypatch):
    api = ApiDePrueba("lider1")
    monkeypatch.setattr(auditoria, "backend_para", lambda usuario, sesion_st: api)
    return portal


def _html(at) -> str:
    return " ".join(h.proto.body for h in at.get("html"))


def test_analista_local_aprueba_y_rechaza(portal, monkeypatch):
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    at = portal.run().switch_page(PAGINA).run()
    assert not at.exception
    assert at.title[0].value == "Auditoría"
    html = _html(at)
    assert "Datos de ejemplo · modo local" in html
    assert '<p class="bc-ceja">Por aprobar</p><div class="bc-valor">2</div>' in html
    assert [t.label for t in at.tabs] == ["Por aprobar", "Resueltas", "Bitácora"]
    rechazar = next(b for b in at.button if b.label == "Rechazar")
    at = rechazar.click().run()
    assert "Para rechazar, escribe por qué" in at.warning[0].value
    at = next(b for b in at.button if b.label == "Aprobar").click().run()
    assert not at.exception
    assert "Aprobaste la propuesta de Copiloto." in at.success[0].value
    assert '<p class="bc-ceja">Por aprobar</p><div class="bc-valor">1</div>' in _html(at)


def test_auditor_lee_bitacora_sin_decidir(con_api):
    con_api.user = claims("auditor")
    at = con_api.run().switch_page(PAGINA).run()
    assert not at.exception
    assert "Datos de ejemplo" not in _html(at)
    assert [t.label for t in at.tabs] == ["Por aprobar", "Resueltas", "Bitácora"]
    assert not [b for b in at.button if b.label in {"Aprobar", "Rechazar"}]
    assert "Solo el rol analista decide esta aprobación." in [c.value for c in at.caption]
    assert '<div class="bc-valor">Íntegra</div>' in _html(at)
    assert any(b.label == "Preparar exportación (JSONL)" for b in at.button)
    assert len(at.dataframe[-1].value) == 4  # la bitácora


def test_analista_con_login_no_ve_la_bitacora(con_api):
    con_api.user = claims("analista")
    at = con_api.run().switch_page(PAGINA).run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Por aprobar", "Resueltas"]
    assert "Cadena de hashes" not in _html(at)
    assert sum(b.label == "Aprobar" for b in at.button) == 2


def test_dueno_de_datos_no_tiene_la_pagina(con_api):
    con_api.user = claims("dueno_datos")
    at = con_api.run()
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page(PAGINA)


def test_el_inicio_avisa_lo_que_espera_aprobacion(portal, monkeypatch):
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    at = portal.run()
    assert not at.exception
    html = _html(at)
    assert "2 aprobaciones pendientes" in html  # tarjeta E7 del pipeline
    assert "Copiloto · Riesgo alto: el memo pide escalar" in html
    assert '<span class="bc-insignia bc-t-durazno">Aprobar</span>' in html
    assert "Revisar en Auditoría (E7)" in [e.proto.label for e in at.get("page_link")]


@pytest.mark.parametrize(
    ("aprobacion", "aviso"),
    [
        ("ejemplo-1", "Abriste la propuesta ejemplo-1; va primero en la lista."),
        ("ejemplo-3", "La propuesta ejemplo-3 ya está aprobada."),
        ("no-existe", "No encontré la propuesta no-existe"),
    ],
)
def test_e7_abre_directo_una_aprobacion(portal, monkeypatch, aprobacion, aviso):
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    at = portal.run()
    at.query_params["aprobacion"] = aprobacion
    at = at.switch_page(PAGINA).run()
    assert not at.exception
    assert any(aviso in m.value for m in [*at.info, *at.warning])
    if aprobacion == "ejemplo-1":
        assert at.expander[0].proto.expanded  # su borrador ya abierto, y va primero
        assert "Riesgo alto: el memo pide escalar" in at.markdown[0].value


def test_el_inicio_cuenta_los_tickets_abiertos(portal, entorno, monkeypatch):
    from basecards.soporte.tickets import BandejaTickets
    from tests.portal.test_resumen import ticket

    caja = BandejaTickets(ruta=entorno["dir_cortes"].parent / "bandeja.sqlite3")
    ticket(caja, "K-01", "critica", 0.91, revision=True)
    ticket(caja, "K-01", "alta", 0.7)
    caja.cerrar()
    portal.user = claims("analista")
    at = portal.run()
    assert not at.exception
    html = _html(at)
    assert '<p class="bc-ceja">Tickets abiertos</p><div class="bc-valor">2</div>' in html
    assert "1 crítica · 1 alta · 1 en revisión manual" in html
    assert "Ver tickets (E4)" in [e.proto.label for e in at.get("page_link")]
    assert "Dictamen del corte</p><h2>Apto para reportes</h2>" in html  # E4 no ha dictaminado
