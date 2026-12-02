"""Pruebas de ``graficas_generar`` y del contrato de ``charts.yaml``."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from basecards.herramientas.graficas import GraficaError, graficas_generar
from basecards.herramientas.metricas import metricas_calcular

RAIZ_REPO = Path(__file__).resolve().parents[2]
SKILL = RAIZ_REPO / "skills" / "aprobadas" / "seguimiento-cosechas"


@pytest.fixture
def cubo(tmp_path: Path) -> Path:
    """Dos cosechas, MOB 0-6, con exposición suficiente en cada cohorte × MOB."""
    filas = ["VINTAGE,MOB,ACCOUNTS,ENRACCTS,ENRAMTS,OVER30ACCTS,NCLAMTS,REVENUE,EXPENSES_TOTAL"]
    for vintage, cuentas in ((202401, 900), (202402, 700)):
        filas += [
            f"{vintage},{mob},{cuentas},500,10000,{mob * 5},{mob * 20},{mob * 50},10"
            for mob in range(7)
        ]
    archivo = tmp_path / "cubo.csv"
    archivo.write_text("\n".join(filas) + "\n", encoding="utf-8")
    return archivo


@pytest.fixture
def predicciones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ruta = tmp_path / "predicciones.parquet"
    conexion = duckdb.connect()
    conexion.execute(
        """
        CREATE TABLE p AS SELECT * FROM (VALUES
            (202401, 'S1', 0, 'tasa_over30', 0.01, 0.02, 0.03, 0.02, 0.0, false, 1000),
            (202401, 'S1', 1, 'tasa_over30', 0.01, 0.02, 0.03, 0.02, 0.0, false, 1000),
            (202401, 'S1', 0, 'tasa_ncl', 0.01, 0.02, 0.03, 0.02, 0.0, false, 1000),
            (202401, 'S1', 1, 'tasa_ncl', 0.01, 0.02, 0.03, 0.02, 0.0, false, 1000),
            (202401, 'S2', 0, 'tasa_ncl', 0.01, 0.02, 0.03, 0.05, 3.5, true, 500)
        ) AS t(
            VINTAGE, STRATEGY, MOB, indicador, q05, q50, q95,
            observado, desviacion, fuera_de_intervalo, enraccts
        )
        """
    )
    conexion.execute(f"COPY p TO '{ruta.as_posix()}' (FORMAT PARQUET)")
    conexion.close()
    monkeypatch.setenv("BASECARDS_PREDICCIONES", str(ruta))
    return ruta


@pytest.fixture
def metricas(cubo: Path) -> dict[str, float | int]:
    return metricas_calcular(SKILL, "202401", 0, 6, datos=cubo)


def test_volumen_por_cosecha_es_nativa(metricas: dict[str, float | int], cubo: Path) -> None:
    resultado = graficas_generar(SKILL, "volumen_cosecha", "202401", metricas, datos=cubo)
    assert isinstance(resultado, dict)
    assert resultado["categorias"] == ["202401", "202402"]
    assert resultado["series"]["Cuentas"][0] == 900


def test_curvas_over30_generan_imagen(
    predicciones: Path, metricas: dict[str, float | int], cubo: Path, tmp_path: Path
) -> None:
    resultado = graficas_generar(
        SKILL,
        "curvas_over30",
        "202401",
        metricas,
        datos=cubo,
        salida_dir=tmp_path,
    )
    assert isinstance(resultado, str)
    assert Path(resultado).is_file()
    assert Path(resultado).stat().st_size > 0


def test_curvas_ncl_generan_imagen(
    predicciones: Path, metricas: dict[str, float | int], cubo: Path, tmp_path: Path
) -> None:
    resultado = graficas_generar(
        SKILL,
        "curvas_ncl",
        "202401",
        metricas,
        datos=cubo,
        salida_dir=tmp_path,
    )
    assert isinstance(resultado, str)
    assert Path(resultado).is_file()


def test_tabla_fuera_de_intervalo(predicciones: Path) -> None:
    resultado = graficas_generar(SKILL, "fuera_intervalo", "202401")
    assert isinstance(resultado, dict)
    tabla = resultado["tabla"]
    assert tabla["columnas"] == [
        "VINTAGE", "STRATEGY", "MOB", "observado", "q05", "q50", "q95", "desviacion",
    ]
    assert tabla["filas"] == [["202401", "S2", 0, 0.05, 0.01, 0.02, 0.03, 3.5]]
    assert tabla["formatos"]["observado"] == "pct2"


def test_grafica_inexistente() -> None:
    with pytest.raises(GraficaError) as exc:
        graficas_generar(SKILL, "no_existe", "202401")
    assert exc.value.codigo == "E-GRF-002"
