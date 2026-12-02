"""E7 · Auditoría: roles y cliente de `/aprobaciones` y `/auditoria`, con el ejemplo local."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from basecards.plataforma import policy
from basecards.plataforma.auditoria import verificar_cadena
from basecards.portal import auditoria, sesion
from basecards.portal.cliente import ClienteAPI, SesionExpirada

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
