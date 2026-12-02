"""Pausa con interrupt(), cola y reanudación (RP-06, RNF-05).

El grafo mínimo usa MemorySaver. La integración con Postgres se salta si no
hay ``APP_DB_URL`` o si el volumen todavía no tiene la tabla.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from basecards.plataforma.aprobacion import (
    AprobacionNegada,
    encolar,
    esperar_aprobacion,
    listar,
    obtener,
    pausa_de,
    reanudar,
    ruta_si_aprueba,
    usar_postgres,
)
from basecards.plataforma.aprobacion import (
    reiniciar_aprobaciones as reiniciar_cola,
)
from basecards.plataforma.auditoria import filas
from basecards.plataforma.auditoria import reiniciar_auditoria as reiniciar_bitacora
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.herramientas import herramientas_de
from basecards.plataforma.policy import reiniciar_politica

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _cola_vacia():
    reiniciar_cola()
    reiniciar_bitacora()
    reiniciar_politica()
    yield
    reiniciar_cola()
    reiniciar_bitacora()
    reiniciar_politica()


def _contexto(**cambios: Any) -> RunContext:
    datos: dict[str, Any] = {
        "run_id": UUID("00000000-0000-0000-0000-000000000013"),
        "user_id": "analista-1",
        "roles": ["analista"],
        "area": "data-science-cards",
        "session_id": UUID("00000000-0000-0000-0000-000000000014"),
        "agente": "copiloto",
        "actuando_por": "svc-agente-copiloto",
    }
    datos.update(cambios)
    return RunContext(**datos)


def _grafo(
    saver: MemorySaver,
    publicados: list[str],
    *,
    rol: str = "analista",
    agente: str = "tarea",
):
    """``proponer → esperar_aprobacion → publicar``. Publicar es el efecto."""

    def proponer(_estado: dict[str, Any]) -> dict[str, Any]:
        return {"propuesto": True}

    def publicar(_estado: dict[str, Any]) -> dict[str, Any]:
        publicados.append("publicar")
        return {"publicado": True}

    grafo = StateGraph(dict)
    grafo.add_node("proponer", proponer)
    grafo.add_node("esperar_aprobacion", esperar_aprobacion(rol_requerido=rol, agente=agente))
    grafo.add_node("publicar", publicar)
    grafo.add_edge(START, "proponer")
    grafo.add_edge("proponer", "esperar_aprobacion")
    grafo.add_conditional_edges(
        "esperar_aprobacion",
        ruta_si_aprueba,
        {"aprobar": "publicar", "terminar": END},
    )
    grafo.add_edge("publicar", END)
    return grafo.compile(checkpointer=saver)


def _config(hilo: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": hilo}}


def test_la_pausa_no_ejecuta_la_accion_hasta_aprobar() -> None:
    publicados: list[str] = []
    saver = MemorySaver()
    grafo = _grafo(saver, publicados)
    pausa = grafo.invoke({}, _config("hilo-pausa"))

    assert pausa_de(pausa) is not None
    assert pausa_de(pausa)["rol_requerido"] == "analista"
    assert publicados == []

    fila = encolar(pausa_de(pausa) or {})
    final = reanudar(fila["id"], "aprobar", _contexto(), grafo=grafo)

    assert publicados == ["publicar"]
    assert final.get("publicado") is True
    assert obtener(fila["id"])["estado"] == "aprobada"


def test_rechazar_termina_sin_la_accion() -> None:
    publicados: list[str] = []
    grafo = _grafo(MemorySaver(), publicados)
    pausa = grafo.invoke({}, _config("hilo-rechazo"))
    fila = encolar(pausa_de(pausa) or {})

    final = reanudar(fila["id"], "rechazar", _contexto(), grafo=grafo)

    assert publicados == []
    assert final.get("publicado") is not True
    assert final.get("decision_aprobacion") == "rechazar"
    assert obtener(fila["id"])["estado"] == "rechazada"


def test_un_rol_sin_permiso_no_reanuda_y_queda_auditado() -> None:
    publicados: list[str] = []
    grafo = _grafo(MemorySaver(), publicados, rol="lider_riesgo")
    pausa = grafo.invoke({}, _config("hilo-rol"))
    fila = encolar(pausa_de(pausa) or {})

    with pytest.raises(AprobacionNegada) as exc:
        reanudar(fila["id"], "aprobar", _contexto(roles=["analista"]), grafo=grafo)

    assert exc.value.decision.codigo == "rol_insuficiente"
    assert publicados == []
    assert obtener(fila["id"])["estado"] == "pendiente"
    codigos = [evento["contenido"]["decision"]["codigo"] for evento in filas()]
    assert codigos == ["rol_insuficiente"]


def test_reanudar_tras_recompilar_el_grafo_usa_el_mismo_saver() -> None:
    publicados: list[str] = []
    saver = MemorySaver()
    primero = _grafo(saver, publicados)
    pausa = primero.invoke({}, _config("hilo-otro-proceso"))
    fila = encolar(pausa_de(pausa) or {})

    segundo = _grafo(saver, publicados)
    reanudar(fila["id"], "aprobar", _contexto(), grafo=segundo)

    assert publicados == ["publicar"]
    assert obtener(fila["id"])["resuelto_por"] == "analista-1"


def test_esperar_aprobacion_no_escribe_aunque_corra_dos_veces() -> None:
    publicados: list[str] = []
    grafo = _grafo(MemorySaver(), publicados)
    config = _config("hilo-puro")

    grafo.invoke({}, config)
    assert listar() == []
    assert filas() == []

    grafo.invoke(Command(resume={"decision": "aprobar"}), config)

    assert publicados == ["publicar"]
    assert listar() == []
    assert filas() == []


def test_encolar_dos_veces_el_mismo_hilo_devuelve_la_misma_fila() -> None:
    pausa = {
        "thread_id": "hilo-unica",
        "agente": "tarea",
        "rol_requerido": "analista",
        "borrador": {"memo": "borrador"},
        "evidencia": [],
    }
    primera = encolar(pausa)
    segunda = encolar(pausa)
    assert primera["id"] == segunda["id"]
    assert len(listar()) == 1


def test_resolver_aprobacion_no_entra_al_catalogo_del_modelo() -> None:
    assert "resolver_aprobacion" not in herramientas_de("copiloto")
    assert "resolver_aprobacion" not in herramientas_de("presentaciones")
    assert "resolver_aprobacion" not in herramientas_de("soporte")


def test_init_sql_de_la_cola_no_es_append_only() -> None:
    sql = (RAIZ / "infra" / "postgres" / "init.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS aprobaciones_pendientes" in sql
    assert "GRANT INSERT, SELECT, UPDATE ON TABLE aprobaciones_pendientes TO bc_app" in sql
    assert "GRANT SELECT ON TABLE aprobaciones_pendientes TO bc_auditor" in sql
    assert "GRANT DELETE ON TABLE aprobaciones_pendientes" not in sql
    assert "REVOKE ALL ON TABLE aprobaciones_pendientes FROM PUBLIC, bc_agente" in sql
    assert "creado_en timestamptz NOT NULL DEFAULT now()" in sql
    assert "ADD COLUMN IF NOT EXISTS creado_en" in sql
    assert "ADD COLUMN IF NOT EXISTS comentarios" in sql


@pytest.mark.integracion
def test_postgres_encola_y_resuelve() -> None:
    url = os.environ.get("APP_DB_URL", "").strip()
    if not url:
        pytest.skip("sin APP_DB_URL; integración de aprobaciones omitida")
    if not usar_postgres(url, reintentar=True):
        pytest.skip("Postgres no disponible o la tabla aprobaciones_pendientes no existe")

    publicados: list[str] = []
    hilo = f"hilo-pg-{uuid4().hex}"
    grafo = _grafo(MemorySaver(), publicados)
    pausa = grafo.invoke({}, _config(hilo))
    fila = encolar(pausa_de(pausa) or {})

    reanudar(fila["id"], "aprobar", _contexto(), grafo=grafo)

    guardada = obtener(fila["id"])
    assert guardada is not None
    assert guardada["estado"] == "aprobada"
    assert guardada["payload"]["thread_id"] == hilo
    assert publicados == ["publicar"]
