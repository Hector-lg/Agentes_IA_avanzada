"""Verificación de plataforma del Manual §4.13.7.

Imprime una línea por prueba (``PASS``, ``FAIL`` u ``OMITIDO``) y sale con
código 1 solo cuando una prueba que sí corrió falla. Si la API, Keycloak u
Ollama no responden, la prueba queda ``OMITIDO`` y el proceso sale 0.

Los guardrails corren en este proceso, con un LLM falso. El resto pega a los
servicios que ya estén levantados.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

_RAIZ = Path(__file__).resolve().parents[1]
_SRC = _RAIZ / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from basecards.plataforma.config import Settings, obtener_settings
from basecards.plataforma.estado import estado_inicial
from basecards.plataforma.guardrails import MOTIVO_SIN_EVIDENCIA
from basecards.plataforma.llm import (
    SEMILLA_PRUEBAS,
    LLMError,
    crear_chat_model,
    verificar_contexto,
)
from basecards.plataforma.loop_react import config_loop, construir_loop_react

_API = os.environ.get("SMOKE_API_URL", "http://127.0.0.1:8000").rstrip("/")
_SOLICITUD = {
    "skill": "seguimiento-cosechas",
    "cohorte": "202401",
    "corte": "202609",
    "mob_min": 0,
    "mob_max": 12,
    "redaccion": "plantilla",
}


@dataclass(frozen=True)
class Resultado:
    """Una línea del resumen."""

    nombre: str
    estado: str
    detalle: str = ""


def codigo_de(resultados: list[Resultado]) -> int:
    """1 si alguna prueba que corrió falló. ``OMITIDO`` no tumba el proceso."""
    return 1 if any(item.estado == "FAIL" for item in resultados) else 0


class _LLMFalso:
    """Guion fijo. ``bind_tools`` no lo cambia."""

    def __init__(self, respuestas: list[AIMessage]) -> None:
        self.respuestas = respuestas
        self._i = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, mensajes, config=None, **kwargs):
        indice = min(self._i, len(self.respuestas) - 1)
        self._i += 1
        return self.respuestas[indice]


def _tool_call(nombre: str, args: dict, call_id: str) -> dict:
    return {"name": nombre, "args": args, "id": call_id, "type": "tool_call"}


def probar_guardrails() -> None:
    """Cierre sin herramientas pide revisión; la llamada repetida no se ejecuta."""
    settings = Settings(_env_file=None, perfil="S")
    ejecuciones: list[str] = []

    @tool
    def buscar(q: str) -> str:
        """Busca un dato de prueba."""
        ejecuciones.append(q)
        return f"resultado:{q}"

    sin_herramientas = _LLMFalso(
        [AIMessage(content='{"ok": true}'), AIMessage(content='{"ok": true}')]
    )
    cerrado = _correr(sin_herramientas, [buscar], settings)
    if cerrado.get("requiere_revision_humana") is not True:
        raise AssertionError("el cierre sin herramientas no dejó requiere_revision_humana")
    if cerrado.get("motivo_cierre") != MOTIVO_SIN_EVIDENCIA:
        raise AssertionError(f"motivo de cierre inesperado: {cerrado.get('motivo_cierre')}")
    if cerrado.get("llamadas"):
        raise AssertionError("el cierre sin herramientas registró una llamada")

    repetida = _LLMFalso(
        [
            AIMessage(content="", tool_calls=[_tool_call("buscar", {"q": "a"}, "1")]),
            AIMessage(content="", tool_calls=[_tool_call("buscar", {"q": "a"}, "2")]),
            AIMessage(content="listo"),
        ]
    )
    ejecuciones.clear()
    estado = _correr(repetida, [buscar], settings)
    if ejecuciones != ["a"]:
        raise AssertionError(f"la llamada repetida se ejecutó: {ejecuciones}")
    if [item["id"] for item in estado["llamadas"]] != ["1"]:
        raise AssertionError("la segunda llamada quedó registrada como ejecutada")


def _correr(llm: _LLMFalso, herramientas: list, settings: Settings) -> dict:
    grafo = construir_loop_react(llm, herramientas, settings=settings)
    return grafo.invoke(
        estado_inicial([HumanMessage(content="pregunta")]),
        config_loop(settings, user_id="smoke"),
    )


def sondas_en_vivo(settings: Settings | None = None) -> list[Resultado]:
    """Health, login, aislamiento, tool_calls y ventana. Sin servicio: OMITIDO."""
    settings = settings or obtener_settings()
    salud = _health()
    login_1, token_1 = _login(settings, "analista1")
    login_2, token_2 = _login(settings, "analista2")
    if token_1 and token_2:
        aislamiento = _aislamiento(token_1, token_2)
    else:
        aislamiento = Resultado("aislamiento", "OMITIDO", "sin token de analista1 y analista2")
    return [
        salud,
        login_1,
        login_2,
        aislamiento,
        _tool_calls(settings),
        _contexto(settings),
    ]


def _health() -> Resultado:
    try:
        respuesta = httpx.get(f"{_API}/health", timeout=8.0)
        datos = respuesta.json()
    except httpx.TransportError:
        return Resultado("health", "OMITIDO", f"no hay API en {_API}")
    except ValueError:
        return Resultado("health", "FAIL", "la API no devolvió JSON")
    componentes = ("postgres", "redis", "ollama")
    if datos.get("status") == "ok" and all(datos.get(nombre) == "ok" for nombre in componentes):
        return Resultado("health", "PASS", "")
    return Resultado("health", "FAIL", f"status={datos.get('status')}")


def _login(settings: Settings, usuario: str) -> tuple[Resultado, str]:
    secreto = settings.oidc_client_secret.get_secret_value()
    datos = {
        "grant_type": "password",
        "client_id": settings.oidc_client_id,
        "username": usuario,
        "password": os.environ.get("DEV_USER_PASSWORD", "cambiar_me"),
    }
    if secreto:
        datos["client_secret"] = secreto
    url = f"{settings.oidc_issuer.rstrip('/')}/protocol/openid-connect/token"
    try:
        respuesta = httpx.post(url, data=datos, timeout=5.0)
    except httpx.TransportError:
        return Resultado(f"login-{usuario}", "OMITIDO", "Keycloak no responde"), ""
    if respuesta.status_code != 200:
        return Resultado(f"login-{usuario}", "FAIL", f"HTTP {respuesta.status_code}"), ""
    try:
        token = respuesta.json().get("access_token") or ""
    except ValueError:
        return Resultado(f"login-{usuario}", "FAIL", "la respuesta no es JSON"), ""
    if not token:
        return Resultado(f"login-{usuario}", "FAIL", "sin access_token"), ""
    return Resultado(f"login-{usuario}", "PASS", ""), token


def _aislamiento(token_dueno: str, token_ajeno: str) -> Resultado:
    cabecera = {"Authorization": f"Bearer {token_dueno}"}
    try:
        creado = httpx.post(
            f"{_API}/presentaciones",
            json=_SOLICITUD,
            headers=cabecera,
            timeout=20.0,
        )
    except httpx.TransportError:
        return Resultado("aislamiento", "OMITIDO", f"no hay API en {_API}")
    if creado.status_code != 202:
        return Resultado(
            "aislamiento",
            "OMITIDO",
            f"no se creó el artefacto de analista1 (HTTP {creado.status_code})",
        )
    try:
        trabajo_id = creado.json().get("id")
    except ValueError:
        return Resultado("aislamiento", "FAIL", "el alta no devolvió JSON")
    if not trabajo_id:
        return Resultado("aislamiento", "FAIL", "el alta no devolvió id")
    try:
        ajeno = httpx.get(
            f"{_API}/presentaciones/{trabajo_id}",
            headers={"Authorization": f"Bearer {token_ajeno}"},
            timeout=10.0,
        )
    except httpx.TransportError:
        return Resultado("aislamiento", "OMITIDO", f"no hay API en {_API}")
    if ajeno.status_code == 404:
        return Resultado("aislamiento", "PASS", "")
    return Resultado("aislamiento", "FAIL", f"analista2 recibió HTTP {ajeno.status_code}")


def _ollama_responde(settings: Settings) -> bool:
    base = settings.ollama_base_url.rstrip("/")
    try:
        respuesta = httpx.get(f"{base}/api/version", timeout=2.0)
    except httpx.HTTPError:
        return False
    return respuesta.status_code == 200


def _tool_calls(settings: Settings) -> Resultado:
    if not _ollama_responde(settings):
        return Resultado("llm", "OMITIDO", "Ollama no responde")
    modelo = settings.llm_model_main or ""
    if not _modelo_listado(settings, modelo):
        return Resultado("llm", "FAIL", f"{modelo} no aparece en /api/tags")

    @tool
    def eco(texto: str) -> str:
        """Devuelve el texto. Úsala cuando te pidan repetir una palabra."""
        return texto

    try:
        chat = crear_chat_model(settings, semilla=SEMILLA_PRUEBAS, prioridad="copiloto")
        respuesta = chat.bind_tools([eco]).invoke(
            "Llama a la herramienta eco con texto igual a ping. No respondas en prosa."
        )
    except LLMError as exc:
        return Resultado("llm", "OMITIDO", exc.codigo)
    except Exception as exc:  # noqa: BLE001 - la sonda informa y sigue con el resto
        return Resultado("llm", "FAIL", type(exc).__name__)
    llamadas = getattr(respuesta, "tool_calls", None) or []
    if any(item.get("name") == "eco" for item in llamadas if isinstance(item, dict)):
        return Resultado("llm", "PASS", modelo)
    return Resultado("llm", "FAIL", "la respuesta no trae tool_calls de eco")


def _modelo_listado(settings: Settings, modelo: str) -> bool:
    base = settings.ollama_base_url.rstrip("/")
    try:
        respuesta = httpx.get(f"{base}/api/tags", timeout=5.0)
        respuesta.raise_for_status()
        nombres = [item.get("name", "") for item in respuesta.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return False
    return modelo in nombres or any(modelo in nombre for nombre in nombres)


def _contexto(settings: Settings) -> Resultado:
    if not _ollama_responde(settings):
        return Resultado("contexto", "OMITIDO", "Ollama no responde")
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=2.0)) as cliente:
            asignado = verificar_contexto(settings, cliente=cliente)
    except LLMError as exc:
        if exc.codigo == "LLM_CTX_INSUFICIENTE":
            return Resultado("contexto", "FAIL", str(exc))
        return Resultado("contexto", "OMITIDO", exc.codigo)
    except httpx.HTTPError:
        return Resultado("contexto", "OMITIDO", "Ollama no respondió la ventana")
    requerido = int(settings.llm_num_ctx or 0)
    if asignado >= requerido:
        return Resultado("contexto", "PASS", f"{asignado}>={requerido}")
    return Resultado("contexto", "FAIL", f"{asignado} < {requerido}")


def ejecutar() -> list[Resultado]:
    """Guardrails y, si hay servicios, las sondas en vivo."""
    try:
        probar_guardrails()
    except Exception as exc:  # noqa: BLE001 - el resumen tiene que imprimir el fallo
        guardrails = Resultado("guardrails", "FAIL", str(exc))
    else:
        guardrails = Resultado("guardrails", "PASS", "")
    return [guardrails, *sondas_en_vivo()]


def _linea(item: Resultado) -> str:
    if item.detalle:
        return f"smoke: {item.nombre} {item.estado} ({item.detalle})"
    return f"smoke: {item.nombre} {item.estado}"


def main() -> int:
    resultados = ejecutar()
    for item in resultados:
        print(_linea(item))
    cuentas = {
        estado: sum(item.estado == estado for item in resultados)
        for estado in ("PASS", "FAIL", "OMITIDO")
    }
    print(f"smoke: {cuentas['PASS']} pass, {cuentas['FAIL']} fail, {cuentas['OMITIDO']} omitido")
    return codigo_de(resultados)


if __name__ == "__main__":
    raise SystemExit(main())
