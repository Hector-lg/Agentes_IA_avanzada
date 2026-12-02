"""Rutas de presentaciones (E6): generar, consultar, descargar y decidir.

Todas exigen el JWT (RP-03). La identidad sale del token; el cuerpo nunca la
elige. Generar con el LLM exige además que la ventana del LLM esté verificada
(RP-09); la redacción de prueba no la necesita.

    GET  /presentaciones/skills                 skills aprobadas y válidas
    POST /presentaciones                        crea el trabajo (202)
    GET  /presentaciones                        mis trabajos y los que esperan mi aprobación
    GET  /presentaciones/{id}                   estado, verificación y pausa pendiente
    GET  /presentaciones/{id}/archivo           .pptx (?formato=pdf o ?formato=ejemplo)
    GET  /presentaciones/{id}/miniaturas/{n}    PNG de la diapositiva n (desde 0)
    POST /presentaciones/{id}/decision          aprobar, solicitar_cambios o rechazar
    POST /presentaciones/skills                 pedir una skill nueva desde una aprobada

La decisión vive aquí y no en ``POST /aprobaciones/{id}`` (issue 13, plataforma
común): esa ruta genérica puede delegar en esta cuando exista la cola.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from basecards.api.auth import obtener_contexto
from basecards.plataforma.contexto import RunContext
from basecards.presentaciones.servicio import (
    Identidad,
    ServicioError,
    ServicioPresentaciones,
    Trabajo,
)

router = APIRouter(prefix="/presentaciones", tags=["presentaciones"])

TIPOS_POR_EXTENSION = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}
TIPOS = {
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "ejemplo": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


class SolicitudPresentacion(BaseModel):
    """Qué generar. La identidad del body se ignora: manda el JWT."""

    model_config = ConfigDict(extra="ignore")

    skill: str = Field(min_length=2, max_length=64)
    cohorte: str = Field(pattern=r"^(?:\d{6}|todas)$")
    corte: str | None = Field(default=None, pattern=r"^\d{6}$")
    mob_min: int = Field(ge=0, le=60)
    mob_max: int = Field(ge=0, le=60)
    redaccion: Literal["llm", "plantilla"] = "llm"
    presentado_por: str | None = Field(default=None, max_length=80)


class SolicitudSkill(BaseModel):
    """Pedir una skill nueva a partir de una aprobada. La identidad la pone el JWT."""

    model_config = ConfigDict(extra="ignore")

    base: str = Field(min_length=2, max_length=64)
    nombre: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    motivo: str = Field(min_length=3, max_length=1000)
    formato: Literal["pptx", "docx"] | None = None
    cohorte: str = Field(default="todas", pattern=r"^(?:\d{6}|todas)$")
    corte: str | None = Field(default=None, pattern=r"^\d{6}$")
    mob_min: int = Field(default=0, ge=0, le=60)
    mob_max: int = Field(default=12, ge=0, le=60)
    redaccion: Literal["llm", "plantilla"] = "llm"
    presentado_por: str | None = Field(default=None, max_length=80)


def _exigir_llm(request: Request, redaccion: str) -> None:
    if redaccion == "llm" and not getattr(request.app.state, "agentes_disponibles", False):
        motivo = getattr(request.app.state, "motivo_agentes", "") or "El LLM no está disponible."
        raise HTTPException(status_code=503, detail=motivo)


class Decision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    decision: Literal["aprobar", "solicitar_cambios", "rechazar"]
    comentarios: str | None = Field(default=None, max_length=2000)


def servicio_de(request: Request) -> ServicioPresentaciones:
    """El servicio de la app; se crea la primera vez que se usa."""
    servicio = getattr(request.app.state, "presentaciones", None)
    if servicio is None:
        servicio = ServicioPresentaciones(
            checkpointer=getattr(request.app.state, "presentaciones_checkpointer", None)
        )
        request.app.state.presentaciones = servicio
    return servicio


def identidad_de(contexto: RunContext) -> Identidad:
    return Identidad(user_id=contexto.user_id, roles=tuple(contexto.roles), area=contexto.area)


Contexto = Annotated[RunContext, Depends(obtener_contexto)]
Servicio = Annotated[ServicioPresentaciones, Depends(servicio_de)]


def _http(exc: ServicioError) -> HTTPException:
    return HTTPException(status_code=exc.estado_http, detail=exc.mensaje)


def vista(trabajo: Trabajo) -> dict[str, Any]:
    """El trabajo sin rutas del servidor: el cliente descarga por id."""
    pendiente = dict(trabajo.pendiente or {})
    if pendiente.get("ruta"):
        pendiente["ruta"] = Path(str(pendiente["ruta"])).name
    pendiente.pop("miniaturas", None)
    deck = pendiente.get("deck_ejemplo")
    if isinstance(deck, dict):
        # El deck de ejemplo se descarga con ?formato=ejemplo; aquí solo va su nombre.
        pendiente["deck_ejemplo"] = {
            "archivo": Path(str(deck["ruta"])).name
            if deck.get("ruta") and Path(str(deck["ruta"])).is_file()
            else None,
            "verificacion": deck.get("verificacion"),
            "cifras_clave": deck.get("cifras_clave") or {},
        }
    promocion = dict(trabajo.promocion or {})
    promocion.pop("ruta", None)
    return {
        "id": trabajo.id,
        "user_id": trabajo.user_id,
        "skill": trabajo.skill,
        "cohorte": trabajo.cohorte,
        "corte": trabajo.corte,
        "mob_min": trabajo.mob_min,
        "mob_max": trabajo.mob_max,
        "redaccion": trabajo.redaccion,
        "estado": trabajo.estado,
        "creado": trabajo.creado,
        "actualizado": trabajo.actualizado,
        "pendiente": pendiente or None,
        "verificacion": trabajo.verificacion,
        "miniaturas": len(trabajo.miniaturas),
        "archivo_pptx": next(
            (
                Path(r).name
                for r in (trabajo.ruta_salida, trabajo.ruta_pptx)
                if r and Path(r).is_file()
            ),
            None,
        ),
        "publicado": trabajo.estado == "publicado",
        "tiene_pdf": bool(trabajo.ruta_pdf),
        "error": trabajo.error,
        "decisiones": trabajo.decisiones,
        "paso": trabajo.paso,
        "avance": trabajo.avance,
        "promocion": promocion or None,
    }


@router.get("/skills")
def listar_skills(contexto: Contexto, servicio: Servicio) -> list[dict[str, Any]]:
    del contexto
    return [
        {
            "nombre": s.nombre,
            "version": s.version,
            "descripcion": s.descripcion,
            "salidas": s.salidas,
        }
        for s in servicio.skills()
    ]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def crear(
    cuerpo: SolicitudPresentacion,
    request: Request,
    contexto: Contexto,
    servicio: Servicio,
) -> dict[str, Any]:
    if cuerpo.redaccion == "llm" and not getattr(request.app.state, "agentes_disponibles", False):
        motivo = getattr(request.app.state, "motivo_agentes", "") or "El LLM no está disponible."
        raise HTTPException(status_code=503, detail=motivo)
    try:
        trabajo = servicio.iniciar(
            identidad_de(contexto),
            skill=cuerpo.skill,
            cohorte=cuerpo.cohorte,
            corte=cuerpo.corte,
            mob_min=cuerpo.mob_min,
            mob_max=cuerpo.mob_max,
            redaccion=cuerpo.redaccion,
            presentado_por=cuerpo.presentado_por,
        )
    except ServicioError as exc:
        raise _http(exc) from exc
    return vista(trabajo)


@router.post("/skills", status_code=status.HTTP_202_ACCEPTED)
def solicitar_skill(
    cuerpo: SolicitudSkill,
    request: Request,
    contexto: Contexto,
    servicio: Servicio,
) -> dict[str, Any]:
    """Crea el borrador de la skill pedida y lanza su aprobación (``lider_riesgo``)."""
    _exigir_llm(request, cuerpo.redaccion)
    try:
        trabajo = servicio.solicitar_skill(
            identidad_de(contexto), **cuerpo.model_dump(exclude_none=False)
        )
    except ServicioError as exc:
        raise _http(exc) from exc
    return vista(trabajo)


@router.get("")
def listar(contexto: Contexto, servicio: Servicio) -> list[dict[str, Any]]:
    return [vista(t) for t in servicio.listar(identidad_de(contexto))]


@router.get("/{trabajo_id}")
def obtener(trabajo_id: str, contexto: Contexto, servicio: Servicio) -> dict[str, Any]:
    try:
        return vista(servicio.obtener(identidad_de(contexto), trabajo_id))
    except ServicioError as exc:
        raise _http(exc) from exc


@router.get("/{trabajo_id}/archivo")
def descargar(
    trabajo_id: str,
    contexto: Contexto,
    servicio: Servicio,
    formato: Literal["pptx", "documento", "pdf", "ejemplo"] = "pptx",
) -> FileResponse:
    try:
        ruta = servicio.archivo(identidad_de(contexto), trabajo_id, formato)
    except ServicioError as exc:
        raise _http(exc) from exc
    tipo = TIPOS_POR_EXTENSION.get(
        ruta.suffix.lower(), TIPOS.get(formato, "application/octet-stream")
    )
    return FileResponse(ruta, media_type=tipo, filename=ruta.name)


@router.get("/{trabajo_id}/miniaturas/{indice}")
def miniatura(trabajo_id: str, indice: int, contexto: Contexto, servicio: Servicio) -> FileResponse:
    try:
        ruta = servicio.miniatura(identidad_de(contexto), trabajo_id, indice)
    except ServicioError as exc:
        raise _http(exc) from exc
    return FileResponse(ruta, media_type="image/png")


@router.post("/{trabajo_id}/decision", status_code=status.HTTP_202_ACCEPTED)
def decidir(
    trabajo_id: str, cuerpo: Decision, contexto: Contexto, servicio: Servicio
) -> dict[str, Any]:
    try:
        trabajo = servicio.decidir(
            identidad_de(contexto),
            trabajo_id,
            decision=cuerpo.decision,
            comentarios=cuerpo.comentarios,
        )
    except ServicioError as exc:
        raise _http(exc) from exc
    return vista(trabajo)
