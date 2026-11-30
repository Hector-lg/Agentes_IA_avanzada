"""Subagente diagnosticar ReAct (RA-06) con fallback determinista (RA-13)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from basecards.plataforma import (
    ResultadoValidacion,
    Settings,
    config_loop,
    construir_loop_react,
    estado_inicial,
    obtener_settings,
)
from basecards.plataforma.estado import EstadoReAct
from basecards.soporte.confianza import calcular_confianza
from basecards.soporte.contexto import ContextoPrecargado, precargar_contexto
from basecards.soporte.diagnostico_determinista import Diagnostico, diagnosticar_determinista
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.herramientas_lectura import construir_herramientas_lectura

ROOT_MODULO = Path(__file__).resolve().parent
PROMPT_PATH = ROOT_MODULO / "prompts" / "diagnosticar.md"
ESQUEMA_PATH = ROOT_MODULO / "esquemas" / "diagnostico.json"

CATEGORIAS = {
    "carga_incompleta",
    "reexpresion",
    "regla_contable",
    "catalogo_nuevo",
    "cambio_estrategia",
    "deterioro_riesgo",
    "error_fuente",
    "desconocida",
}


def _cargar_prompt(max_pasos: int) -> str:
    texto = PROMPT_PATH.read_text(encoding="utf-8")
    return texto.replace("{MAX_PASOS_REACT}", str(max_pasos))


def _cargar_esquema() -> dict[str, Any]:
    return json.loads(ESQUEMA_PATH.read_text(encoding="utf-8"))


def _validador_diagnostico(salida: dict[str, Any], estado: EstadoReAct) -> ResultadoValidacion:
    if not isinstance(salida, dict) or not salida:
        return ResultadoValidacion(valido=False, error="Salida vacía o no es un objeto JSON")

    requeridos = [
        "hallazgo_id",
        "categoria_causa",
        "causa_probable",
        "solucion_sugerida",
        "evidencia",
        "incidentes_similares",
        "requiere_revision_humana",
    ]
    faltan = [k for k in requeridos if k not in salida]
    if faltan:
        return ResultadoValidacion(valido=False, error=f"Faltan campos: {', '.join(faltan)}")

    if salida.get("categoria_causa") not in CATEGORIAS:
        return ResultadoValidacion(valido=False, error="categoria_causa inválida")

    ids_reales = {str(c.get("id")) for c in (estado.get("llamadas") or [])}
    evidencia = salida.get("evidencia") or []
    if not isinstance(evidencia, list):
        return ResultadoValidacion(valido=False, error="evidencia debe ser lista")
    for item in evidencia:
        if not isinstance(item, dict):
            return ResultadoValidacion(valido=False, error="elemento de evidencia inválido")
        lid = str(item.get("llamada_id") or "")
        if lid not in ids_reales:
            return ResultadoValidacion(
                valido=False,
                error=f"llamada_id {lid!r} no existe en el registro de llamadas",
                requiere_revision=True,
            )

    return ResultadoValidacion(
        valido=True,
        requiere_revision=bool(salida.get("requiere_revision_humana")),
    )


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _mensaje_usuario(hallazgo: Hallazgo, contexto: ContextoPrecargado) -> str:
    return (
        "Diagnostica el siguiente hallazgo. Responde solo con JSON del esquema.\n"
        f"<contexto_precargado>\n{_json(contexto.to_dict())}\n</contexto_precargado>\n"
        f"<datos fuente=\"hallazgo\">\n{_json(hallazgo.to_dict())}\n</datos>\n"
        f"<datos fuente=\"esquema\">\n{_json(_cargar_esquema())}\n</datos>"
    )


def _diagnostico_desde_salida(
    salida: dict[str, Any],
    hallazgo: Hallazgo,
    *,
    pendiente: bool = False,
) -> Diagnostico:
    return Diagnostico(
        hallazgo_id=str(salida.get("hallazgo_id") or hallazgo.detalle.get("hallazgo_id") or hallazgo.regla_id),
        categoria_causa=str(salida.get("categoria_causa") or "desconocida"),
        causa_probable=str(salida.get("causa_probable") or "")[:800],
        solucion_sugerida=str(salida.get("solucion_sugerida") or "")[:800],
        evidencia=list(salida.get("evidencia") or []),
        incidentes_similares=[str(x) for x in (salida.get("incidentes_similares") or [])][:5],
        requiere_revision_humana=bool(salida.get("requiere_revision_humana")),
        pendiente_de_diagnostico=pendiente,
        fuente="llm" if not pendiente else "determinista",
    )


def diagnosticar_hallazgo(
    hallazgo: Hallazgo,
    *,
    llm: Any | None = None,
    contexto: ContextoPrecargado | None = None,
    settings: Settings | None = None,
    forzar_determinista: bool = False,
    usar_llm_si_prioridad_baja: bool = False,
) -> Diagnostico:
    """Corre ReAct si hay LLM; si no, o si falla / perfil lo limita → RA-13.

    En perfil S solo se usa LLM para prioridad alta/crítica (salvo override).
    """
    ctx = contexto or precargar_contexto(hallazgo)
    prio = ((hallazgo.detalle or {}).get("prioridad") or {}).get("prioridad")
    settings = settings or obtener_settings()

    # Perfil S: solo Alta/Crítica con LLM
    prioridad_ok = (prio or "").lower() in {"alta", "critica"} or usar_llm_si_prioridad_baja
    perfil = getattr(settings.perfil, "value", settings.perfil)
    if forzar_determinista or llm is None or (str(perfil) == "S" and not prioridad_ok and prio):
        diag = diagnosticar_determinista(
            hallazgo,
            incidentes_similares=[str(i.get("incidente_id")) for i in ctx.incidentes_similares],
        )
        conf = calcular_confianza(
            hallazgo,
            similitud_max_incidente=ctx.similitud_max,
            consistencia=1.0,
        )
        diag.requiere_revision_humana = conf.requiere_revision_humana
        return diag

    try:
        herramientas = construir_herramientas_lectura(hallazgo)
        grafo = construir_loop_react(
            llm,
            herramientas,
            _validador_diagnostico,
            settings=settings,
        )
        mensajes = [
            SystemMessage(content=_cargar_prompt(settings.max_pasos_react)),
            HumanMessage(content=_mensaje_usuario(hallazgo, ctx)),
        ]
        estado = estado_inicial(mensajes, contexto_precargado=ctx.to_dict())
        final = grafo.invoke(estado, config=config_loop(settings))
        salida = final.get("salida") or {}
        if not salida:
            raise RuntimeError(final.get("motivo_cierre") or "sin salida del LLM")

        diag = _diagnostico_desde_salida(salida, hallazgo, pendiente=False)
        # Confianza y revisión las decide el código
        conf = calcular_confianza(
            hallazgo,
            similitud_max_incidente=ctx.similitud_max,
            consistencia=0.5 if diag.categoria_causa == "desconocida" else 1.0,
            llm_pide_revision=bool(salida.get("requiere_revision_humana")),
            pasos_agotados=final.get("motivo_cierre") not in {None, "ok"},
            esquema_invalido=final.get("motivo_cierre") == "salida_invalida",
        )
        diag.requiere_revision_humana = conf.requiere_revision_humana or bool(
            final.get("requiere_revision_humana")
        )
        return diag
    except Exception:  # noqa: BLE001 — fallback RA-13 si el loop ReAct falla
        diag = diagnosticar_determinista(
            hallazgo,
            incidentes_similares=[str(i.get("incidente_id")) for i in ctx.incidentes_similares],
        )
        diag.pendiente_de_diagnostico = True
        diag.fuente = "determinista"
        return diag
