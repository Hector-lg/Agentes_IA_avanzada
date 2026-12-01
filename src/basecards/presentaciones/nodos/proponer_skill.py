"""Nodos de la propuesta y aprobación de skills (RB-07, RB-08, S-09, ADR-10).

Flujo dentro del grafo de presentaciones::

    validar_paquete ─(campos o categorías nuevas)→ proponer_skill → probar_skill
        → preparar_aprobacion_skill → interrupt_skill ⏸ → registrar_decision_skill
        ─(aprobar)→ promover_skill → calcular_metricas …
        ─(solicitar_cambios | rechazar | vencida)→ fin

- ``proponer_skill`` escribe el borrador en ``skills/borradores/{user_id}/`` y nunca en
  ``aprobadas/``.
- ``probar_skill`` corre ``skill_validar`` y ``skillctl test``; si algo falla, el grafo
  termina en error y **no** se pide la aprobación.
- ``preparar_aprobacion_skill`` arma lo que ve el aprobador: diff, deck de ejemplo verificado,
  cifras clave, motivo, versión propuesta y vencimiento.
- ``interrupt_skill`` solo construye el payload y llama a ``interrupt()``: no tiene efectos
  secundarios. Al reanudarse revisa la identidad **de quien decide** (rol ``lider_riesgo``,
  distinto de quien propuso).
- ``registrar_decision_skill`` deja la decisión en la bitácora (idempotente por id) y aparta el
  borrador rechazado o vencido. ``promover_skill`` mueve, versiona y etiqueta; es idempotente.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from basecards.presentaciones.nodos.comun import (
    capturar_error,
    error,
    obtener_run_contexto,
    propietario,
)

DECISIONES_SKILL = ("aprobar", "solicitar_cambios", "rechazar", "vencida")
ROL_APROBADOR = "lider_riesgo"
ROL_SISTEMA = "sistema"
AGENTE = "presentaciones"
CUENTA_AGENTE = "svc-agente-presentaciones"


def _como_dict(valor: Any) -> dict[str, Any]:
    if valor is None:
        return {}
    if isinstance(valor, dict):
        return dict(valor)
    if hasattr(valor, "model_dump"):
        return valor.model_dump(mode="json")
    if is_dataclass(valor):
        return asdict(valor)
    if hasattr(valor, "a_dict"):
        return valor.a_dict()
    return dict(vars(valor))


def _ruta(skill: Any) -> Path:
    ruta = skill.get("ruta") if isinstance(skill, dict) else skill
    if not isinstance(ruta, str) or not ruta.strip():
        raise ValueError("skill.ruta debe ser una ruta")
    return Path(ruta).expanduser().resolve()


def _nombre(skill: Any) -> str:
    if isinstance(skill, dict) and skill.get("nombre"):
        return str(skill["nombre"])
    return _ruta(skill).name


def motivo_desde_novedades(novedades: dict[str, Any]) -> str:
    """El motivo del cambio, escrito por código a partir de lo detectado (sin LLM)."""
    partes = []
    columnas = sorted(novedades.get("columnas_nuevas") or {})
    if columnas:
        partes.append("campos nuevos " + ", ".join(columnas))
    for columna, valores in sorted((novedades.get("categorias_nuevas") or {}).items()):
        partes.append(f"categorías nuevas de {columna}: " + ", ".join(map(str, valores)))
    return ("El paquete trae " + "; ".join(partes) + ".") if partes else "Cambio propuesto."


def _thread_id(config: RunnableConfig) -> str:
    return str((config.get("configurable") or {}).get("thread_id") or "sin-hilo")


def crear_nodos_skill(dependencias: Any) -> dict[str, Callable[..., Any]]:
    """Nodos y rutas de la propuesta de skills con las herramientas inyectadas."""
    reloj: Callable[[], datetime] = dependencias.reloj or (lambda: datetime.now(UTC))

    def validar_paquete(state: dict[str, Any]) -> dict[str, Any]:
        if dependencias.paquete_validar is None:
            return {"novedades": None, "error": None}
        try:
            resultado = dependencias.paquete_validar(
                _ruta(state["skill"]), datos=state.get("datos"), tabla=state.get("tabla")
            )
            return {"novedades": _como_dict(resultado), "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "validar_paquete")}

    def ruta_despues_paquete(state: dict[str, Any]) -> str:
        if state.get("error"):
            return "error"
        novedades = state.get("novedades") or {}
        hay = novedades.get("columnas_nuevas") or novedades.get("categorias_nuevas")
        return "proponer_skill" if hay else "calcular_metricas"

    def proponer_skill(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        if dependencias.skill_proponer_borrador is None:
            return {
                "error": error(
                    "E-SKL-070",
                    "el paquete trae campos o categorías que la skill no conoce",
                    "proponer_skill",
                )
            }
        try:
            autor = propietario(config)
            novedades = state.get("novedades") or {}
            base = _nombre(state["skill"])
            borrador = _como_dict(
                dependencias.skill_proponer_borrador(
                    base,
                    autor,
                    motivo=motivo_desde_novedades(novedades),
                    columnas_nuevas=novedades.get("columnas_nuevas") or {},
                    categorias_nuevas=novedades.get("categorias_nuevas") or {},
                )
            )
            skill = {
                "ruta": borrador["ruta"],
                "nombre": base,
                "origen": "borradores",
                "version": borrador["version"],
                "base_ruta": borrador.get("base"),
                "requiere_aprobacion": True,
            }
            return {"skill": skill, "borrador_skill": borrador, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "proponer_skill")}

    def probar_skill(state: dict[str, Any]) -> dict[str, Any]:
        try:
            ruta = _ruta(state["skill"])
            validacion = _como_dict(dependencias.skill_validar(ruta))
            if not validacion.get("valido"):
                codigos = [h.get("codigo") for h in validacion.get("errores") or []]
                return {
                    "error": error(
                        "E-SKL-081", f"la skill propuesta no valida: {codigos}", "probar_skill"
                    )
                }
            prueba: dict[str, Any] = {"validacion": True, "pruebas": None}
            if dependencias.skill_probar is not None:
                resultado = _como_dict(dependencias.skill_probar(ruta))
                prueba["pruebas"] = resultado
                if int(resultado.get("codigo", 1)) != 0:
                    salida = str(resultado.get("salida", ""))[-600:]
                    return {
                        "prueba_skill": prueba,
                        "error": error(
                            "E-SKL-080",
                            f"skillctl test falló; no se pide la aprobación: {salida}",
                            "probar_skill",
                        ),
                    }
            return {"prueba_skill": prueba, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "probar_skill")}

    def preparar_aprobacion_skill(state: dict[str, Any]) -> dict[str, Any]:
        try:
            skill = state["skill"]
            deck: dict[str, Any] | None = None
            if dependencias.deck_ejemplo is not None and state.get("ruta_pptx"):
                version = skill.get("version") if isinstance(skill, dict) else None
                salida = (
                    Path(state["ruta_pptx"]).parent
                    / "ejemplo"
                    / f"{_nombre(skill)}-{version or 'borrador'}_ejemplo.pptx"
                )
                deck = _como_dict(
                    dependencias.deck_ejemplo(
                        _ruta(skill),
                        salida,
                        cohorte=state["cohorte"],
                        mob_min=state["mob_min"],
                        mob_max=state["mob_max"],
                        datos=state.get("datos"),
                        corte=state.get("corte"),
                    )
                )
                discrepancias = int((deck.get("verificacion") or {}).get("discrepancias", 0) or 0)
                if discrepancias:
                    return {
                        "deck_ejemplo": deck,
                        "error": error(
                            "E-GRA-002",
                            f"el deck de ejemplo tiene {discrepancias} discrepancias",
                            "preparar_aprobacion_skill",
                        ),
                    }
                if state.get("solicitar_miniaturas") and dependencias.documento_miniaturas:
                    miniaturas = dependencias.documento_miniaturas(
                        deck["ruta"],
                        str(salida.parent / "miniaturas"),
                        runner=dependencias.sandbox_runner,
                    )
                    deck["miniaturas"] = [str(m) for m in miniaturas]
            ahora = reloj()
            vence = ahora + timedelta(hours=dependencias.plazo_aprobacion_horas)
            return {
                "deck_ejemplo": deck,
                "solicitada_en": ahora.isoformat(timespec="seconds"),
                "vence_en": vence.isoformat(timespec="seconds"),
                "error": None,
            }
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "preparar_aprobacion_skill")}

    def interrupt_skill(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        """Sin efectos secundarios (ADR-10): payload, ``interrupt()`` y validación."""
        skill = state.get("skill") if isinstance(state.get("skill"), dict) else {}
        borrador = state.get("borrador_skill") or {}
        diff = borrador.get("diff") or skill.get("diff") or {}
        deck = state.get("deck_ejemplo") or {}
        payload = {
            "tipo": "aprobacion_skill",
            "skill": _nombre(state["skill"]),
            "version_actual": diff.get("version_actual") or borrador.get("version_base"),
            "version_propuesta": skill.get("version"),
            "cambio": diff.get("cambio") or borrador.get("cambio"),
            "motivo": borrador.get("motivo") or skill.get("motivo"),
            "diff": diff,
            "deck_ejemplo": deck or None,
            "verificacion": deck.get("verificacion"),
            "cifras_clave": deck.get("cifras_clave") or {},
            "pruebas": state.get("prueba_skill"),
            "solicitada_en": state.get("solicitada_en"),
            "vence_en": state.get("vence_en"),
            "decisiones": list(DECISIONES_SKILL[:3]),
            "requiere_rol": ROL_APROBADOR,
        }
        respuesta = interrupt(payload)

        if not isinstance(respuesta, dict):
            return {"error": error("E-AUT-002", "respuesta sin formato válido", "interrupt_skill")}
        decision = respuesta.get("decision")
        if decision is None and isinstance(respuesta.get("aprobado"), bool):
            decision = "aprobar" if respuesta["aprobado"] else "rechazar"
        if decision not in DECISIONES_SKILL:
            return {"error": error("E-AUT-002", "decisión desconocida", "interrupt_skill")}
        try:
            contexto = obtener_run_contexto(config)
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "interrupt_skill")}
        rol = ROL_SISTEMA if decision == "vencida" else ROL_APROBADOR
        if rol not in contexto["roles"]:
            return {
                "error": error(
                    "E-AUT-001", f"esta decisión requiere el rol {rol}", "interrupt_skill"
                )
            }
        actor = respuesta.get("aprobador_id") or respuesta.get("analista_id")
        if actor != contexto["user_id"]:
            return {
                "error": error(
                    "E-AUT-003",
                    "aprobador_id no coincide con la identidad de quien decide",
                    "interrupt_skill",
                )
            }
        autor = borrador.get("autor") or propietario(config)
        if decision == "aprobar" and actor == autor:
            return {
                "error": error(
                    "E-AUT-004",
                    "quien propone la skill no puede aprobarla (S-09)",
                    "interrupt_skill",
                )
            }
        registro = {
            "decision": decision,
            "aprobador_id": actor,
            "comentarios": respuesta.get("comentarios"),
            "timestamp": respuesta.get("timestamp"),
            "aprobado": decision == "aprobar",
        }
        return {
            "decision_skill": registro,
            "aprobacion_skill": decision == "aprobar",
            "auditoria_skill": {**registro, "analista_id": actor},
            "error": None,
        }

    def registrar_decision_skill(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        decision = state.get("decision_skill") or {}
        skill = state.get("skill") if isinstance(state.get("skill"), dict) else {}
        try:
            if dependencias.registrar_decision is not None:
                deck = state.get("deck_ejemplo") or {}
                dependencias.registrar_decision(
                    {
                        "id": f"{_thread_id(config)}:skill:{_nombre(state['skill'])}"
                        f"@{skill.get('version')}",
                        "run_id": _thread_id(config),
                        "tipo": "aprobacion_skill",
                        "decision": decision.get("decision"),
                        "actor": decision.get("aprobador_id"),
                        "agente": AGENTE,
                        "actuando_por": CUENTA_AGENTE,
                        "propietario": propietario(config),
                        "skill": _nombre(state["skill"]),
                        "version": skill.get("version"),
                        "comentarios": decision.get("comentarios"),
                        "timestamp": decision.get("timestamp"),
                        "discrepancias_deck": (deck.get("verificacion") or {}).get("discrepancias"),
                    }
                )
            descartar = decision.get("decision") in {"rechazar", "vencida"}
            if descartar and skill.get("origen") == "borradores" and dependencias.skill_descartar:
                dependencias.skill_descartar(_ruta(skill))
            return {"error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "registrar_decision_skill")}

    def ruta_despues_decision(state: dict[str, Any]) -> str:
        if state.get("error"):
            return "error"
        return "promover_skill" if state.get("aprobacion_skill") else "fin"

    def promover_skill(state: dict[str, Any]) -> dict[str, Any]:
        if dependencias.skill_promover is None:
            return {"error": None}
        try:
            decision = state.get("decision_skill") or {}
            promocion = _como_dict(
                dependencias.skill_promover(_ruta(state["skill"]), decision.get("aprobador_id"))
            )
            skill = {
                "ruta": promocion["ruta"],
                "nombre": promocion.get("nombre") or _nombre(state["skill"]),
                "origen": "aprobadas",
                "version": promocion.get("version"),
            }
            return {"skill": skill, "promocion_skill": promocion, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": capturar_error(exc, "promover_skill")}

    return {
        "validar_paquete": validar_paquete,
        "ruta_despues_paquete": ruta_despues_paquete,
        "proponer_skill": proponer_skill,
        "probar_skill": probar_skill,
        "preparar_aprobacion_skill": preparar_aprobacion_skill,
        "interrupt_skill": interrupt_skill,
        "registrar_decision_skill": registrar_decision_skill,
        "ruta_despues_decision": ruta_despues_decision,
        "promover_skill": promover_skill,
    }


__all__ = ["DECISIONES_SKILL", "crear_nodos_skill", "motivo_desde_novedades"]
