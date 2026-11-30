"""Transporte de las salidas de E2 (issue #12): Postgres y el evento en Redis.

Lo que no necesita servicios corre siempre: la vista del ranking se ejecuta en DuckDB y Redis se
sustituye por un cliente falso. Lo marcado con `integracion` se salta si no hay `APP_DB_URL` o si
la base no acepta la conexión; escribe con una etiqueta de corte de prueba y la borra al final.
"""

from __future__ import annotations

import json
import os

import duckdb
import numpy as np
import pandas as pd
import psycopg
import pytest
import yaml

from basecards.modelo import persistencia
from basecards.modelo.config import LLAVE_FILA, ROOT
from basecards.modelo.demo import demo
from basecards.modelo.demo import main as main_demo
from basecards.modelo.puntuar import NOMBRE_EVENTO, puntuar
from basecards.modelo.puntuar import main as main_puntuar
from basecards.soporte.reglas.k_reglas import evaluar_k01

CORTE_PRUEBA = 190001  # etiqueta que nunca choca con un corte real


class RedisFalso:
    """Lo que usa `persistencia` de redis-py: xadd, xread y close."""

    def __init__(self) -> None:
        self.mensajes: list[tuple[str, str, dict]] = []

    def xadd(self, stream, campos, maxlen=None, approximate=True):
        id_ = f"{len(self.mensajes) + 1}-0"
        self.mensajes.append((stream, id_, dict(campos)))
        return id_

    def xread(self, streams, block=None):
        ((stream, desde),) = streams.items()
        nuevos = [(i, c) for s, i, c in self.mensajes if s == stream and i > desde]
        return [[stream, nuevos]] if nuevos else []

    def close(self) -> None:
        pass


@pytest.fixture(scope="module")
def salidas(modelo_entrenado, tmp_path_factory):
    _, dir_modelos, dir_cortes = modelo_entrenado
    base = tmp_path_factory.mktemp("predicciones")
    evento = puntuar(202609, dir_cortes=dir_cortes, dir_modelos=dir_modelos, dir_salida=base)
    return base / "202609", evento


def test_ddl_conserva_nombres_y_tipos():
    df = pd.DataFrame({"VINTAGE": [202401], "q50": [0.1], "fuera": [True], "STRATEGY": ["x"]})
    ddl = persistencia.ddl_tabla("predicciones_cohorte", df)
    assert ddl.startswith('CREATE TABLE IF NOT EXISTS "predicciones_cohorte" (corte INTEGER')
    for parte in (
        '"VINTAGE" BIGINT',
        '"q50" DOUBLE PRECISION',
        '"fuera" BOOLEAN',
        '"STRATEGY" TEXT',
    ):
        assert parte in ddl


def test_vista_ranking_es_el_ranking_del_scoring(salidas):
    """La vista de Postgres, ejecutada en DuckDB, da el ranking de ranking_estrategias.parquet."""
    salida, _ = salidas
    coh = pd.read_parquet(salida / "cohortes_horizonte.parquet")
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE cohortes_horizonte AS "
        "SELECT 202609 AS corte, * FROM coh UNION ALL SELECT 202610 AS corte, * FROM coh"
    )
    con.execute(persistencia.sql_vista_ranking(coh.columns))
    vista = con.execute(
        "SELECT * FROM ranking_estrategias WHERE corte = 202610 ORDER BY ranking"
    ).df()
    rk = pd.read_parquet(salida / "ranking_estrategias.parquet")
    assert list(vista["ranking"]) == list(rk["ranking"])  # se numera dentro de cada corte
    assert list(vista["STRATEGY_SEGMENT"]) == list(rk["STRATEGY_SEGMENT"])
    for c in ("margen_por_cuenta_q50", "tasa_ncl_q50", "cuentas", "cohortes_con_observado"):
        assert np.allclose(vista[c], rk[c]), c


def test_publicar_y_leer_eventos():
    falso = RedisFalso()
    evento = {"evento": "predicciones_listas", "corte_id": 202609, "version_modelo": 3}
    id_ = persistencia.publicar_evento("redis://falso", evento, cliente=falso)
    persistencia.publicar_evento("redis://falso", {**evento, "evento": "otro"}, cliente=falso)
    leidos = persistencia.leer_eventos("redis://falso", cliente=falso)
    assert [(e["id"], e["corte_id"], e["version_modelo"]) for e in leidos] == [(id_, 202609, 3)]
    assert falso.mensajes[0][0] == persistencia.STREAM
    assert persistencia.leer_eventos("redis://falso", desde=id_, cliente=falso) == []


def test_transporte_segun_entorno(tmp_path, monkeypatch):
    assert persistencia.persistir(tmp_path, 202609, entorno={}) is None
    assert persistencia.publicar({}, entorno={}) is None
    # Base configurada pero inalcanzable: el scoring sigue y el resultado no trae la URL
    monkeypatch.setattr(persistencia, "ESPERA_CONEXION_S", 1)
    caido = persistencia.persistir(
        tmp_path, 202609, entorno={"APP_DB_URL": "postgresql+psycopg://u@127.0.0.1:1/db"}
    )
    assert caido["ok"] is False and caido["error"] in {"OperationalError", "ConnectionTimeout"}
    assert set(caido) == {"ok", "error"}
    evento = {"evento": "predicciones_listas", "corte_id": 202609, "version_modelo": 1}
    ok = persistencia.publicar(evento, entorno={"REDIS_URL": "redis://x"}, cliente=RedisFalso())
    assert ok["ok"] and ok["stream"] == persistencia.STREAM


def test_cli_publica_el_evento_si_hay_redis(modelo_entrenado, tmp_path, monkeypatch, capsys):
    _, dir_modelos, dir_cortes = modelo_entrenado
    falso = RedisFalso()
    monkeypatch.setattr(persistencia.redis.Redis, "from_url", lambda *a, **k: falso)
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    monkeypatch.delenv("APP_DB_URL", raising=False)
    args = ["--corte", "202609", "--dir-cortes", str(dir_cortes), "--dir-modelos", str(dir_modelos)]
    args += ["--dir-salida", str(tmp_path)]
    assert main_puntuar(args) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["redis"]["ok"] and "postgres" not in salida
    (evento,) = persistencia.leer_eventos("redis://redis", cliente=falso)
    assert evento["corte_id"] == 202609 and "predicciones.parquet" in evento["archivos"]
    assert main_puntuar([*args, "--sin-transporte"]) == 0 and len(falso.mensajes) == 1


def test_demo_e1_e2_e3(modelo_entrenado, tmp_path, monkeypatch):
    """E2 publica el evento y E3 corre K-01 sobre las predicciones (Parquet: sin Postgres)."""
    _, dir_modelos, dir_cortes = modelo_entrenado
    falso = RedisFalso()
    monkeypatch.setattr(persistencia.redis.Redis, "from_url", lambda *a, **k: falso)
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    monkeypatch.delenv("APP_DB_URL", raising=False)
    dirs = {"dir_cortes": dir_cortes, "dir_modelos": dir_modelos, "dir_salida": tmp_path}
    res = demo(202609, **dirs)
    assert res["E2"]["redis"]["ok"] and res["E2"]["postgres"] is None
    assert res["E3"]["evento"] == "redis" and res["E3"]["corte_evento"] == 202609
    assert res["E3"]["fuente_predicciones"] == "parquet"
    pred = pd.read_parquet(tmp_path / "202609" / "predicciones.parquet")
    assert res["E3"]["hallazgos_k01"] == len(evaluar_k01(pred)) > 0
    assert sum(res["E3"]["por_severidad"].values()) == res["E3"]["hallazgos_k01"]
    monkeypatch.delenv("REDIS_URL")
    assert demo(202609, **dirs)["E3"]["evento"] == "json"


def test_demo_cli_desde_el_csv(corte_parquet, modelo_entrenado, tmp_path, monkeypatch, capsys):
    _, d = corte_parquet
    _, dir_modelos, _ = modelo_entrenado
    for var in ("APP_DB_URL", "REDIS_URL"):
        monkeypatch.delenv(var, raising=False)
    args = ["--corte", "202609", "--csv", str(d / "corte.csv"), "--dir-modelos", str(dir_modelos)]
    args += ["--dir-cortes", str(tmp_path / "cortes"), "--dir-salida", str(tmp_path / "pred")]
    assert main_demo(args) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["E1"]["dictamen"] == "apto" and res["E3"]["evento"] == "json"
    assert main_demo([*args[:2], "--dir-cortes", str(tmp_path / "no_existe")]) == 2


def test_compose_y_make_demo():
    """El servicio api monta lo que el MPDC lee y el job mpdc corre la demo en la red interna."""
    servicios = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    servicios = servicios["services"]
    montajes = {"./config:/app/config:ro", "./data:/app/data:ro", "./artefactos:/app/artefactos:ro"}
    assert montajes <= set(servicios["api"]["volumes"])
    mpdc = servicios["mpdc"]
    assert mpdc["profiles"] == ["e2"] and mpdc["networks"] == ["backend"]
    assert mpdc["image"] == servicios["api"]["image"] and mpdc["env_file"] == ".env"
    assert mpdc["command"] == ["python", "-m", "basecards.modelo.demo"]
    assert "./data:/app/data" in mpdc["volumes"]  # escribe data/predicciones
    for servicio in ("postgres", "redis"):
        assert mpdc["depends_on"][servicio]["condition"] == "service_healthy"
    make = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "\ndemo:" in make and "--profile e2 run --rm mpdc" in make
    # Sin el runtime de OpenMP, importar LightGBM falla y la API no arranca en la imagen
    assert "libgomp1" in (ROOT / "Dockerfile").read_text(encoding="utf-8")


# --------------------------------------------------------------------------------------------
# Integración con Postgres
# --------------------------------------------------------------------------------------------
@pytest.fixture
def dsn():
    url = os.environ.get("APP_DB_URL")
    if not url:
        pytest.skip("Sin APP_DB_URL")
    try:
        psycopg.connect(persistencia._libpq(url), connect_timeout=3).close()
    except psycopg.OperationalError:
        pytest.skip("Postgres no disponible")
    yield url
    with psycopg.connect(persistencia._libpq(url)) as con:
        for tabla in persistencia.TABLAS:
            con.execute(f'DELETE FROM "{tabla}" WHERE corte = %s', (CORTE_PRUEBA,))


@pytest.mark.integracion
def test_postgres_ida_y_vuelta(dsn, salidas, monkeypatch):
    from basecards.plataforma.config import obtener_settings
    from basecards.soporte.predicciones import cargar_predicciones

    salida, _ = salidas
    pred = pd.read_parquet(salida / "predicciones.parquet")
    for _ in range(2):  # reescribir el corte no duplica filas
        filas = persistencia.escribir_postgres(dsn, salida, CORTE_PRUEBA)
    assert filas["predicciones_cohorte"] == len(pred)

    leido = persistencia.leer_predicciones(dsn, CORTE_PRUEBA)
    orden = [*LLAVE_FILA, "indicador"]
    a = pred.sort_values(orden, ignore_index=True)
    b = leido.sort_values(orden, ignore_index=True)
    assert list(b.columns) == list(pred.columns) and len(b) == len(a)
    assert (
        np.allclose(a["q50"], b["q50"])
        and (a["fuera_de_intervalo"] == b["fuera_de_intervalo"]).all()
    )
    assert (
        b["fuera_de_intervalo"].dtype == bool
        and a["driver_1"].isna().sum() == b["driver_1"].isna().sum()
    )

    with psycopg.connect(persistencia._libpq(dsn)) as con:
        cur = con.execute(
            "SELECT * FROM ranking_estrategias WHERE corte = %s ORDER BY ranking", (CORTE_PRUEBA,)
        )
        vista = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    rk = pd.read_parquet(salida / "ranking_estrategias.parquet")
    assert list(vista["STRATEGY_SEGMENT"]) == list(rk["STRATEGY_SEGMENT"])
    assert np.allclose(vista["margen_por_cuenta_q50"], rk["margen_por_cuenta_q50"])

    # El Agente de Soporte lo lee con fuente="postgres"
    monkeypatch.setenv("APP_DB_URL", dsn)
    obtener_settings.cache_clear()
    try:
        assert len(cargar_predicciones(CORTE_PRUEBA, fuente="postgres")) == len(pred)
    finally:
        obtener_settings.cache_clear()
    assert (salida / NOMBRE_EVENTO).exists()
