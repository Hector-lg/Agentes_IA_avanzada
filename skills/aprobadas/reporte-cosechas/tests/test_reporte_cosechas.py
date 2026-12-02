r"""Pruebas ejecutables del paquete ``reporte-cosechas``.

Se corren desde la raíz del repositorio:

    .\.venv\Scripts\python.exe -m pytest skills/aprobadas/reporte-cosechas/tests -q
"""

from __future__ import annotations

from pathlib import Path

import pytest

from basecards.herramientas.metricas import metricas_calcular
from basecards.herramientas.skills import skill_validar

SKILL = Path(__file__).resolve().parents[1]


@pytest.fixture
def cubo(tmp_path: Path) -> Path:
    """Dos filas por MOB; la exposición agregada (300) supera el umbral."""
    filas = ["VINTAGE,MOB,ACCOUNTS,ENRACCTS,ENRAMTS,OVER30ACCTS,NCLAMTS,REVENUE,EXPENSES_TOTAL"]
    for mob, over30, ncl, ingreso, gasto in ((0, 0, 0, 0, 100), (1, 15, 20, 50, 10)):
        filas += [f"202401,{mob},200,150,1000,{over30},{ncl},{ingreso},{gasto}"] * 2
    archivo = tmp_path / "cubo.csv"
    archivo.write_text("\n".join(filas) + "\n", encoding="utf-8")
    return archivo


def test_el_paquete_valida_sin_errores() -> None:
    resultado = skill_validar(SKILL)
    assert resultado.valido, resultado.resumen()
    assert resultado.errores == []


def test_margen_acumula_los_gastos(cubo: Path) -> None:
    m = metricas_calcular(SKILL, "202401", 0, 1, datos=cubo)
    assert m["{{m.margen.202401.MOB0|mxn_millones}}"] == pytest.approx(-200)
    # 100 de ingreso - 40 de NCL - (200 + 20) de gastos acumulados.
    assert m["{{m.margen.202401.MOB1|mxn_millones}}"] == pytest.approx(-160)


def test_tasas_como_razon_de_sumas(cubo: Path) -> None:
    m = metricas_calcular(SKILL, "202401", 0, 1, datos=cubo)
    assert m["{{m.volumen.202401.MOB0|int}}"] == 400
    assert m["{{m.tasa_over30.202401.MOB1|pct2}}"] == pytest.approx(0.1)


def test_formato_declarado_coincide_con_metadata() -> None:
    import json

    from basecards.herramientas.skills import skill_formato_principal

    metadata = json.loads((SKILL / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["salidas"][0] == skill_formato_principal(SKILL)