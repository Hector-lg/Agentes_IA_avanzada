"""Pruebas del cliente LLM local (fábrica, verificación de ventana, tokens).

Usa ``httpx.MockTransport`` (fixtures en ``conftest.py``); nunca habla con un
Ollama real.
"""

from __future__ import annotations

import types

import httpx
import pytest

from basecards.plataforma import (
    LLMError,
    Settings,
    crear_chat_model,
    crear_embeddings,
    leer_tokens,
    verificar_contexto,
)
from basecards.plataforma.llm import SEMILLA_PRUEBAS, TEMPERATURA

ESQUEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def _settings(**extra) -> Settings:
    base = {"_env_file": None, "perfil": "S"}
    base.update(extra)
    return Settings(**base)


# --- Fábrica de chat: num_ctx, temperatura, formato, seed -------------------


def test_chat_model_envia_num_ctx_y_temperatura() -> None:
    s = _settings()
    chat = crear_chat_model(s)
    assert chat.num_ctx == s.llm_num_ctx == 16384
    assert chat.temperature == TEMPERATURA
    assert chat.model == s.llm_model_main
    assert chat.base_url == s.ollama_base_url


def test_chat_model_perfil_m_usa_su_contexto() -> None:
    chat = crear_chat_model(_settings(perfil="M"))
    assert chat.num_ctx == 32768


def test_chat_model_formato_y_seed() -> None:
    chat = crear_chat_model(_settings(), formato=ESQUEMA, semilla=SEMILLA_PRUEBAS)
    assert chat.format == ESQUEMA
    assert chat.seed == SEMILLA_PRUEBAS


def test_chat_model_rapido_usa_model_fast() -> None:
    s = _settings(llm_model_main="principal:1b", llm_model_fast="rapido:1b")
    assert crear_chat_model(s, rapido=True).model == "rapido:1b"
    assert crear_chat_model(s, rapido=False).model == "principal:1b"


def test_embeddings_envia_num_ctx() -> None:
    s = _settings()
    emb = crear_embeddings(s)
    assert emb.num_ctx == s.llm_num_ctx
    assert emb.model == s.embed_model
    assert emb.dimensions == s.embed_dim == 1024


# --- RNF-03: solo URLs locales ----------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://ollama:11434",
        "http://localhost:11434",
        "http://127.0.0.1:11434",
        "http://host.docker.internal:11434",
        "http://192.168.1.10:11434",
    ],
)
def test_url_local_permitida(url: str) -> None:
    crear_chat_model(_settings(ollama_base_url=url))  # no lanza


@pytest.mark.parametrize(
    "url",
    [
        "https://api.openai.com",
        "http://8.8.8.8:11434",
        "http://ollama.example.com:11434",
    ],
)
def test_url_externa_rechazada(url: str) -> None:
    with pytest.raises(LLMError) as exc:
        crear_chat_model(_settings(ollama_base_url=url))
    assert exc.value.codigo == "LLM_URL_EXTERNA"


def test_embeddings_tambien_rechaza_url_externa() -> None:
    with pytest.raises(LLMError) as exc:
        crear_embeddings(_settings(ollama_base_url="https://api.openai.com"))
    assert exc.value.codigo == "LLM_URL_EXTERNA"


def test_verificar_contexto_rechaza_url_externa() -> None:
    with pytest.raises(LLMError) as exc:
        verificar_contexto(_settings(ollama_base_url="https://api.openai.com"))
    assert exc.value.codigo == "LLM_URL_EXTERNA"


# --- RP-09: verificación de ventana de contexto -----------------------------


def test_verificar_contexto_pasa_si_asignado_igual(construir_transporte) -> None:
    transporte = construir_transporte(ctx_asignado=16384, ctx_declarado=262144)
    with httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente:
        asignado = verificar_contexto(_settings(), cliente=cliente)
    assert asignado == 16384


def test_verificar_contexto_pasa_si_asignado_mayor(construir_transporte) -> None:
    transporte = construir_transporte(ctx_asignado=32768, ctx_declarado=262144)
    with httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente:
        assert verificar_contexto(_settings(), cliente=cliente) == 32768


def test_verificar_contexto_falla_si_asignado_menor(construir_transporte) -> None:
    transporte = construir_transporte(ctx_asignado=4096, ctx_declarado=262144)
    with (
        httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente,
        pytest.raises(LLMError) as exc,
    ):
        verificar_contexto(_settings(), cliente=cliente)
    assert exc.value.codigo == "LLM_CTX_INSUFICIENTE"
    assert "4096" in str(exc.value)
    assert "16384" in str(exc.value)


def test_verificar_contexto_falla_si_modelo_no_en_ps(construir_transporte) -> None:
    transporte = construir_transporte(modelo_en_ps=False)
    with (
        httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente,
        pytest.raises(LLMError) as exc,
    ):
        verificar_contexto(_settings(), cliente=cliente)
    assert exc.value.codigo == "LLM_PS_SIN_MODELO"


def test_verificar_contexto_envia_num_ctx_en_generate(construir_transporte) -> None:
    import json

    peticiones: list[httpx.Request] = []
    transporte = construir_transporte(ctx_asignado=16384, peticiones=peticiones)
    with httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente:
        verificar_contexto(_settings(), cliente=cliente)
    generate = [p for p in peticiones if p.url.path == "/api/generate"]
    assert len(generate) == 1
    cuerpo = json.loads(generate[0].content)
    assert cuerpo["options"]["num_ctx"] == 16384


# --- leer_tokens ------------------------------------------------------------


def test_leer_tokens_desde_response_metadata() -> None:
    resp = types.SimpleNamespace(response_metadata={"prompt_eval_count": 120})
    assert leer_tokens(resp) == 120


def test_leer_tokens_desde_usage_metadata() -> None:
    resp = types.SimpleNamespace(response_metadata={}, usage_metadata={"input_tokens": 77})
    assert leer_tokens(resp) == 77


def test_leer_tokens_sin_datos() -> None:
    resp = types.SimpleNamespace(response_metadata={}, usage_metadata=None)
    assert leer_tokens(resp) is None


# --- semáforo: el slot envuelve la llamada (issue 14) -----------------------


def test_invoke_suelta_el_slot_si_falla(monkeypatch: pytest.MonkeyPatch) -> None:
    from langchain_ollama import ChatOllama

    from basecards.plataforma.semaforo import semaforo_en_memoria

    semaforo = semaforo_en_memoria(1)
    chat = crear_chat_model(_settings(), semaforo=semaforo, prioridad="copiloto")

    def boom(self: object, *args: object, **kwargs: object) -> object:
        del self, args, kwargs
        assert semaforo.activos == 1
        raise RuntimeError("falla")

    monkeypatch.setattr(ChatOllama, "invoke", boom)
    with pytest.raises(RuntimeError, match="falla"):
        chat.invoke("hola")
    assert semaforo.activos == 0


def test_invoke_registra_tokens_y_prioridad(monkeypatch: pytest.MonkeyPatch) -> None:
    from langchain_core.messages import AIMessage
    from langchain_ollama import ChatOllama
    from structlog.testing import capture_logs

    from basecards.plataforma.semaforo import semaforo_en_memoria

    semaforo = semaforo_en_memoria(1)
    chat = crear_chat_model(_settings(), semaforo=semaforo)

    def responder(self: object, *args: object, **kwargs: object) -> AIMessage:
        del self, args, kwargs
        return AIMessage(
            content="ok",
            response_metadata={"prompt_eval_count": 4, "eval_count": 2},
        )

    monkeypatch.setattr(ChatOllama, "invoke", responder)
    with capture_logs() as eventos:
        chat.invoke("hola", config={"configurable": {"agente": "soporte"}})
    llamadas = [evento for evento in eventos if evento.get("event") == "llm_llamada"]
    assert len(llamadas) == 1
    assert llamadas[0]["prioridad"] == "ticket"
    assert llamadas[0]["tokens_entrada"] == 4
    assert llamadas[0]["tokens_salida"] == 2
    assert llamadas[0]["error"] is None
    assert semaforo.activos == 0


def test_sin_agente_entra_como_segundo_plano(monkeypatch: pytest.MonkeyPatch) -> None:
    from langchain_core.messages import AIMessage
    from langchain_ollama import ChatOllama
    from structlog.testing import capture_logs

    from basecards.plataforma.semaforo import semaforo_en_memoria

    chat = crear_chat_model(_settings(), semaforo=semaforo_en_memoria(1))

    def responder(self: object, *args: object, **kwargs: object) -> AIMessage:
        del self, args, kwargs
        return AIMessage(content="ok")

    monkeypatch.setattr(ChatOllama, "invoke", responder)
    with capture_logs() as eventos:
        chat.invoke("hola")
    llamadas = [evento for evento in eventos if evento.get("event") == "llm_llamada"]
    assert llamadas[0]["prioridad"] == "segundo_plano"


def test_batch_no_pasa_del_tope(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    from langchain_core.messages import AIMessage
    from langchain_ollama import ChatOllama

    from basecards.plataforma.semaforo import semaforo_en_memoria

    semaforo = semaforo_en_memoria(1)
    chat = crear_chat_model(_settings(), semaforo=semaforo, prioridad="copiloto")
    lock = threading.Lock()
    estado = {"actual": 0, "maximo": 0}

    def lento(self: object, *args: object, **kwargs: object) -> AIMessage:
        del self, args, kwargs
        with lock:
            estado["actual"] += 1
            estado["maximo"] = max(estado["maximo"], estado["actual"])
        time.sleep(0.05)
        with lock:
            estado["actual"] -= 1
        return AIMessage(content="ok")

    monkeypatch.setattr(ChatOllama, "invoke", lento)
    assert chat.batch(["a", "b", "c"])
    assert estado["maximo"] == 1
    assert semaforo.activos == 0


def test_stream_suelta_el_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    from langchain_core.messages import AIMessageChunk
    from langchain_ollama import ChatOllama

    from basecards.plataforma.semaforo import semaforo_en_memoria

    semaforo = semaforo_en_memoria(1)
    chat = crear_chat_model(_settings(), semaforo=semaforo, prioridad="presentacion")

    def falso(self: object, *args: object, **kwargs: object):
        del self, args, kwargs
        assert semaforo.activos == 1
        yield AIMessageChunk(content="a")

    monkeypatch.setattr(ChatOllama, "stream", falso)
    assert [chunk.content for chunk in chat.stream("hola")] == ["a"]
    assert semaforo.activos == 0


# --- Copiloto: modelo rápido y razonamiento ---------------------------------


def test_razonamiento_solo_se_envia_si_se_pide() -> None:
    assert crear_chat_model(_settings()).reasoning is None  # lo decide el servidor, como antes
    assert crear_chat_model(_settings(), razonamiento=False).reasoning is False


def test_copiloto_razonamiento_por_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _settings().copiloto_razonamiento is True
    monkeypatch.setenv("COPILOTO_RAZONAMIENTO", "0")
    assert _settings().copiloto_razonamiento is False


def test_modelo_rapido_igual_al_principal_salvo_que_se_cambie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for perfil in ("S", "M", "L"):
        s = _settings(perfil=perfil)
        assert s.llm_model_fast == s.llm_model_main  # sin variable, el chat no cambia de modelo
    monkeypatch.setenv("LLM_MODEL_FAST", "qwen3.5:9b")
    assert crear_chat_model(_settings(perfil="M"), rapido=True).model == "qwen3.5:9b"
