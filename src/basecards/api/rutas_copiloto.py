"""``POST /copiloto/preguntar`` y la lectura de sesiones.

La corrida va en un hilo del proceso: con el modelo grande no cabe en una
petición síncrona. ``POST`` responde 202 y el cliente consulta
``GET /copiloto/sesiones/{thread_id}``. El detalle de una llamada y el olvido
de preferencias viven en esta misma ruta. El stream SSE queda para después;
``sse-starlette`` ya está en las dependencias.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from basecards.api.auth import DETALLE_NO_ENCONTRADO, exigir_agentes, obtener_contexto
from basecards.copiloto.herramientas.comun import ids_de_llamadas
from basecards.plataforma.aprobacion import encolar, pausa_de
from basecards.plataforma.auditoria import enmascarar, resumir
from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.guardrails import recortar_resultado
from basecards.plataforma.loop_react import config_loop
from basecards.plataforma.memoria import olvidar_preferencias
from basecards.plataforma.policy import check

log = structlog.get_logger(__name__)

router = APIRouter()

_TOPE_PREGUNTA = 2000
_LIMITE_SESIONES = 20


class Pregunta(BaseModel):
    """Cuerpo del chat. La identidad del body se ignora: manda el JWT."""

    model_config = ConfigDict(extra="ignore")

    pregunta: str = Field(min_length=1, max_length=_TOPE_PREGUNTA)
    session_id: UUID | None = None
    thread_id: str | None = None

    @field_validator("pregunta")
    @classmethod
    def _sin_blanco(cls, valor: str) -> str:
        texto = valor.strip()
        if not texto:
            raise ValueError("pregunta vacía")
        return texto


def invocar_copiloto(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
    """Respaldo cuando el proceso no compiló el grafo. Las pruebas lo sustituyen."""
    configurable = config.get("configurable") or {}
    return {"respuesta": pregunta, "thread_id": configurable.get("thread_id", "")}


def interpretar_resultado(resultado: Any) -> dict[str, Any]:
    """Traduce la salida del grafo (o del stub) al estado que ve el cliente."""
    if not isinstance(resultado, dict):
        return _error("respuesta sin formato")
    pausa = pausa_de(resultado)
    if pausa is not None:
        fila = encolar(pausa)
        return {
            "estado": "esperando_aprobacion",
            "paso": "esperar_aprobacion",
            "aprobacion_id": fila["id"],
            "salida": resultado.get("salida"),
            "pasos_usados": int(resultado.get("pasos_usados") or 0),
            "error": None,
        }
    salida = resultado.get("salida")
    if salida is None and "respuesta" in resultado:
        salida = {"texto": resultado.get("respuesta")}
    if isinstance(salida, dict) and salida.get("tipo") == "fuera_de_alcance":
        estado, paso = "fuera_de_alcance", "triage"
    elif resultado.get("entregada") is True or (
        isinstance(salida, dict) and salida.get("entregada") is True
    ):
        estado, paso = "entregado", "entregar"
    else:
        estado, paso = "listo", "cierre"
    return {
        "estado": estado,
        "paso": paso,
        "salida": salida,
        "aprobacion_id": None,
        "pasos_usados": int(resultado.get("pasos_usados") or 0),
        "error": None,
    }


def _error(mensaje: str) -> dict[str, Any]:
    return {
        "estado": "error",
        "paso": "error",
        "salida": None,
        "aprobacion_id": None,
        "pasos_usados": 0,
        "error": mensaje,
    }


def _correr(
    invocar: Any,
    pregunta: str,
    config: dict[str, Any],
    sesiones: Any,
    user_id: str,
    hilo: str,
) -> None:
    try:
        resultado = invocar(pregunta, config)
        cambios = interpretar_resultado(resultado)
        cambios["llamadas"] = _llamadas_de(resultado)
    except Exception:  # noqa: BLE001 - la corrida no tumba el proceso de la API
        log.warning("copiloto_corrida_fallo")
        cambios = _error("la corrida falló")
    cambios["actualizado"] = _ahora()
    sesiones.actualizar(user_id, hilo, cambios)


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _exigir(contexto: RunContext, herramienta: str) -> None:
    veredicto = check(contexto, herramienta, {})
    if not veredicto.permitida:
        raise HTTPException(status_code=403, detail=veredicto.mensaje)


def _exigir_lectura(contexto: RunContext) -> None:
    _exigir(contexto, "copiloto_sesiones_leer")


def _llamadas_de(resultado: Any) -> list[dict[str, Any]]:
    """Las llamadas quedan en el índice, no en la vista del hilo."""
    if not isinstance(resultado, dict):
        return []
    crudas = resultado.get("llamadas") or []
    return [dict(item) for item in crudas if isinstance(item, dict)]


def _buscar_llamada(llamadas: list[dict[str, Any]], llamada_id: str) -> dict[str, Any]:
    """Acepta el id del registro o el ``ll-…`` que citó la evidencia."""
    real = ids_de_llamadas(llamadas).get(llamada_id)
    if real is None:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    for llamada in llamadas:
        if str(llamada.get("id")) == real:
            return llamada
    raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)


def _texto_resultado(valor: Any) -> str:
    """Enmascara claves sensibles y recorta. Un JSON en texto se trata como objeto."""
    dato: Any = valor
    if isinstance(valor, str):
        try:
            dato = json.loads(valor)
        except ValueError:
            return recortar_resultado(valor)
    enmascarado = enmascarar(dato)
    if isinstance(enmascarado, str):
        return recortar_resultado(enmascarado)
    return recortar_resultado(resumir(enmascarado))


def _vista_llamada(llamada: dict[str, Any]) -> dict[str, str]:
    argumentos = enmascarar(llamada.get("argumentos") or {})
    return {
        "herramienta": str(llamada.get("herramienta") or ""),
        "argumentos_resumidos": resumir(argumentos),
        "resultado": _texto_resultado(llamada.get("resultado")),
    }


def _vista_lista(registro: dict[str, Any]) -> dict[str, Any]:
    return {
        "thread_id": registro.get("thread_id"),
        "titulo": registro.get("titulo") or "",
        "estado": registro.get("estado"),
        "creado": registro.get("creado"),
        "actualizado": registro.get("actualizado"),
    }


def _vista_hilo(registro: dict[str, Any]) -> dict[str, Any]:
    return {
        "thread_id": registro.get("thread_id"),
        "estado": registro.get("estado"),
        "paso": registro.get("paso"),
        "avance": registro.get("avance") or [],
        "pasos_usados": registro.get("pasos_usados") or 0,
        "salida": registro.get("salida"),
        "aprobacion_id": registro.get("aprobacion_id"),
        "error": registro.get("error"),
    }


def _session_del_hilo(hilo: str, user_id: str) -> UUID:
    """Acepta ``{user_id}:{session_id}:copiloto``. Cualquier otro hilo es 404.

    404, y no 403, para no revelar si el recurso de otro usuario existe.
    """
    partes = hilo.split(":")
    if len(partes) != 3 or partes[0] != user_id or partes[2] != "copiloto":
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    try:
        return UUID(partes[1])
    except ValueError:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO) from None


@router.post("/copiloto/preguntar", status_code=202)
def preguntar(
    cuerpo: Pregunta,
    request: Request,
    contexto: Annotated[RunContext, Depends(exigir_agentes)],
) -> dict[str, Any]:
    """Valida el JWT, confirma la ventana del LLM y arranca el grafo en segundo plano."""
    session_id = cuerpo.session_id or contexto.session_id
    hilo = (cuerpo.thread_id or "").strip()
    if hilo:
        session_id = _session_del_hilo(hilo, contexto.user_id)
    contexto = contexto.model_copy(update={"session_id": session_id})
    if (
        getattr(request.app.state, "copiloto_exige_grafo", False)
        and getattr(request.app.state, "grafo_copiloto", None) is None
    ):
        raise HTTPException(status_code=503, detail="El grafo del Copiloto no está cargado.")
    ejecutor = getattr(request.app.state, "copiloto_ejecutor", None)
    if ejecutor is None:
        raise HTTPException(status_code=503, detail="El Copiloto no está listo.")
    settings: Settings = request.app.state.settings
    config = config_loop(settings, contexto=contexto)
    hilo = str(config["configurable"]["thread_id"])
    momento = _ahora()
    registro = {
        "thread_id": hilo,
        "run_id": str(contexto.run_id),
        "titulo": cuerpo.pregunta[:80],
        "estado": "en_proceso",
        "paso": "triage",
        "avance": [],
        "pasos_usados": 0,
        "salida": None,
        "aprobacion_id": None,
        "error": None,
        "llamadas": [],
        "creado": momento,
        "actualizado": momento,
        "user_id": contexto.user_id,
    }
    request.app.state.sesiones.guardar(contexto.user_id, hilo, registro)
    ejecutor.submit(
        _correr,
        request.app.state.invocar,
        cuerpo.pregunta,
        config,
        request.app.state.sesiones,
        contexto.user_id,
        hilo,
    )
    return {"thread_id": hilo, "run_id": str(contexto.run_id), "estado": "en_proceso"}


@router.get("/copiloto/sesiones")
def listar_sesiones(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    request: Request,
    limite: Annotated[int, Query(ge=1, le=100)] = _LIMITE_SESIONES,
) -> list[dict[str, Any]]:
    """Conversaciones del usuario del JWT. El auditor no entra."""
    _exigir_lectura(contexto)
    filas = request.app.state.sesiones.listar(contexto.user_id, limite)
    return [_vista_lista(fila) for fila in filas]


@router.get("/copiloto/sesiones/{thread_id}")
def leer_sesion(
    thread_id: str,
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    request: Request,
) -> dict[str, Any]:
    """Estado de una corrida. Un hilo ajeno responde 404."""
    _exigir_lectura(contexto)
    _session_del_hilo(thread_id, contexto.user_id)
    registro = request.app.state.sesiones.obtener(contexto.user_id, thread_id)
    if registro is None:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    return _vista_hilo(registro)


@router.get("/copiloto/sesiones/{thread_id}/llamadas/{llamada_id}")
def leer_llamada(
    thread_id: str,
    llamada_id: str,
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    request: Request,
) -> dict[str, str]:
    """Una llamada de la corrida. El resultado va recortado y enmascarado."""
    _exigir_lectura(contexto)
    _session_del_hilo(thread_id, contexto.user_id)
    registro = request.app.state.sesiones.obtener(contexto.user_id, thread_id)
    if registro is None:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    crudas = registro.get("llamadas") or []
    llamadas = [item for item in crudas if isinstance(item, dict)]
    return _vista_llamada(_buscar_llamada(llamadas, llamada_id))


@router.delete("/copiloto/preferencias", status_code=204)
def borrar_preferencias(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    request: Request,
) -> Response:
    """Borra las preferencias del usuario del JWT. Sin store no hay nada que quitar."""
    _exigir(contexto, "copiloto_preferencias_olvidar")
    store = getattr(request.app.state, "copiloto_store", None)
    if store is not None:
        olvidar_preferencias(contexto.user_id, store)
    return Response(status_code=204)
