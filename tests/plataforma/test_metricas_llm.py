"""Registro local de las llamadas al LLM (JSONL que lee el monitoreo del portal)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_ollama import ChatOllama

from basecards.plataforma import Settings, crear_chat_model, metricas_llm
from basecards.plataforma.semaforo import semaforo_en_memoria


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


def _guardar(ruta: Path, **extra) -> None:
    datos = {
        "modelo": "qwen3.8:latest",
        "prioridad": "copiloto",
        "agente": "copiloto",
        "tokens_entrada": 100,
        "tokens_salida": 20,
        "duracion_s": 1.5,
        "error": None,
    }
    datos.update(extra)
    metricas_llm.registrar(ruta=ruta, **datos)


def test_ruta_por_variable_por_defecto_y_apagada(monkeypatch):
    monkeypatch.setenv("METRICAS_LLM", "x/y.jsonl")
    assert metricas_llm.ruta_metricas() == Path("x/y.jsonl")
    monkeypatch.setenv("METRICAS_LLM", "")
    assert metricas_llm.ruta_metricas() == metricas_llm.RUTA_DEFAULT
    monkeypatch.setenv("METRICAS_LLM", "no")
    assert metricas_llm.ruta_metricas() is None
    metricas_llm.registrar(
        modelo="m",
        prioridad="copiloto",
        agente=None,
        tokens_entrada=1,
        tokens_salida=1,
        duracion_s=0.1,
        error=None,
    )  # apagado: no escribe ni falla
    assert metricas_llm.leer() == []


def test_registrar_y_leer_una_linea_por_llamada(tmp_path):
    ruta = tmp_path / "sub" / "llamadas.jsonl"
    _guardar(ruta)
    _guardar(ruta, agente=None, prioridad="presentacion", error="ReadTimeout", tokens_salida=None)
    lineas = ruta.read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 2
    primera = json.loads(lineas[0])
    assert set(primera) == {
        "fecha",
        "modelo",
        "prioridad",
        "agente",
        "tokens_entrada",
        "tokens_salida",
        "duracion_s",
        "error",
    }
    assert datetime.fromisoformat(primera["fecha"]).tzinfo is not None
    filas = metricas_llm.leer(ruta)
    assert [f["error"] for f in filas] == [None, "ReadTimeout"]
    assert filas[1]["tokens_salida"] is None


def test_leer_filtra_por_fecha_y_salta_lineas_rotas(tmp_path):
    ruta = tmp_path / "llamadas.jsonl"
    ahora = datetime(2026, 12, 3, 18, tzinfo=UTC)
    metricas_llm.registrar(
        ruta=ruta,
        fecha=ahora - timedelta(days=10),
        modelo="m",
        prioridad="copiloto",
        agente=None,
        tokens_entrada=1,
        tokens_salida=1,
        duracion_s=1.0,
        error=None,
    )
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write('{"fecha": "2026-12-03T10:0\n\n[1, 2]\n{"sin": "fecha"}\n')
    metricas_llm.registrar(
        ruta=ruta,
        fecha=ahora,
        modelo="m",
        prioridad="copiloto",
        agente=None,
        tokens_entrada=1,
        tokens_salida=1,
        duracion_s=1.0,
        error=None,
    )
    assert len(metricas_llm.leer(ruta)) == 2
    recientes = metricas_llm.leer(ruta, desde=ahora - timedelta(days=1))
    assert [f["fecha"] for f in recientes] == [ahora.isoformat()]


def test_leer_sin_archivo(tmp_path):
    assert metricas_llm.leer(tmp_path / "no-existe.jsonl") == []


def test_si_no_puede_escribir_no_rompe_la_llamada(tmp_path):
    carpeta = tmp_path / "es-carpeta"
    carpeta.mkdir()
    _guardar(carpeta)  # abrir una carpeta como archivo falla con OSError; solo deja un aviso


def test_invoke_guarda_la_llamada_con_agente(monkeypatch):
    chat = crear_chat_model(_settings(), semaforo=semaforo_en_memoria(1))

    def responder(self, *args, **kwargs):
        return AIMessage(content="ok", response_metadata={"prompt_eval_count": 40, "eval_count": 7})

    monkeypatch.setattr(ChatOllama, "invoke", responder)
    chat.invoke("hola", config={"configurable": {"agente": "soporte"}})
    chat.invoke("hola", config={"configurable": {"contexto": {"agente": "copiloto"}}})
    chat.invoke("hola")
    filas = metricas_llm.leer()
    assert [(f["agente"], f["prioridad"]) for f in filas] == [
        ("soporte", "ticket"),
        ("copiloto", "copiloto"),
        (None, "segundo_plano"),
    ]
    assert filas[0]["tokens_entrada"] == 40
    assert filas[0]["tokens_salida"] == 7
    assert filas[0]["modelo"] == chat.model
    assert filas[0]["duracion_s"] >= 0


def test_error_y_stream_tambien_se_guardan(monkeypatch):
    chat = crear_chat_model(_settings(), semaforo=semaforo_en_memoria(1), prioridad="presentacion")

    def boom(self, *args, **kwargs):
        raise TimeoutError("lento")

    def falso(self, *args, **kwargs):
        yield AIMessageChunk(content="a")

    monkeypatch.setattr(ChatOllama, "invoke", boom)
    monkeypatch.setattr(ChatOllama, "stream", falso)
    with pytest.raises(TimeoutError):
        chat.invoke("hola")
    assert list(chat.stream("hola"))
    filas = metricas_llm.leer()
    assert [(f["prioridad"], f["error"]) for f in filas] == [
        ("presentacion", "TimeoutError"),
        ("presentacion", None),
    ]


def test_prioridad_fija_anota_su_agente(monkeypatch):
    """Sin agente en el config, la llamada se anota con el agente de su prioridad."""

    def responder(self, *args, **kwargs):
        return AIMessage(content="ok")

    monkeypatch.setattr(ChatOllama, "invoke", responder)
    for prioridad in ("presentacion", "copiloto", "ticket", "segundo_plano"):
        crear_chat_model(_settings(), semaforo=semaforo_en_memoria(1), prioridad=prioridad).invoke(
            "hola"
        )
    assert [(f["prioridad"], f["agente"]) for f in metricas_llm.leer()] == [
        ("presentacion", "presentaciones"),
        ("copiloto", "copiloto"),
        ("ticket", "soporte"),
        ("segundo_plano", None),
    ]


def test_presentaciones_piden_el_llm_como_presentacion():
    from basecards.presentaciones.servicio import _fabrica_llm

    chat = _fabrica_llm("llm")(32768)
    assert chat._prioridad_fija == "presentacion"
