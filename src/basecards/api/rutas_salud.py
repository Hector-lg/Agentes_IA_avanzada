"""``GET /health``: Postgres, Redis, Ollama y, si está configurado, MLflow.

Responde ``{"status": "ok"}`` solo cuando cada dependencia comprobada está
``ok``. MLflow vacío se informa como ``omitido`` y no tumba el agregado.
El cuerpo no incluye URLs ni el texto de la excepción.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import psycopg
import redis
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from basecards.plataforma.config import Settings
from basecards.plataforma.memoria import url_libpq

_TIMEOUT = httpx.Timeout(2.0, connect=2.0)

router = APIRouter()

Sonda = Callable[[Settings], str]


def sondear_postgres(settings: Settings) -> str:
    """``SELECT 1`` contra ``AGENT_DB_URL``. Cualquier fallo es ``error``."""
    try:
        with psycopg.connect(url_libpq(settings.agent_db_url), connect_timeout=2) as conexion:
            conexion.execute("SELECT 1")
        return "ok"
    except Exception:  # noqa: BLE001 - la sonda informa error y no tumba /health
        return "error"


def sondear_redis(settings: Settings) -> str:
    """``PING`` a ``REDIS_URL``."""
    cliente = None
    try:
        cliente = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        return "ok" if cliente.ping() else "error"
    except Exception:  # noqa: BLE001 - la sonda informa error y no tumba /health
        return "error"
    finally:
        if cliente is not None:
            cliente.close()


def sondear_ollama(settings: Settings) -> str:
    """``GET /api/version`` del servidor de inferencia."""
    base = settings.ollama_base_url.rstrip("/")
    try:
        with httpx.Client(timeout=_TIMEOUT) as cliente:
            respuesta = cliente.get(f"{base}/api/version")
            respuesta.raise_for_status()
        return "ok"
    except Exception:  # noqa: BLE001 - la sonda informa error y no tumba /health
        return "error"


def sondear_mlflow(settings: Settings) -> str:
    """``GET /health`` del tracking. Sin URI, la dependencia no existe todavía."""
    uri = settings.mlflow_tracking_uri.strip()
    if not uri:
        return "omitido"
    try:
        with httpx.Client(timeout=_TIMEOUT) as cliente:
            respuesta = cliente.get(f"{uri.rstrip('/')}/health")
            respuesta.raise_for_status()
        return "ok"
    except Exception:  # noqa: BLE001 - la sonda informa error y no tumba /health
        return "error"


SONDAS: dict[str, Sonda] = {
    "postgres": sondear_postgres,
    "redis": sondear_redis,
    "ollama": sondear_ollama,
    "mlflow": sondear_mlflow,
}


#: Estas sondas deciden ``status``. El backend de bitácora, cola y RAG se informa
#: aparte: ``memoria`` no degrada el agregado ni tumba el smoke.
SONDAS_AGREGADAS = frozenset({"postgres", "redis", "ollama", "mlflow"})


def agregar_estado(componentes: dict[str, str]) -> str:
    """``ok`` solo si cada sonda agregada que se comprueba está ``ok``."""
    revisados = [
        valor
        for nombre, valor in componentes.items()
        if nombre in SONDAS_AGREGADAS and valor != "omitido"
    ]
    if revisados and all(valor == "ok" for valor in revisados):
        return "ok"
    return "degradado"


def _persistencia(request: Request) -> dict[str, str]:
    """``postgres`` o ``memoria`` para auditoría, aprobaciones y RAG."""
    cruda = getattr(request.app.state, "persistencia", None)
    if not isinstance(cruda, dict):
        cruda = {}
    return {
        nombre: cruda.get(nombre, "memoria")
        for nombre in ("auditoria", "aprobaciones", "rag")
    }


@router.get("/health")
def salud(request: Request) -> JSONResponse:
    """Estado de las dependencias. No exige JWT."""
    settings: Settings = request.app.state.settings
    sondas: dict[str, Sonda] = request.app.state.sondas
    componentes = {nombre: sonda(settings) for nombre, sonda in sondas.items()}
    estado = agregar_estado(componentes)
    codigo = 200 if estado == "ok" else 503
    cuerpo = {"status": estado, **componentes, **_persistencia(request)}
    return JSONResponse(cuerpo, status_code=codigo)
