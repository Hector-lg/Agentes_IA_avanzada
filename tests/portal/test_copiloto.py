# ruff: noqa: F811 - `portal` es la fixture de test_portal
"""E5 Chat y copiloto: la página pinta lo que devuelve el backend, sin inventar cifras."""

from __future__ import annotations

from typing import Any

import pytest

from basecards.portal import copiloto
from basecards.portal.cliente import SesionExpirada
from basecards.portal.copiloto import (
    MENSAJE_SIN_MODELO,
    BackendAPI,
    BackendLocal,
    ErrorCopiloto,
    chips_de,
    kpis_de,
)
from tests.portal.test_portal import claims, portal  # noqa: F401 - fixture del portal

PAGINA = "paginas/copiloto.py"
TEXTO_FUERA = "Esta pregunta está fuera del alcance del Copiloto de Riesgo y Rentabilidad."
SALIDA = {
    "nivel_riesgo": "alto",
    "rentabilidad_esperada": "3.1%",
    "confianza": 0.5,
    "confianza_llm": 0.99,
    "evidencia": [
        {"herramienta": "cubo_consultar", "cifra": "3.1%", "llamada_id": "ll-abc1234567"}
    ],
    "drivers": [{"feature": "mob", "contribucion": 0.2}],
    "accion_sugerida": "recortar",
    "borrador_memo": "El margen citado es el de la llamada.",
    "requiere_revision_humana": False,
}


class _Respuesta:
    def __init__(self, status_code: int, payload: Any = None, content: bytes | None = None) -> None:
        self.status_code = status_code
        self.reason_phrase = "error"
        self._payload = {} if payload is None else payload
        self.content = b"" if content is None else content

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("sin json")
        return self._payload


class _Api:
    def __init__(self, respuesta: _Respuesta | None = None, error: Exception | None = None) -> None:
        self.respuesta = respuesta or _Respuesta(200, [])
        self.error = error
        self.vistos: list[tuple] = []

    def pedir(self, metodo: str, ruta: str, **kwargs: Any) -> _Respuesta:
        self.vistos.append((metodo, ruta, kwargs))
        if self.error is not None:
            raise self.error
        return self.respuesta


class Guion:
    """Backend de la página. La fase la cambia el test entre una corrida y la siguiente."""

    def __init__(self, fase: str = "vacio", salida: dict[str, Any] | None = None) -> None:
        self.fase = fase
        self.salida = salida
        self.hilo = "usr:11111111-1111-1111-1111-111111111111:copiloto"
        self.preguntas: list[str] = []
        self.titulo = "" if fase == "vacio" else "pregunta previa"
        self.aprobacion_id = "ap-77" if fase == "revision" else None
        self.error = "E-COP-002 en triage" if fase == "error" else None

    def listar(self) -> list[dict[str, Any]]:
        titulo = self.preguntas[-1] if self.preguntas else self.titulo
        if self.fase == "vacio" or not titulo:
            return []
        return [
            {
                "thread_id": self.hilo,
                "titulo": titulo,
                "estado": self._nombre(),
                "creado": "2026-12-01T00:00:00+00:00",
                "actualizado": "2026-12-01T00:01:00+00:00",
            }
        ]

    def preguntar(self, pregunta: str, thread_id: str | None = None) -> dict[str, Any]:
        self.preguntas.append(pregunta)
        self.titulo = pregunta[:80]
        if self.fase == "vacio":
            self.fase = "proceso"
        return {"thread_id": self.hilo, "run_id": "r1", "estado": "en_proceso"}

    def estado(self, thread_id: str) -> dict[str, Any]:
        return {
            "thread_id": thread_id,
            "estado": self._nombre(),
            "paso": "triage" if self.fase == "proceso" else "cierre",
            "avance": [],
            "pasos_usados": 0,
            "salida": self._salida(),
            "aprobacion_id": self.aprobacion_id,
            "error": self.error,
        }

    def llamada(self, thread_id: str, llamada_id: str) -> dict[str, str]:
        return {
            "herramienta": "cubo_consultar",
            "argumentos_resumidos": "{}",
            "resultado": "3.1%",
        }

    def olvidar(self) -> None:
        return None

    def _nombre(self) -> str:
        return {
            "proceso": "en_proceso",
            "alcance": "fuera_de_alcance",
            "revision": "esperando_aprobacion",
            "error": "error",
        }.get(self.fase, "listo")

    def _salida(self) -> dict[str, Any] | None:
        if self.salida is not None:
            return self.salida
        if self.fase == "alcance":
            return {"tipo": "fuera_de_alcance", "texto": TEXTO_FUERA}
        if self.fase == "vacia":
            return {
                "rentabilidad_esperada": "9.9%",
                "confianza": 0.4,
                "confianza_llm": 0.99,
                "evidencia": [],
                "drivers": [{"feature": "mob", "contribucion": 1}],
                "borrador_memo": "no mostrar",
                "nivel_riesgo": "alto",
            }
        if self.fase == "memo":
            return {**SALIDA, "borrador_memo": "<script>alert(1)</script>"}
        if self.fase in {"listo", "revision"}:
            return dict(SALIDA)
        return None


def _html(at) -> str:
    return " ".join(h.proto.body for h in at.get("html"))


def _todo(at) -> str:
    partes = [_html(at)]
    partes += [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [i.value for i in at.info]
    partes += [w.value for w in at.warning]
    partes += [e.value for e in at.error]
    for frame in at.dataframe:
        partes.append(frame.value.to_string())
    return " ".join(str(p) for p in partes)


def _abrir(portal, monkeypatch, backend):
    monkeypatch.setattr(copiloto, "backend_para", lambda usuario: backend)
    portal.user = claims("analista")
    return portal.run().switch_page(PAGINA).run()


def test_la_pagina_aparece_para_analista_y_no_para_auditor(portal):
    portal.user = claims("analista")
    at = portal.run()
    assert "`E5` Chat y copiloto" in [e.proto.label for e in at.get("page_link")]

    portal.user = claims("auditor")
    at = portal.run()
    assert "`E5` Chat y copiloto" not in [e.proto.label for e in at.get("page_link")]


def test_sin_conversaciones_invita_a_preguntar(portal, monkeypatch):
    at = _abrir(portal, monkeypatch, Guion())
    assert not at.exception
    assert at.title[0].value == "Chat y copiloto"
    assert any("Todavía no hay conversaciones" in i.value for i in at.info)
    assert at.chat_input


def test_pregunta_en_proceso_y_luego_el_resultado(portal, monkeypatch):
    guion = Guion()
    at = _abrir(portal, monkeypatch, guion)
    at.chat_input[0].set_value("qué segmentos pierden").run()
    assert not at.exception
    assert at.get("progress")
    assert "Triage" in at.get("progress")[0].proto.text

    guion.fase = "listo"
    at = at.run()
    assert not at.exception
    texto = _todo(at)
    assert "3.1%" in texto
    assert "0.99" not in texto
    assert "Pronto (E6)" in texto
    assert "Confianza baja" in _html(at)
    exportar = next(boton for boton in at.button if boton.label == "Exportar memo")
    assert exportar.proto.disabled


def test_respuesta_conversacional_no_pide_revision_ni_evidencia(portal, monkeypatch):
    salida = {
        "tipo": "consulta_general_o_ayuda",
        "respuesta_texto": "Puedo orientarte sobre riesgo y el cubo.",
        "datos_resumen": {"temas": ["riesgo", "rentabilidad"]},
        "requiere_revision_humana": True,
    }
    at = _abrir(portal, monkeypatch, Guion("listo", salida=salida))
    assert not at.exception
    texto = _todo(at)
    assert "Puedo orientarte sobre riesgo y el cubo." in texto
    assert "Sin evidencia" not in texto
    assert "Requiere revisión humana" not in texto
    assert "riesgo" in texto


def test_fuera_de_alcance_no_muestra_la_tarjeta(portal, monkeypatch):
    at = _abrir(portal, monkeypatch, Guion("alcance"))
    assert not at.exception
    assert TEXTO_FUERA in _todo(at)
    assert "bc-card bc-kpi" not in _html(at)
    assert "3.1%" not in _todo(at)


def test_revision_humana_muestra_el_aviso_y_el_id(portal, monkeypatch):
    at = _abrir(portal, monkeypatch, Guion("revision"))
    assert not at.exception
    aviso = " ".join(w.value for w in at.warning)
    assert "Requiere revisión humana" in aviso
    assert "Ver en Aprobaciones (E7)" in aviso
    assert "ap-77" in aviso
    enlace = next(e for e in at.get("page_link") if e.proto.label == "Abrir en Auditoría (E7)")
    assert enlace.proto.query_string == "aprobacion=ap-77"


def test_evidencia_vacia_no_pinta_cifras(portal, monkeypatch):
    at = _abrir(portal, monkeypatch, Guion("vacia"))
    assert not at.exception
    assert "Sin evidencia" in " ".join(i.value for i in at.info)
    texto = _todo(at)
    assert "9.9" not in texto
    assert "no mostrar" not in texto
    assert not at.dataframe


def test_el_memo_con_html_se_escapa(portal, monkeypatch):
    at = _abrir(portal, monkeypatch, Guion("memo"))
    assert not at.exception
    markdown = " ".join(m.value for m in at.markdown)
    assert "&lt;script&gt;" in markdown
    assert "<script>" not in _html(at)


def test_token_vencido_lo_avisa(portal, monkeypatch):
    class Vencido:
        def listar(self):
            raise SesionExpirada("El token expiró.")

    at = _abrir(portal, monkeypatch, Vencido())
    assert not at.exception
    assert "Tu sesión expiró" in at.warning[0].value


def test_api_caida_o_sin_modelo_avisa_sin_traceback(portal, monkeypatch):
    class Caido:
        def listar(self):
            raise ErrorCopiloto(MENSAJE_SIN_MODELO)

    at = _abrir(portal, monkeypatch, Caido())
    assert not at.exception
    assert MENSAJE_SIN_MODELO in at.error[0].value


def test_con_login_el_backend_usa_el_token(portal, monkeypatch):
    vistos: list[str] = []

    def backend(usuario):
        vistos.append(usuario.token)
        return Guion()

    monkeypatch.setattr(copiloto, "backend_para", backend)
    portal.user = claims("analista")
    at = portal.run().switch_page(PAGINA).run()
    assert not at.exception
    assert vistos == ["token-de-ana"]


def test_modo_local_no_inventa_cifras(portal, monkeypatch):
    copiloto.backend_local.clear()
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    del portal.secrets["auth"]
    at = portal.run().switch_page(PAGINA).run()
    at.chat_input[0].set_value("como va el corte").run()
    assert not at.exception
    assert "Respuesta de prueba" in _html(at)
    assert "Sin evidencia" in " ".join(i.value for i in at.info)
    assert "bc-card bc-kpi" not in _html(at)
    copiloto.backend_local.clear()


def test_el_backend_no_manda_la_identidad_y_el_503_es_el_aviso():
    api = _Api(_Respuesta(202, {"thread_id": "u:s:copiloto", "estado": "en_proceso"}))
    BackendAPI(api).preguntar("hola")  # type: ignore[arg-type]
    assert api.vistos[0][0] == "POST"
    assert api.vistos[0][2]["json"] == {"pregunta": "hola"}

    caido = _Api(_Respuesta(503, {"detail": "ventana"}))
    with pytest.raises(ErrorCopiloto, match="no está disponible"):
        BackendAPI(caido).listar()  # type: ignore[arg-type]


def test_sin_evidencia_no_arma_kpis_ni_muestra_la_autoevaluacion():
    salida = {
        "rentabilidad_esperada": "9.9%",
        "confianza": 0.2,
        "confianza_llm": 0.99,
        "evidencia": [],
    }
    assert kpis_de(salida) == []
    etiquetas = [nombre for nombre, _tono in chips_de({"estado": "listo", "salida": salida})]
    assert "9.9%" not in " ".join(etiquetas)
    assert "0.99" not in " ".join(etiquetas)

    con_cifras = dict(SALIDA)
    assert ("Confianza", "0.5", "calculada por código") in kpis_de(con_cifras)
    assert all(
        "0.99" not in nombre
        for nombre, _tono in chips_de({"estado": "listo", "salida": con_cifras})
    )
    assert ("Confianza baja", "durazno") in chips_de({"estado": "listo", "salida": con_cifras})


def test_el_modo_local_deja_la_evidencia_vacia():
    backend = BackendLocal()
    creado = backend.preguntar("como va el corte")
    estado = backend.estado(creado["thread_id"])
    assert estado["salida"]["prueba"] is True
    assert estado["salida"]["evidencia"] == []
    assert "rentabilidad_esperada" not in estado["salida"]
    with pytest.raises(ErrorCopiloto):
        backend.llamada(creado["thread_id"], "ll-no")
