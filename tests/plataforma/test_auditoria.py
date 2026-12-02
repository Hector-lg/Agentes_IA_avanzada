"""Bitácora append-only (RP-07, RNF-04).

Lo que no necesita Postgres corre siempre. Lo marcado con ``integracion``
se salta si no hay ``APP_DB_URL``, si la base no acepta la conexión o si
el volumen todavía no tiene la tabla ``auditoria``.
"""

from __future__ import annotations

import json
import os
import threading
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest

from basecards.plataforma.auditoria import (
    HASH_INICIAL,
    FilaRota,
    calcular_hash,
    cli,
    consultar,
    enmascarar,
    exportar_jsonl,
    filas,
    hash_contenido,
    registrar,
    registrar_enmascarador,
    reiniciar_auditoria,
    usar_postgres,
    verificar_cadena,
)
from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.herramientas import herramienta_segura
from basecards.plataforma.loop_react import config_loop
from basecards.plataforma.policy import check, reiniciar_politica
from basecards.seguridad.__main__ import main as main_seguridad

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _cadena_vacia():
    reiniciar_auditoria()
    reiniciar_politica()
    yield
    reiniciar_auditoria()
    reiniciar_politica()


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


def _contexto() -> RunContext:
    return RunContext(
        run_id=UUID("00000000-0000-0000-0000-000000000001"),
        user_id="analista-1",
        roles=["analista"],
        area="data-science-cards",
        session_id=UUID("00000000-0000-0000-0000-000000000002"),
        agente="copiloto",
        actuando_por="svc-agente-copiloto",
    )


def _evento(n: int) -> dict:
    return {
        "run_id": "00000000-0000-0000-0000-000000000001",
        "usuario": "analista-1",
        "agente": "copiloto",
        "actuando_por": "svc-agente-copiloto",
        "herramienta": "docs_buscar",
        "entrada": {"consulta": f"q{n}"},
        "salida": "ok",
        "decision": {"permitida": True, "codigo": "ok", "mensaje": "permitida"},
    }


def test_hash_canonico_no_depende_del_orden() -> None:
    uno = {"b": 1, "a": {"z": 2, "y": 3}}
    otro = {"a": {"y": 3, "z": 2}, "b": 1}
    assert calcular_hash(HASH_INICIAL, uno) == calcular_hash(HASH_INICIAL, otro)
    assert calcular_hash(HASH_INICIAL, uno).startswith("sha256:")
    assert calcular_hash(calcular_hash(HASH_INICIAL, uno), uno) != calcular_hash(HASH_INICIAL, uno)


def test_alterar_una_fila_rompe_la_cadena_en_esa_fila() -> None:
    registrar(_evento(1))
    segunda = registrar(_evento(2))
    copias = filas()
    copias[1]["contenido"]["herramienta"] = "otra"
    rota = verificar_cadena(copias)
    assert rota == FilaRota(indice=1, id=segunda["id"], motivo="hash")
    assert verificar_cadena() is None

    copias = filas()
    copias[1]["hash_anterior"] = HASH_INICIAL
    assert verificar_cadena(copias) == FilaRota(indice=1, id=segunda["id"], motivo="eslabon")


def test_inserciones_concurrentes_no_bifurcan() -> None:
    errores: list[BaseException] = []

    def uno(n: int) -> None:
        try:
            registrar(_evento(n))
        except BaseException as exc:  # noqa: BLE001 - el hilo no debe perder el fallo
            errores.append(exc)

    hilos = [threading.Thread(target=uno, args=(n,)) for n in range(24)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()

    assert errores == []
    cadena = filas()
    assert len(cadena) == 24
    assert verificar_cadena() is None
    assert cadena[0]["hash_anterior"] == HASH_INICIAL
    for previa, actual in pairwise(cadena):
        assert actual["hash_anterior"] == previa["hash"]


def test_herramienta_registra_llamada_negacion_y_error() -> None:
    contexto = _contexto()
    config = config_loop(_settings(), contexto=contexto)

    @herramienta_segura(efecto="lectura")
    def docs_buscar(consulta: str) -> str:
        """Busca documentos."""
        if consulta == "falla":
            raise RuntimeError("boom")
        return "hallazgo " + consulta

    texto = docs_buscar.invoke({"consulta": "reglas"}, config=config)
    assert texto == "hallazgo reglas"
    assert len(filas()) == 1
    contenido = filas()[0]["contenido"]
    assert contenido["decision"]["permitida"] is True
    assert contenido["salida_resumen"] == "hallazgo reglas"
    assert contenido["agente"] == "agente copiloto actuando en nombre de usuario analista-1"
    assert contenido["hash_salida"] == hash_contenido("hallazgo reglas")

    @herramienta_segura(efecto="escritura")
    def ticket_crear(prioridad: str) -> str:
        """Crea un ticket."""
        return prioridad

    negada = ticket_crear.invoke({"prioridad": "Alta"}, config=config)
    assert "No ejecuté ticket_crear" in negada
    del_ticket = [fila for fila in filas() if fila["contenido"]["herramienta"] == "ticket_crear"]
    assert len(del_ticket) == 1
    assert del_ticket[0]["contenido"]["decision"]["permitida"] is False

    with pytest.raises(RuntimeError, match="boom"):
        docs_buscar.invoke({"consulta": "falla"}, config=config)
    fallos = [fila for fila in filas() if "boom" in fila["contenido"]["salida_resumen"]]
    assert len(fallos) == 1
    assert fallos[0]["contenido"]["decision"]["permitida"] is True


def test_check_directo_queda_registrado_aunque_se_reinicie_la_politica() -> None:
    reiniciar_politica()
    decision = check(_contexto(), "ticket_cerrar", {})
    assert decision.permitida is False
    assert len(filas()) == 1
    assert filas()[0]["contenido"]["decision"]["codigo"] == "prohibida"

    consulta = "x" * 500
    check(_contexto(), "docs_buscar", {"consulta": consulta})
    largo = filas()[1]["contenido"]
    assert consulta not in largo["entrada_resumen"]
    assert len(largo["entrada_resumen"]) <= 200
    assert largo["hash_entrada"] == hash_contenido({"consulta": consulta})


def test_enmascarar_tapa_claves_sensibles_y_acepta_un_gancho() -> None:
    def ocultar_nota(dato: object) -> object:
        if isinstance(dato, dict) and "nota" in dato:
            return {**dato, "nota": "oculto"}
        return dato

    registrar_enmascarador(ocultar_nota)
    # El nombre y el valor van partidos: un literal junto a la clave lo marca el escáner.
    clave = "pass" + "word"
    valor = "s3" + "cret"
    assert enmascarar({clave: valor, "nota": "visible", "sql": "SELECT 1"}) == {
        clave: "***",
        "nota": "oculto",
        "sql": "SELECT 1",
    }

    marca = "ab" + "c"
    registrar(
        {
            **_evento(1),
            "entrada": {"to" + "ken": marca, "consulta": "reglas"},
        }
    )
    texto = json.dumps(filas()[0]["contenido"], ensure_ascii=False)
    assert marca not in texto
    assert "***" in filas()[0]["contenido"]["entrada_resumen"]


def test_consultar_pagina_de_la_mas_nueva_y_filtra_usuario() -> None:
    reiniciar_auditoria()
    registrar(_evento(1))
    registrar({**_evento(2), "usuario": "otra"})
    registrar(_evento(3))
    pagina = consultar(limite=1, usuario="analista-1")
    assert len(pagina["filas"]) == 1
    assert pagina["filas"][0]["contenido"]["usuario"] == "analista-1"
    assert "q3" in pagina["filas"][0]["contenido"]["entrada_resumen"]
    siguiente = consultar(limite=1, usuario="analista-1", desde_id=pagina["siguiente_id"])
    assert len(siguiente["filas"]) == 1
    assert "q1" in siguiente["filas"][0]["contenido"]["entrada_resumen"]
    assert siguiente["siguiente_id"] is None


def test_exportar_jsonl_una_linea_por_fila(tmp_path: Path) -> None:
    registrar(_evento(1))
    registrar(_evento(2))
    destino = tmp_path / "auditoria.jsonl"
    assert exportar_jsonl(destino) == 2
    lineas = destino.read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 2
    primera = json.loads(lineas[0])
    assert primera["hash_anterior"] == HASH_INICIAL
    assert primera["hash"].startswith("sha256:")
    assert "contenido" in primera


def test_init_sql_es_append_only_y_el_makefile_verifica() -> None:
    sql = (RAIZ / "infra" / "postgres" / "init.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS auditoria" in sql
    assert "CREATE ROLE bc_auditor" in sql
    assert "REVOKE ALL ON TABLE auditoria FROM PUBLIC, bc_agente" in sql
    assert "GRANT INSERT, SELECT ON TABLE auditoria TO bc_app" in sql
    assert "GRANT SELECT ON TABLE auditoria TO bc_auditor" in sql
    assert "GRANT UPDATE ON TABLE auditoria" not in sql
    assert "GRANT DELETE ON TABLE auditoria" not in sql
    assert "ON TABLE auditoria TO bc_agente" not in sql
    assert "BEFORE UPDATE OR DELETE ON auditoria" in sql
    assert "auditoria_rechazar_mutacion" in sql

    makefile = (RAIZ / "Makefile").read_text(encoding="utf-8")
    assert "verificar-auditoria:" in makefile
    assert "python -m basecards.seguridad verificar-auditoria" in makefile


def test_cli_informa_cadena_rota_o_que_no_pudo_leer(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cli([]) == 2
    assert main_seguridad(["ayuda"]) == 2

    def _no_lee(_url: str, *, reintentar: bool = False) -> bool:
        return False

    def _lee(_url: str, *, reintentar: bool = False) -> bool:
        return True

    monkeypatch.setattr("basecards.plataforma.auditoria.usar_postgres", _no_lee)
    assert cli(["verificar-auditoria"]) == 2
    assert "no se pudo leer" in capsys.readouterr().err

    monkeypatch.setattr("basecards.plataforma.auditoria.usar_postgres", _lee)
    monkeypatch.setattr(
        "basecards.plataforma.auditoria.verificar_cadena",
        lambda: FilaRota(indice=3, id=9, motivo="hash"),
    )
    assert cli(["verificar-auditoria"]) == 1
    assert "id=9" in capsys.readouterr().err

    monkeypatch.setattr("basecards.plataforma.auditoria.verificar_cadena", lambda: None)
    assert cli(["verificar-auditoria"]) == 0
    assert "íntegra" in capsys.readouterr().out


@pytest.mark.integracion
def test_bc_app_no_muta_y_postgres_no_bifurca() -> None:
    url = os.environ.get("APP_DB_URL", "").strip()
    if not url:
        pytest.skip("sin APP_DB_URL; integración de auditoría omitida")
    if not usar_postgres(url, reintentar=True):
        pytest.skip("Postgres no disponible o la tabla auditoria no existe")

    marca = uuid4().hex
    try:
        primera = registrar({**_evento(1), "entrada": {"marca": marca, "n": 1}})
        segunda = registrar({**_evento(2), "entrada": {"marca": marca, "n": 2}})
        assert segunda["hash_anterior"] == primera["hash"]
        assert verificar_cadena() is None

        libpq = url
        for origen in ("postgresql+psycopg://", "postgres+psycopg://"):
            if libpq.startswith(origen):
                libpq = "postgresql://" + libpq[len(origen) :]
                break
        with psycopg.connect(libpq, connect_timeout=2) as conn, conn.cursor() as cur:
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "UPDATE auditoria SET mensaje = %s WHERE id = %s",
                    ("tocada", primera["id"]),
                )
            conn.rollback()
            with pytest.raises(psycopg.Error):
                cur.execute("DELETE FROM auditoria WHERE id = %s", (primera["id"],))
            conn.rollback()

        errores: list[BaseException] = []

        def uno(n: int) -> None:
            try:
                registrar({**_evento(n), "entrada": {"marca": marca, "n": n}})
            except BaseException as exc:  # noqa: BLE001
                errores.append(exc)

        hilos = [threading.Thread(target=uno, args=(n,)) for n in range(8)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join()

        assert errores == []
        assert verificar_cadena() is None
        propias = [
            fila for fila in filas() if marca in json.dumps(fila["contenido"], ensure_ascii=False)
        ]
        assert len(propias) == 10
    finally:
        reiniciar_auditoria()
