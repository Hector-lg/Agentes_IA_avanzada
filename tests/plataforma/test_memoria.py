"""Checkpointer, store de usuario y retención (Manual §4.5).

Lo que no necesita Postgres corre siempre. Lo marcado con ``integracion``
se salta si no hay ``AGENT_DB_URL`` o si la base no acepta la conexión.
La URL no se escribe aquí: sale del entorno y no se imprime si falla.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, TypedDict
from uuid import uuid4

import psycopg
import pytest
from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command, interrupt
from psycopg import sql

from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import thread_id
from basecards.plataforma.memoria import (
    archivar_checkpoints,
    crear_checkpointer,
    crear_store,
    hilo_vencido,
    namespace_preferencias,
    olvidar_preferencias,
    url_libpq,
)

RAIZ = Path(__file__).resolve().parents[2]


class _Estado(TypedDict, total=False):
    mensajes: Annotated[list, add_messages]
    paso: int


class _Pausa(TypedDict, total=False):
    listo: bool


def test_url_libpq_quita_el_dialecto_sin_agregar_credenciales() -> None:
    cruda = Settings(_env_file=None, perfil="S").agent_db_url
    usuario = cruda.split("//", 1)[1].split("@", 1)[0]
    assert ":" not in usuario
    assert url_libpq(cruda) == "postgresql://" + cruda.split("://", 1)[1]


def test_esquema_agente_sin_create_en_public() -> None:
    script = (RAIZ / "infra" / "postgres" / "init.sql").read_text(encoding="utf-8")
    assert "CREATE SCHEMA IF NOT EXISTS agente AUTHORIZATION bc_agente" in script
    assert "GRANT CREATE ON SCHEMA public TO bc_agente" not in script


def test_olvidar_preferencias_no_toca_al_otro_usuario() -> None:
    store = InMemoryStore()
    mia = namespace_preferencias("ana")
    ajena = namespace_preferencias("beto")
    for indice in range(101):
        store.put(mia, f"k{indice}", {"n": indice})
    store.put(ajena, "formato", {"cifras": "miles"})

    assert olvidar_preferencias("ana", store) == 101
    assert store.search(mia, limit=10) == []
    assert store.get(ajena, "formato") is not None
    assert store.get(ajena, "formato").value["cifras"] == "miles"


def test_user_id_vacio_o_con_punto_no_es_namespace() -> None:
    with pytest.raises(ValueError):
        namespace_preferencias("")
    with pytest.raises(ValueError):
        namespace_preferencias("ana.lopez")


def test_hilo_a_los_30_dias_se_archiva_y_a_los_29_no() -> None:
    ahora = datetime(2026, 11, 29, tzinfo=UTC)
    assert hilo_vencido(ahora - timedelta(days=29), ahora) is False
    assert hilo_vencido(ahora - timedelta(days=30), ahora) is True
    assert hilo_vencido(ahora - timedelta(days=31), ahora) is True


def _settings_agente() -> Settings:
    url = os.environ.get("AGENT_DB_URL", "").strip()
    if not url:
        pytest.skip("sin AGENT_DB_URL; integración de Postgres omitida")
    return Settings(_env_file=None, perfil="S", agent_db_url=url)


@pytest.fixture
def settings_agente() -> Settings:
    settings = _settings_agente()
    try:
        saver = crear_checkpointer(settings)
    except psycopg.OperationalError:
        pytest.skip("Postgres no disponible")
    saver.conn.close()
    return settings


def _grafo(saver: Any):
    def nodo(estado: _Estado) -> dict[str, Any]:
        return {
            "mensajes": [HumanMessage(content="eco")],
            "paso": int(estado.get("paso") or 0) + 1,
        }

    grafo = StateGraph(_Estado)
    grafo.add_node("eco", nodo)
    grafo.add_edge(START, "eco")
    grafo.add_edge("eco", END)
    return grafo.compile(checkpointer=saver)


def _grafo_pausa(saver: Any):
    def nodo(_estado: _Pausa) -> dict[str, bool]:
        interrupt("revision")
        return {"listo": True}

    grafo = StateGraph(_Pausa)
    grafo.add_node("pausa", nodo)
    grafo.add_edge(START, "pausa")
    grafo.add_edge("pausa", END)
    return grafo.compile(checkpointer=saver)


def _config(hilo: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": hilo}}


def _restaurar_hilos(conexion: Any, hilos: set[str]) -> None:
    """Devuelve a las tablas vivas hilos que el reloj de la prueba también venció."""
    if not hilos:
        return
    pares = (
        ("checkpoints_archivo", "checkpoints"),
        ("checkpoint_blobs_archivo", "checkpoint_blobs"),
        ("checkpoint_writes_archivo", "checkpoint_writes"),
    )
    lista = list(hilos)
    with conexion.cursor() as cur:
        for origen, destino in pares:
            cur.execute("SELECT to_regclass(%s) AS nombre", (origen,))
            fila = cur.fetchone()
            if not fila or not fila["nombre"]:
                continue
            cur.execute(
                sql.SQL(
                    "INSERT INTO {} SELECT * FROM {} "
                    "WHERE thread_id = ANY(%s) ON CONFLICT DO NOTHING"
                ).format(sql.Identifier(destino), sql.Identifier(origen)),
                (lista,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE thread_id = ANY(%s)").format(sql.Identifier(origen)),
                (lista,),
            )


def _borrar_hilo(conexion: Any, hilo: str) -> None:
    tablas = (
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoints_archivo",
        "checkpoint_blobs_archivo",
        "checkpoint_writes_archivo",
    )
    with conexion.cursor() as cur:
        for tabla in tablas:
            cur.execute("SELECT to_regclass(%s) AS nombre", (tabla,))
            fila = cur.fetchone()
            if not fila or not fila["nombre"]:
                continue
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE thread_id = %s").format(sql.Identifier(tabla)),
                (hilo,),
            )


@pytest.mark.integracion
def test_el_grafo_reanuda_tras_cerrar_la_conexion(settings_agente: Settings) -> None:
    usuario = uuid4().hex
    ajeno = uuid4().hex
    hilo = thread_id(usuario, "sesion-07", "copiloto")
    hilo_ajeno = thread_id(ajeno, "sesion-07", "copiloto")
    config = _config(hilo)

    saver = crear_checkpointer(settings_agente)
    try:
        saver.setup()
        app = _grafo(saver)
        app.invoke({"mensajes": [], "paso": 0}, config)
        assert app.get_state(config).values["paso"] == 1
    finally:
        saver.conn.close()

    saver2 = crear_checkpointer(settings_agente)
    try:
        app2 = _grafo(saver2)
        assert app2.get_state(config).values["paso"] == 1
        app2.invoke({"mensajes": [HumanMessage(content="sigue")]}, config)
        assert app2.get_state(config).values["paso"] == 2
        assert not app2.get_state(_config(hilo_ajeno)).values
    finally:
        _borrar_hilo(saver2.conn, hilo)
        saver2.conn.close()


@pytest.mark.integracion
def test_interrupt_se_reanuda_en_otra_conexion(settings_agente: Settings) -> None:
    hilo = thread_id(uuid4().hex, "sesion-pausa", "copiloto")
    config = _config(hilo)
    saver = crear_checkpointer(settings_agente)
    try:
        app = _grafo_pausa(saver)
        app.invoke({"listo": False}, config)
        assert app.get_state(config).next == ("pausa",)
    finally:
        saver.conn.close()

    saver2 = crear_checkpointer(settings_agente)
    try:
        app2 = _grafo_pausa(saver2)
        app2.invoke(Command(resume=True), config)
        assert app2.get_state(config).values["listo"] is True
        assert app2.get_state(config).next == ()
    finally:
        _borrar_hilo(saver2.conn, hilo)
        saver2.conn.close()


@pytest.mark.integracion
def test_olvidar_en_postgres_borra_solo_ese_namespace(settings_agente: Settings) -> None:
    ana = uuid4().hex
    beto = uuid4().hex
    store = crear_store(settings_agente)
    try:
        store.setup()
        store.put(namespace_preferencias(ana), "detalle", {"nivel": "alto"})
        store.put(namespace_preferencias(beto), "detalle", {"nivel": "bajo"})
        assert olvidar_preferencias(ana, store) == 1
        assert store.get(namespace_preferencias(ana), "detalle") is None
        item = store.get(namespace_preferencias(beto), "detalle")
        assert item is not None
        assert item.value["nivel"] == "bajo"
    finally:
        olvidar_preferencias(beto, store)
        store.conn.close()


@pytest.mark.integracion
def test_archiva_el_hilo_cuando_el_reloj_avanza_31_dias(settings_agente: Settings) -> None:
    usuario = uuid4().hex
    hilo = thread_id(usuario, "sesion-archivo", "copiloto")
    config = _config(hilo)
    ajenos: set[str] = set()
    saver = crear_checkpointer(settings_agente)
    try:
        app = _grafo(saver)
        app.invoke({"mensajes": [], "paso": 0}, config)
        assert app.get_state(config).values["paso"] == 1
        with saver.conn.cursor() as cur:
            cur.execute("SELECT DISTINCT thread_id FROM checkpoints")
            ajenos = {fila["thread_id"] for fila in cur.fetchall()} - {hilo}
        movidos = archivar_checkpoints(
            saver.conn,
            ahora=datetime.now(UTC) + timedelta(days=31),
        )
        assert movidos >= 1
        assert not app.get_state(config).values
        with saver.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) AS n FROM checkpoints WHERE thread_id = %s",
                (hilo,),
            )
            assert cur.fetchone()["n"] == 0
            cur.execute(
                "SELECT count(*) AS n FROM checkpoints_archivo WHERE thread_id = %s",
                (hilo,),
            )
            assert cur.fetchone()["n"] >= 1
    finally:
        _restaurar_hilos(saver.conn, ajenos)
        _borrar_hilo(saver.conn, hilo)
        saver.conn.close()
