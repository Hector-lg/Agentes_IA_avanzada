"""Pruebas contra el cubo local (no versionado); se omiten si no existe."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from basecards.herramientas.metricas import metricas_calcular
from tests.integracion.flujo import APROBADAS, CASOS, RAIZ_REPO, generar_deck

CORTE = RAIZ_REPO / "data" / "cortes" / "202609"
CANDIDATOS = ("base_cards.parquet", "base_cards.csv", "base_cards_sintetica.csv")
FUENTE = next((CORTE / n for n in CANDIDATOS if (CORTE / n).is_file()), None)
SKILL = APROBADAS / "seguimiento-cosechas"

pytestmark = pytest.mark.skipif(FUENTE is None, reason="no hay cubo local del corte 202609")


def _consultar(sql: str) -> list[tuple]:
    lector = "read_parquet" if FUENTE.suffix == ".parquet" else "read_csv_auto"
    conexion = duckdb.connect()
    try:
        return conexion.execute(sql.format(fuente=f"{lector}(?)"), [str(FUENTE)]).fetchall()
    finally:
        conexion.close()


@pytest.mark.parametrize("columna, catalogo", [
    ("STRATEGY", "strategy"),
    ("PRODUCT", "product"),
    ("CHANNEL", "channel"),
    ("AGE_TAG", "age_tag"),
])
def test_catalogos_del_cubo_estan_en_el_schema(columna: str, catalogo: str) -> None:
    schema = json.loads((SKILL / "schema.json").read_text(encoding="utf-8"))
    valores = {fila[0] for fila in _consultar(f'SELECT DISTINCT "{columna}" FROM {{fuente}}')}
    assert valores <= set(schema["catalogos"][catalogo])


def test_margen_coincide_con_un_sql_de_control() -> None:
    metricas = metricas_calcular(SKILL, "202401", 0, 32, datos=FUENTE)
    control = _consultar(
        'SELECT SUM(CASE WHEN "MOB" = 12 THEN "REVENUE" - "NCLAMTS" ELSE 0 END) '
        '- SUM("EXPENSES_TOTAL") FROM {fuente} WHERE "VINTAGE" = 202401 AND "MOB" <= 12'
    )[0][0]
    assert metricas["{{m.margen.202401.MOB12|mxn_millones}}"] == pytest.approx(control)
    assert "{{m.margen.202401.MOB0|mxn_millones}}" in metricas
    assert "{{m.margen.202401.MOB32|mxn_millones}}" in metricas


@pytest.mark.parametrize("nombre", list(CASOS))
def test_deck_real_sin_discrepancias(
    nombre: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = RAIZ_REPO / "data" / "predicciones" / "mock" / "202609.parquet"
    if not mock.is_file():
        pytest.skip("falta el mock local de predicciones")
    monkeypatch.setenv("BASECARDS_PREDICCIONES", str(mock))
    resultado = generar_deck(nombre, FUENTE, tmp_path / f"{nombre}.pptx")
    assert resultado.ok, [str(d) for d in resultado.detalle]
