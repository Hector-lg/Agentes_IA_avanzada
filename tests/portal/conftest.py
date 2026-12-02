"""Salidas publicadas de E1 y E2 en un directorio temporal, como las deja el flujo del corte."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from basecards.soporte.predicciones.mock import generar_predicciones_mock

CORTE = 202609


def escribir(ruta: Path, datos: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos), encoding="utf-8")


def publicar_e1(dirs: dict, *, dictamen: str | None = "apto", corte: int = CORTE) -> None:
    """Manifiesto de la ingesta y, si hay dictamen, el reporte de la validación E1."""
    carpeta = dirs["dir_cortes"] / str(corte)
    escribir(
        carpeta / "manifest.json",
        {
            "corte": corte,
            "creado": "2026-11-26T23:37:41+00:00",
            "fuente": {"archivo": "base_cards.csv"},
            "filas": 1234,
        },
    )
    if dictamen is not None:
        hallazgos = [
            {"regla_id": "N-01", "severidad": "info", "descripcion": "Espacios recortados"},
            {
                "regla_id": "R-10",
                "severidad": "alta",
                "descripcion": "STRATEGY_SEGMENT fuera del catálogo de su familia",
                "filas_afectadas": 600,
                "pct_filas": 48.62,
                "monto_involucrado": 2.5e6,
            },
            {"regla_id": "P-03", "severidad": "media", "descripcion": "OVER30AMTS ≤ ENRAMTS"},
            {"regla_id": "C-02", "severidad": "media", "descripcion": "Totales fuera de MAD"},
        ]
        escribir(carpeta / "hallazgos_e1.json", {"dictamen": dictamen, "hallazgos": hallazgos})


def publicar_e2(dirs: dict, *, version: int = 1, champion: int = 1, corte: int = CORTE) -> None:
    """Evento `predicciones_listas`, el champion y predicciones con desviaciones para K-01."""
    salida = dirs["dir_predicciones"] / str(corte)
    pred = generar_predicciones_mock(fecha_corte=corte)
    salida.mkdir(parents=True, exist_ok=True)
    pred.to_parquet(salida / "predicciones.parquet", index=False)
    por_indicador = {
        "tasa_ncl": {"pct_fuera_de_intervalo_filas_nuevas": 5.44},
        "tasa_over30": {"pct_fuera_de_intervalo_filas_nuevas": 7.0},
    }
    escribir(
        salida / "evento_predicciones_listas.json",
        {
            "evento": "predicciones_listas",
            "corte_id": corte,
            "version_modelo": version,
            "creado": "2026-11-30T05:30:43+00:00",
            "resumen": {"filas_predicciones": len(pred), "por_indicador": por_indicador},
        },
    )
    escribir(dirs["dir_modelos"] / "champion.json", {"version": champion})


@pytest.fixture
def dirs(tmp_path) -> dict[str, Path]:
    return {
        "dir_cortes": tmp_path / "cortes",
        "dir_predicciones": tmp_path / "predicciones",
        "dir_modelos": tmp_path / "modelos",
    }


@pytest.fixture
def entorno(dirs, monkeypatch) -> dict[str, Path]:
    """Variables con que el portal encuentra las salidas del directorio temporal."""
    monkeypatch.setenv("FECHA_CORTE", str(CORTE))
    monkeypatch.setenv("DIR_CORTES", str(dirs["dir_cortes"]))
    monkeypatch.setenv("DIR_PREDICCIONES", str(dirs["dir_predicciones"]))
    monkeypatch.setenv("MPDC_DIR_MODELOS", str(dirs["dir_modelos"]))
    return dirs


@pytest.fixture(autouse=True)
def bandeja_aislada(tmp_path, monkeypatch):
    """Cada prueba con su bandeja de E4, no la de `data/tickets` del repo (que el portal lee)."""
    monkeypatch.setenv("BANDEJA_TICKETS", str(tmp_path / "bandeja.sqlite3"))
