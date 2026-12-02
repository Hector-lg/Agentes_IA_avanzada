"""Reanudar una pausa del Copiloto con otro ``PostgresSaver``.

Simula reiniciar el proceso: se cierra la conexión, se abre otra y
``POST /aprobaciones/{id}`` sigue el hilo. Se omite si no hay Postgres.
"""

from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from langgraph.graph import END, START, StateGraph
from psycopg import sql

from basecards.plataforma.aprobacion import (
    encolar,
    esperar_aprobacion,
    pausa_de,
    registrar_grafo,
    reiniciar_aprobaciones,
    ruta_si_aprueba,
)
from basecards.plataforma.auditoria import reiniciar_auditoria
from basecards.plataforma.config import Settings
from basecards.plataforma.memoria import crear_checkpointer
from basecards.plataforma.policy import reiniciar_politica


def _cabecera(credencial: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credencial}"}


def _settings() -> Settings:
    url = os.environ.get("AGENT_DB_URL", "").strip()
    if not url:
        pytest.skip("sin AGENT_DB_URL; integración de reanudación omitida")
    settings = Settings(_env_file=None, perfil="S", agent_db_url=url)
    try:
        saver = crear_checkpointer(settings)
    except psycopg.OperationalError:
        pytest.skip("Postgres no disponible")
    saver.conn.close()
    return settings


def _grafo(saver: Any, publicados: list[str]) -> Any:
    def publicar(_estado: dict[str, Any]) -> dict[str, Any]:
        publicados.append("publicar")
        return {"publicado": True}

    grafo = StateGraph(dict)
    grafo.add_node("proponer", lambda _estado: {"propuesto": True})
    grafo.add_node(
        "esperar_aprobacion",
        esperar_aprobacion(rol_requerido="analista", agente="tarea"),
    )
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


def _borrar(conexion: Any, hilo: str) -> None:
    with conexion.cursor() as cur:
        for tabla in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE thread_id = %s").format(sql.Identifier(tabla)),
                (hilo,),
            )


@pytest.mark.integracion
def test_post_reanuda_con_otro_checkpointer(fabrica, firmar) -> None:
    settings = _settings()
    reiniciar_aprobaciones()
    reiniciar_auditoria()
    reiniciar_politica()
    hilo = f"hilo-reanuda-{uuid4().hex}"
    config = {"configurable": {"thread_id": hilo}}
    publicados: list[str] = []

    saver = crear_checkpointer(settings)
    try:
        pausa = pausa_de(_grafo(saver, publicados).invoke({}, config)) or {}
    finally:
        saver.conn.close()

    saver2 = crear_checkpointer(settings)
    try:
        grafo = _grafo(saver2, publicados)
        registrar_grafo("tarea", grafo)
        fila = encolar(pausa)
        with fabrica() as cliente:
            respuesta = cliente.post(
                f"/aprobaciones/{fila['id']}",
                json={"decision": "aprobar"},
                headers=_cabecera(firmar()),
            )
        assert respuesta.status_code == 200
        assert respuesta.json()["estado"] == "aprobada"
        assert publicados == ["publicar"]
    finally:
        _borrar(saver2.conn, hilo)
        saver2.conn.close()
        reiniciar_aprobaciones()
