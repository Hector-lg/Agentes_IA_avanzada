"""Aplicación FastAPI: identidad, salud, rutas de agentes y del MPDC.

``crear_app`` arma el proceso. En el arranque corre ``verificar_contexto``
(RP-09). Si falla, o si no hay red con el LLM, la app igual queda arriba:
``/health`` responde y las rutas de agentes devuelven 503.

``montar_score_cohorte`` monta las rutas del MPDC del Integrante 1
(``POST /score-cohorte``, ``/salud``, ``/modelo``, ``/ranking-estrategias`` y
``/cohortes``). El ``app`` de este módulo, el que levanta uvicorn, carga el
MPDC de las variables de entorno al arrancar. ``crear_app()`` sin
``cargar_mpdc`` no lo carga, así las pruebas de la plataforma no leen el corte.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any

import httpx
import structlog
from fastapi import FastAPI

from basecards.api.rutas_aprobaciones import router as router_aprobaciones
from basecards.api.rutas_auditoria import router as router_auditoria
from basecards.api.rutas_copiloto import invocar_copiloto
from basecards.api.rutas_copiloto import router as router_copiloto
from basecards.api.rutas_mpdc import Estado as EstadoMPDC
from basecards.api.rutas_mpdc import estado_desde_entorno
from basecards.api.rutas_mpdc import router as router_mpdc
from basecards.api.rutas_presentaciones import router as router_presentaciones
from basecards.api.rutas_salud import SONDAS, Sonda
from basecards.api.rutas_salud import router as router_salud
from basecards.api.sesiones_copiloto import IndiceMemoria, IndiceStore
from basecards.plataforma.config import Settings, obtener_settings
from basecards.plataforma.llm import LLMError, verificar_contexto

log = structlog.get_logger(__name__)

#: El cliente propio de ``verificar_contexto`` espera 120 s. Aquí la conexión
#: corta pronto si el host no está, y la lectura deja margen para cargar el modelo.
_TIMEOUT_VENTANA = httpx.Timeout(30.0, connect=2.0)

Invocar = Callable[[str, dict[str, Any]], dict[str, Any]]
Verificar = Callable[..., int]


def montar_score_cohorte(
    aplicacion: FastAPI, mpdc: EstadoMPDC | None = None, *, cargar: bool = False
) -> None:
    """Monta las rutas del MPDC. Con ``cargar``, el arranque lo lee de las variables.

    Sin ``mpdc`` ni ``cargar``, las rutas del MPDC responden 503.
    """
    aplicacion.state.mpdc = mpdc if mpdc is not None else EstadoMPDC(error="no se cargó")
    aplicacion.state.cargar_mpdc = mpdc is None and cargar
    aplicacion.include_router(router_mpdc)


def _agent_db_configurada(settings: Settings) -> bool:
    """Evita usar el DSN predeterminado cuando no se configuró AGENT_DB_URL."""
    if os.environ.get("AGENT_DB_URL", "").strip():
        return True
    campos = getattr(settings, "model_fields_set", set())
    if "agent_db_url" in campos:
        return bool(settings.agent_db_url.strip())
    predeterminado = Settings.model_fields["agent_db_url"].default
    return bool(settings.agent_db_url.strip()) and settings.agent_db_url != predeterminado


def _cerrar_conexion(recurso: Any) -> None:
    """Cierra ``.conn`` si el checkpointer o el store la dejaron abierta."""
    conexion = getattr(recurso, "conn", None)
    cerrar = getattr(conexion, "close", None)
    if callable(cerrar):
        cerrar()


def _marcar_backend(aplicacion: FastAPI, nombre: str, en_postgres: bool) -> None:
    """Deja en ``/health`` el backend real. Memoria se avisa y no tumba el proceso."""
    valor = "postgres" if en_postgres else "memoria"
    aplicacion.state.persistencia[nombre] = valor
    if not en_postgres:
        log.warning(f"{nombre}_en_memoria")


def _saver_real(saver: Any) -> bool:
    """Un doble de prueba no tiene ``conn.execute``. Con ese no se arma el grafo."""
    conexion = getattr(saver, "conn", None)
    return callable(getattr(conexion, "execute", None))


def _corte_activo(aplicacion: FastAPI) -> int | None:
    """El corte que ya cargó el MPDC, o ``FECHA_CORTE`` si el modelo no arrancó."""
    mpdc = getattr(aplicacion.state, "mpdc", None)
    corte = getattr(mpdc, "corte", None)
    if isinstance(corte, int):
        return corte
    crudo = os.environ.get("FECHA_CORTE", "").strip()
    if crudo.isdigit():
        return int(crudo)
    return None


def _correr_grafo(grafo: Any, corte: int) -> Invocar:
    """Adapta el grafo compilado a ``app.state.invocar(pregunta, config)``."""

    def invocar(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
        from basecards.copiloto.estado import estado_inicial_copiloto

        configurable = config.get("configurable") or {}
        run_id = str(configurable.get("run_id") or "")
        estado = estado_inicial_copiloto(pregunta, run_id, {"corte": corte})
        resultado = grafo.invoke(estado, config)
        if isinstance(resultado, dict):
            return resultado
        return {"salida": resultado}

    return invocar


def _armar_copiloto(aplicacion: FastAPI, settings: Settings, saver: Any) -> None:
    """Compila el Copiloto una vez. Si el cubo o el modelo no arrancan, la API sigue.

    ``preguntar`` responde 503 mientras ``grafo_copiloto`` siga en ``None`` y el
    proceso haya pedido el grafo real (``copiloto_exige_grafo``).
    """
    if saver is None or not _saver_real(saver):
        return
    try:
        from basecards.copiloto.grafo import construir_grafo_copiloto
        from basecards.copiloto.herramientas import herramientas_copiloto
        from basecards.copiloto.herramientas.cubo import CuboDuckDB
        from basecards.copiloto.herramientas.modelo import ModeloMPDC
        from basecards.plataforma.aprobacion import registrar_grafo
        from basecards.plataforma.llm import crear_chat_model

        corte = _corte_activo(aplicacion)
        if corte is None:
            raise RuntimeError("sin corte")
        cubo = CuboDuckDB.desde_corte(corte)
        modelo = ModeloMPDC(lambda: aplicacion.state.mpdc)
        herramientas = herramientas_copiloto(cubo, modelo)
        # Todas las llamadas del Copiloto (triage, análisis y reporte) entran como copiloto, con
        # LLM_MODEL_FAST (igual al principal mientras no se cambie en el entorno).
        llm = crear_chat_model(
            settings,
            prioridad="copiloto",
            rapido=True,
            razonamiento=None if settings.copiloto_razonamiento else False,
        )
        grafo = construir_grafo_copiloto(llm, herramientas, saver, settings=settings)
        registrar_grafo("copiloto", grafo)
        aplicacion.state.grafo_copiloto = grafo
        aplicacion.state.invocar = _correr_grafo(grafo, corte)
    except Exception:  # noqa: BLE001 - sin cubo o sin modelo el proceso sigue y preguntar da 503
        log.warning("copiloto_sin_grafo")
        aplicacion.state.grafo_copiloto = None
        return
    try:
        from basecards.plataforma.memoria import crear_store

        store = crear_store(settings)
    except Exception:  # noqa: BLE001 - el índice de sesiones se queda en memoria
        log.warning("copiloto_sesiones_en_memoria")
        return
    aplicacion.state.copiloto_store = store
    aplicacion.state.sesiones = IndiceStore(store)


@asynccontextmanager
async def _lifespan(aplicacion: FastAPI):
    verificar: Verificar = aplicacion.state.verificar
    settings: Settings = aplicacion.state.settings
    try:
        with httpx.Client(timeout=_TIMEOUT_VENTANA) as cliente:
            verificar(settings, cliente=cliente)
    except LLMError as exc:
        aplicacion.state.agentes_disponibles = False
        aplicacion.state.motivo_agentes = str(exc)
    except Exception as exc:  # noqa: BLE001 - el proceso sigue y los agentes responden 503
        aplicacion.state.agentes_disponibles = False
        aplicacion.state.motivo_agentes = (
            f"No se pudo verificar la ventana de contexto del LLM: {exc}"
        )
    else:
        aplicacion.state.agentes_disponibles = True
        aplicacion.state.motivo_agentes = ""
    if aplicacion.state.cargar_mpdc:
        aplicacion.state.mpdc = estado_desde_entorno()

    saver_creado = None
    if (
        aplicacion.state.produccion
        and getattr(aplicacion.state, "presentaciones", None) is None
        and getattr(aplicacion.state, "presentaciones_checkpointer", None) is None
        and _agent_db_configurada(settings)
    ):
        from basecards.plataforma.memoria import crear_checkpointer

        try:
            saver_creado = crear_checkpointer(settings)
        except Exception:  # noqa: BLE001 - E6 continúa con InMemorySaver
            saver_creado = None
        aplicacion.state.presentaciones_checkpointer = saver_creado

    from basecards.plataforma.aprobacion import usar_postgres as usar_aprobaciones
    from basecards.plataforma.auditoria import usar_postgres as usar_auditoria
    from basecards.plataforma.rag import usar_postgres as usar_rag
    from basecards.plataforma.semaforo import obtener_semaforo

    _marcar_backend(aplicacion, "auditoria", usar_auditoria(settings.app_db_url))
    _marcar_backend(aplicacion, "aprobaciones", usar_aprobaciones(settings.app_db_url))
    _marcar_backend(aplicacion, "rag", usar_rag(settings.app_db_url))
    obtener_semaforo(settings)
    if aplicacion.state.copiloto_exige_grafo:
        _armar_copiloto(aplicacion, settings, saver_creado)
    ejecutor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="copiloto")
    aplicacion.state.copiloto_ejecutor = ejecutor
    try:
        yield
    finally:
        ejecutor.shutdown(wait=True)
        aplicacion.state.copiloto_ejecutor = None
        store = getattr(aplicacion.state, "copiloto_store", None)
        if store is not None:
            _cerrar_conexion(store)
            aplicacion.state.copiloto_store = None
        if saver_creado is not None:
            _cerrar_conexion(saver_creado)
            aplicacion.state.presentaciones_checkpointer = None


def crear_app(
    settings: Settings | None = None,
    *,
    verificar: Verificar | None = None,
    sondas: dict[str, Sonda] | None = None,
    invocar: Invocar | None = None,
    clave_jwt: Any | None = None,
    mpdc: EstadoMPDC | None = None,
    cargar_mpdc: bool = False,
    presentaciones: Any | None = None,
    produccion: bool = False,
) -> FastAPI:
    """Construye la API. ``clave_jwt`` solo la usan las pruebas, en lugar del JWKS.

    ``mpdc`` fija el estado del MPDC (pruebas); ``cargar_mpdc`` lo carga al arrancar.
    ``presentaciones`` inyecta el servicio E6; sin él se crea al primer uso.
    ``produccion`` habilita el checkpointer en Postgres y, con él, el grafo del Copiloto.
    """
    aplicacion = FastAPI(title="Base Cards", lifespan=_lifespan)
    aplicacion.state.settings = settings or obtener_settings()
    aplicacion.state.verificar = verificar or verificar_contexto
    aplicacion.state.sondas = dict(sondas or SONDAS)
    aplicacion.state.invocar = invocar or invocar_copiloto
    aplicacion.state.clave_jwt = clave_jwt
    aplicacion.state.agentes_disponibles = False
    aplicacion.state.motivo_agentes = "La verificación de contexto todavía no corrió."
    aplicacion.state.persistencia = {
        "auditoria": "memoria",
        "aprobaciones": "memoria",
        "rag": "memoria",
    }
    aplicacion.state.sesiones = IndiceMemoria()
    aplicacion.state.grafo_copiloto = None
    aplicacion.state.copiloto_store = None
    aplicacion.state.copiloto_ejecutor = None
    aplicacion.state.copiloto_exige_grafo = produccion and invocar is None
    aplicacion.include_router(router_salud)
    aplicacion.include_router(router_copiloto)
    aplicacion.include_router(router_aprobaciones)
    aplicacion.include_router(router_auditoria)
    aplicacion.state.presentaciones = presentaciones
    aplicacion.state.presentaciones_checkpointer = None
    aplicacion.state.produccion = produccion
    aplicacion.include_router(router_presentaciones)
    montar_score_cohorte(aplicacion, mpdc, cargar=cargar_mpdc)
    return aplicacion


app = crear_app(cargar_mpdc=True, produccion=True)
