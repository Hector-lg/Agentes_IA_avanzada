"""Cliente LLM local: fábrica de chat/embeddings y verificación de ventana.

Encapsula el servidor de inferencia (Ollama en el MVP, vLLM en producción) detrás
de ``LLM_PROVIDER`` para que el resto del código no dependa del backend. Toda
petición lleva ``num_ctx = LLM_NUM_CTX`` porque Ollama asigna 4,096 tokens por
omisión y, al pasarse, descarta mensajes completos sin avisar. Cada llamada
toma un slot del semáforo global antes de salir y lo suelta al terminar.

Reglas aplicadas:

- RP-01: LLM local configurable por perfil (``Settings``).
- RP-09: ``num_ctx`` en cada petición y verificación al arrancar de que la
  ventana asignada por el servidor coincide con ``LLM_NUM_CTX``.
- RNF-03: privacidad; solo se permiten URLs de loopback o red interna.
- ADR-02: Ollama en MVP, vLLM en producción, mismo código vía ``LLM_PROVIDER``.
- ADR-11: la ventana de contexto se verifica y se envía en cada petición.
- RP-01 / Manual §4.11: como máximo ``LLM_MAX_CONCURRENCY`` llamadas a la vez.
- RNF-08: cada llamada deja tokens y duración en el log y en el archivo de
  ``metricas_llm`` que lee el monitoreo del portal. MLflow no es esta etapa.
"""

from __future__ import annotations

import ipaddress
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from langchain_ollama import ChatOllama, OllamaEmbeddings

from basecards.plataforma import metricas_llm
from basecards.plataforma.config import Settings, obtener_settings
from basecards.plataforma.semaforo import (
    ESPERA_SLOT_S,
    Semaforo,
    normalizar_prioridad,
    slot,
)

log = structlog.get_logger(__name__)

#: temperatura baja fija para salidas deterministas y llamadas a herramientas.
TEMPERATURA = 0.1
#: semilla usada en pruebas para reproducibilidad (RNF-09/RNF-10).
SEMILLA_PRUEBAS = 42
#: nombres de host internos aceptados además de las direcciones de loopback.
HOSTS_INTERNOS = frozenset({"ollama", "localhost", "host.docker.internal"})
#: Sin prioridad ni agente, la llamada no se adelanta a la cola.
_PRIORIDAD_DEFAULT = "segundo_plano"
_AGENTE_A_PRIORIDAD = {
    "soporte": "ticket",
    "presentaciones": "presentacion",
    "copiloto": "copiloto",
    "tarea": "segundo_plano",
}
#: Para el registro: una llamada con prioridad fija y sin agente en el config se anota con el
#: agente de su prioridad. ``segundo_plano`` y ``critico`` no tienen un agente propio.
_PRIORIDAD_A_AGENTE = {
    "ticket": "soporte",
    "presentacion": "presentaciones",
    "copiloto": "copiloto",
}


class LLMError(RuntimeError):
    """Error de configuración o de verificación del cliente LLM."""

    def __init__(self, codigo: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.codigo = codigo


def _host_es_local(base_url: str) -> bool:
    """Indica si ``base_url`` apunta a loopback o a la red interna (RNF-03).

    Acepta direcciones de loopback (``127.0.0.0/8``, ``::1``), direcciones IP
    privadas y los nombres de host internos conocidos (``ollama``, ``localhost``,
    ``host.docker.internal``). Cualquier otro destino se considera externo.
    """
    host = urlsplit(base_url).hostname
    if not host:
        return False
    if host in HOSTS_INTERNOS:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _exigir_host_local(settings: Settings) -> None:
    """Rechaza una ``OLLAMA_BASE_URL`` externa para un LLM local (RNF-03)."""
    if not _host_es_local(settings.ollama_base_url):
        raise LLMError(
            "LLM_URL_EXTERNA",
            "OLLAMA_BASE_URL apunta fuera de loopback o de la red interna "
            f"({settings.ollama_base_url!r}); el LLM debe ser 100% local (RNF-03).",
        )


def crear_chat_model(
    settings: Settings | None = None,
    *,
    formato: dict[str, Any] | str | None = None,
    semilla: int | None = None,
    rapido: bool = False,
    prioridad: str | None = None,
    semaforo: Semaforo | None = None,
    razonamiento: bool | None = None,
) -> ChatOllama:
    """Crea el modelo de chat con ``num_ctx``, temperatura fijos y semáforo.

    - ``formato``: esquema JSON (o ``"json"``) para salidas estructuradas y
      llamadas a herramientas.
    - ``semilla``: fija ``seed`` para reproducibilidad (usar ``SEMILLA_PRUEBAS``
      en pruebas).
    - ``rapido``: usa ``LLM_MODEL_FAST`` en vez de ``LLM_MODEL_MAIN``.
    - ``prioridad``: si viene, gana sobre el agente del ``RunContext``. Si no,
      la llamada usa ``configurable["prioridad"]``, luego el agente, y si
      tampoco hay, entra como ``segundo_plano``.
    - ``semaforo``: el de las pruebas. En runtime se usa Redis o la cola local.
    - ``razonamiento``: ``False`` apaga el modo de razonamiento de los modelos que lo
      tienen (``think`` de Ollama). ``None`` deja el comportamiento del servidor.
    """
    settings = settings or obtener_settings()
    _exigir_host_local(settings)
    if prioridad is not None:
        prioridad = normalizar_prioridad(prioridad)
    modelo = settings.llm_model_fast if rapido else settings.llm_model_main
    parametros: dict[str, Any] = {
        "model": modelo,
        "base_url": settings.ollama_base_url,
        "num_ctx": settings.llm_num_ctx,
        "temperature": TEMPERATURA,
        "keep_alive": settings.ollama_keep_alive,
    }
    if formato is not None:
        parametros["format"] = formato
    if semilla is not None:
        parametros["seed"] = semilla
    if razonamiento is not None:
        parametros["reasoning"] = razonamiento
    chat = ChatConSemaforo(**parametros)
    object.__setattr__(chat, "_prioridad_fija", prioridad)
    object.__setattr__(chat, "_semaforo", semaforo)
    return chat


def crear_embeddings(settings: Settings | None = None) -> OllamaEmbeddings:
    """Crea el cliente de embeddings local con ``num_ctx`` explícito."""
    settings = settings or obtener_settings()
    _exigir_host_local(settings)
    # OllamaEmbeddings espera keep_alive en segundos (int), no el "24h" del chat;
    # se omite porque num_ctx es lo que exige el issue.
    return OllamaEmbeddings(
        model=settings.embed_model,
        base_url=settings.ollama_base_url,
        num_ctx=settings.llm_num_ctx,
        dimensions=settings.embed_dim,
    )


def leer_tokens(respuesta: Any) -> int | None:
    """Devuelve los tokens de entrada que el servidor reporta haber leído.

    Busca ``prompt_eval_count`` en los metadatos de la respuesta de LangChain
    (``response_metadata`` o ``usage_metadata``). Sirve para que los guardrails
    alerten al pasar del ``LLM_CTX_ALERTA`` de la ventana (RP-09).
    """
    metadatos = getattr(respuesta, "response_metadata", None)
    if isinstance(metadatos, dict) and metadatos.get("prompt_eval_count") is not None:
        return int(metadatos["prompt_eval_count"])
    uso = getattr(respuesta, "usage_metadata", None)
    if isinstance(uso, dict) and uso.get("input_tokens") is not None:
        return int(uso["input_tokens"])
    return None


def _ctx_asignado_ps(datos: dict[str, Any], modelo: str) -> int | None:
    """Extrae ``context_length`` del modelo en la respuesta de ``/api/ps``."""
    for entrada in datos.get("models", []):
        if modelo in (entrada.get("model"), entrada.get("name")):
            ctx = entrada.get("context_length")
            return int(ctx) if ctx is not None else None
    return None


def _ctx_declarado_show(datos: dict[str, Any]) -> int | None:
    """Extrae el ``context_length`` declarado en la respuesta de ``/api/show``.

    La clave lleva el prefijo de la arquitectura (p. ej. ``qwen3.context_length``),
    así que se busca cualquier clave que termine en ``.context_length``.
    """
    info = datos.get("model_info", {})
    if not isinstance(info, dict):
        return None
    for clave, valor in info.items():
        if clave.endswith(".context_length") and valor is not None:
            return int(valor)
    return None


def verificar_contexto(
    settings: Settings | None = None,
    *,
    cliente: httpx.Client | None = None,
) -> int:
    """Comprueba al arrancar que la ventana asignada cubre ``LLM_NUM_CTX`` (RP-09).

    Carga el modelo con una llamada mínima (``/api/generate``), consulta
    ``/api/ps`` (solo lista modelos en memoria) y compara el contexto asignado
    contra ``LLM_NUM_CTX`` y contra lo declarado en ``/api/show``. Si el asignado
    es menor que ``LLM_NUM_CTX``, lanza ``LLMError`` para que la plataforma **no
    arranque los agentes**.

    Devuelve el contexto asignado cuando la verificación pasa.
    """
    settings = settings or obtener_settings()
    _exigir_host_local(settings)
    base = settings.ollama_base_url.rstrip("/")
    modelo = settings.llm_model_main
    requerido = settings.llm_num_ctx
    propio = cliente is None
    cliente = cliente or httpx.Client(base_url=base, timeout=120.0)
    try:
        # 1. Cargar el modelo en memoria (si no, /api/ps no lo lista).
        cliente.post(
            f"{base}/api/generate",
            json={
                "model": modelo,
                "prompt": "ok",
                "stream": False,
                "options": {"num_ctx": requerido},
            },
        )
        # 2. Contexto realmente asignado por el servidor.
        ps = cliente.get(f"{base}/api/ps").json()
        asignado = _ctx_asignado_ps(ps, modelo)
        # 3. Contexto que declara el modelo.
        show = cliente.post(f"{base}/api/show", json={"model": modelo}).json()
        declarado = _ctx_declarado_show(show)
    finally:
        if propio:
            cliente.close()

    if asignado is None:
        raise LLMError(
            "LLM_PS_SIN_MODELO",
            f"/api/ps no reporta el modelo {modelo!r}; no se pudo verificar la ventana de contexto.",
        )
    if asignado < requerido:
        declarado_txt = declarado if declarado is not None else "desconocido"
        raise LLMError(
            "LLM_CTX_INSUFICIENTE",
            f"El servidor asignó {asignado} tokens de contexto a {modelo!r}, "
            f"menor que LLM_NUM_CTX={requerido} (declarado: {declarado_txt}). "
            "La plataforma no arranca los agentes: sube OLLAMA_CONTEXT_LENGTH o baja LLM_NUM_CTX (RP-09).",
        )
    return asignado


def resolver_prioridad(fija: str | None, config: Any | None) -> str:
    """Prioridad de esta llamada: la fija, la del config, el agente, o el fondo."""
    if fija:
        return normalizar_prioridad(fija)
    configurable: dict[str, Any] = {}
    if isinstance(config, dict):
        crudo = config.get("configurable") or {}
        if isinstance(crudo, dict):
            configurable = crudo
    explicita = configurable.get("prioridad")
    if isinstance(explicita, str) and explicita.strip():
        return normalizar_prioridad(explicita)
    agente = resolver_agente(config)
    if agente in _AGENTE_A_PRIORIDAD:
        return _AGENTE_A_PRIORIDAD[agente]
    return _PRIORIDAD_DEFAULT


def resolver_agente(config: Any | None) -> str | None:
    """Agente que hace la llamada (``configurable["agente"]`` o el del contexto), si viene."""
    if not isinstance(config, dict):
        return None
    configurable = config.get("configurable") or {}
    if not isinstance(configurable, dict):
        return None
    agente = configurable.get("agente")
    if not agente:
        ctx = configurable.get("contexto")
        if isinstance(ctx, dict):
            agente = ctx.get("agente")
        elif ctx is not None:
            agente = getattr(ctx, "agente", None)
    return agente if isinstance(agente, str) and agente else None


def _tokens_salida(respuesta: Any) -> int | None:
    """Tokens generados, si el servidor los reporta."""
    metadatos = getattr(respuesta, "response_metadata", None)
    if isinstance(metadatos, dict) and metadatos.get("eval_count") is not None:
        return int(metadatos["eval_count"])
    uso = getattr(respuesta, "usage_metadata", None)
    if isinstance(uso, dict) and uso.get("output_tokens") is not None:
        return int(uso["output_tokens"])
    return None


def _registrar_llamada(
    modelo: str,
    prioridad: str,
    respuesta: Any,
    inicio: float,
    error: str | None,
    agente: str | None = None,
) -> None:
    """RNF-08 en el log y en el archivo de monitoreo local. No abre MLflow ni OpenTelemetry."""
    datos = {
        "modelo": modelo,
        "prioridad": prioridad,
        "tokens_entrada": leer_tokens(respuesta),
        "tokens_salida": _tokens_salida(respuesta),
        "duracion_s": round(time.perf_counter() - inicio, 4),
        "error": error,
    }
    log.info("llm_llamada", **datos)
    metricas_llm.registrar(agente=agente or _PRIORIDAD_A_AGENTE.get(prioridad), **datos)


class ChatConSemaforo(ChatOllama):
    """``ChatOllama`` que toma y suelta el slot en cada llamada pública.

    ``bind_tools`` devuelve un ``Runnable`` que vuelve a entrar por ``invoke``,
    así que el loop ReAct también pasa por el semáforo. ``batch`` no ocupa un
    slot extra: cada elemento llama a ``invoke`` y ahí se cuenta.
    """

    def invoke(
        self,
        input: Any,
        config: Any | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> Any:
        return self._con_slot(
            config,
            lambda: super(ChatConSemaforo, self).invoke(input, config, stop=stop, **kwargs),
        )

    async def ainvoke(
        self,
        input: Any,
        config: Any | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> Any:
        async def correr() -> Any:
            return await super(ChatConSemaforo, self).ainvoke(input, config, stop=stop, **kwargs)

        return await self._con_slot_async(config, correr)

    def stream(
        self,
        input: Any,
        config: Any | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> Iterator[Any]:
        prioridad = resolver_prioridad(getattr(self, "_prioridad_fija", None), config)
        inicio = time.perf_counter()
        ultimo: Any = None
        error: str | None = None
        adquirido = False
        try:
            with slot(prioridad, ESPERA_SLOT_S, getattr(self, "_semaforo", None)) as adquirido:
                for chunk in super().stream(input, config, stop=stop, **kwargs):
                    ultimo = chunk
                    yield chunk
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            if adquirido:
                _registrar_llamada(
                    self.model, prioridad, ultimo, inicio, error, resolver_agente(config)
                )

    async def astream(
        self,
        input: Any,
        config: Any | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[Any]:
        prioridad = resolver_prioridad(getattr(self, "_prioridad_fija", None), config)
        inicio = time.perf_counter()
        ultimo: Any = None
        error: str | None = None
        adquirido = False
        try:
            with slot(prioridad, ESPERA_SLOT_S, getattr(self, "_semaforo", None)) as adquirido:
                async for chunk in super().astream(input, config, stop=stop, **kwargs):
                    ultimo = chunk
                    yield chunk
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            if adquirido:
                _registrar_llamada(
                    self.model, prioridad, ultimo, inicio, error, resolver_agente(config)
                )

    def batch(
        self,
        inputs: list[Any],
        config: Any | None = None,
        *,
        return_exceptions: bool = False,
        **kwargs: Any,
    ) -> list[Any]:
        """Cada elemento entra por ``invoke`` y toma su propio slot."""
        return super().batch(inputs, config, return_exceptions=return_exceptions, **kwargs)

    async def abatch(
        self,
        inputs: list[Any],
        config: Any | None = None,
        *,
        return_exceptions: bool = False,
        **kwargs: Any,
    ) -> list[Any]:
        """Cada elemento entra por ``ainvoke`` y toma su propio slot."""
        return await super().abatch(inputs, config, return_exceptions=return_exceptions, **kwargs)

    def _con_slot(self, config: Any | None, correr: Any) -> Any:
        prioridad = resolver_prioridad(getattr(self, "_prioridad_fija", None), config)
        inicio = time.perf_counter()
        respuesta: Any = None
        error: str | None = None
        adquirido = False
        try:
            with slot(prioridad, ESPERA_SLOT_S, getattr(self, "_semaforo", None)) as adquirido:
                respuesta = correr()
                return respuesta
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            if adquirido:
                _registrar_llamada(
                    self.model, prioridad, respuesta, inicio, error, resolver_agente(config)
                )

    async def _con_slot_async(self, config: Any | None, correr: Any) -> Any:
        prioridad = resolver_prioridad(getattr(self, "_prioridad_fija", None), config)
        inicio = time.perf_counter()
        respuesta: Any = None
        error: str | None = None
        adquirido = False
        try:
            with slot(prioridad, ESPERA_SLOT_S, getattr(self, "_semaforo", None)) as adquirido:
                respuesta = await correr()
                return respuesta
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            if adquirido:
                _registrar_llamada(
                    self.model, prioridad, respuesta, inicio, error, resolver_agente(config)
                )
