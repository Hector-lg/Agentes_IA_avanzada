from __future__ import annotations

from pathlib import Path

import pytest

from basecards.soporte.predicciones import (
    cargar_predicciones,
    leer_predicciones_parquet,
    validar_esquema_predicciones,
)
from basecards.soporte.predicciones.esquema import COLUMNAS_REQUERIDAS
from basecards.soporte.predicciones.real import ruta_parquet
from basecards.soporte.reglas.k_reglas import evaluar_k01

FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "predicciones_real_shaped.parquet"
)
REAL = Path("data/predicciones/202609/predicciones.parquet")


def test_fixture_real_shaped_cumple_contrato():
    df = leer_predicciones_parquet(ruta=FIXTURE)
    assert set(COLUMNAS_REQUERIDAS).issubset(df.columns)
    assert df["fuera_de_intervalo"].any()
    assert (df["enraccts"] >= 200).any()


def test_cargar_predicciones_parquet_via_ruta():
    df = cargar_predicciones(202609, fuente="parquet", ruta=FIXTURE)
    validar_esquema_predicciones(df)
    assert len(df) >= 1


def test_k01_con_fixture_real_shaped():
    pred = cargar_predicciones(202609, fuente="parquet", ruta=FIXTURE)
    hallazgos = evaluar_k01(pred)
    assert hallazgos
    assert all(h.regla_id == "K-01" for h in hallazgos)
    assert any(h.severidad in {"media", "alta", "critica"} for h in hallazgos)


def test_parquet_falta_artefacto_error_explicito(tmp_path: Path):
    fantasma = tmp_path / "no_existe.parquet"
    with pytest.raises(FileNotFoundError, match="No hay predicciones parquet"):
        leer_predicciones_parquet(ruta=fantasma)


def test_parquet_columnas_invalidas_error_explicito(tmp_path: Path):
    import pandas as pd

    malo = tmp_path / "malo.parquet"
    pd.DataFrame({"VINTAGE": [202401], "MOB": [1]}).to_parquet(malo, index=False)
    with pytest.raises(ValueError, match="faltan columnas"):
        leer_predicciones_parquet(ruta=malo)


def test_ruta_parquet_contractual():
    assert ruta_parquet(202609).as_posix().endswith(
        "data/predicciones/202609/predicciones.parquet"
    )


@pytest.mark.skipif(not REAL.exists(), reason="artefacto MPDC local no presente")
def test_artefacto_real_202609_opcional():
    df = cargar_predicciones(202609, fuente="parquet")
    assert len(df) > 1000
    hallazgos = evaluar_k01(df)
    assert len(hallazgos) >= 1
