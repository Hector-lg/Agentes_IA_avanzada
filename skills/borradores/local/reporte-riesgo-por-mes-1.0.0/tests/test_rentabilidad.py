r"""Pruebas ejecutables del paquete ``rentabilidad``.

    .\.venv\Scripts\python.exe -m pytest skills/aprobadas/rentabilidad/tests -q
"""

from __future__ import annotations

from pathlib import Path

import pytest

from basecards.herramientas.graficas import graficas_generar
from basecards.herramientas.metricas import metricas_calcular
from basecards.herramientas.skills import skill_validar

SKILL = Path(__file__).resolve().parents[1]
COLUMNAS = (
    "VINTAGE,STRATEGY,STRATEGY_SEGMENT,MOB,ACCOUNTS,ENRACCTS,ENRAMTS,"
    "OVER30ACCTS,NCLAMTS,REVENUE,EXPENSES_TOTAL"
)


@pytest.fixture
def cubo(tmp_path: Path) -> Path:
    """Dos estrategias con MOB 0-12 y una cosecha joven que no debe contar."""
    filas = [COLUMNAS]
    for estrategia, ingreso in (("DARIA 2.0", 9000), ("r.Reca champ", 6000)):
        for mob in range(13):
            revenue = ingreso if mob == 12 else 0
            filas.append(f"202401,{estrategia},Base,{mob},300,300,1000,30,100,{revenue},100")
        filas.append(f"202608,{estrategia},Base,0,300,300,1000,0,0,0,999999")
    archivo = tmp_path / "cubo.csv"
    archivo.write_text("\n".join(filas) + "\n", encoding="utf-8")
    return archivo


def test_el_paquete_valida_sin_errores_ni_avisos() -> None:
    resultado = skill_validar(SKILL)
    assert resultado.valido, resultado.resumen()
    assert resultado.advertencias == []


def test_margen_por_cuenta_en_mob_12(cubo: Path) -> None:
    m = metricas_calcular(SKILL, "todas", 12, 12, datos=cubo)
    # (15000 de ingreso - 200 de NCL - 2600 de gastos) / 600 cuentas.
    assert m["{{m.margen_por_cuenta.todas.MOB12|mxn}}"] == pytest.approx(12200 / 600)


def test_la_tabla_ordena_de_mayor_a_menor_margen(cubo: Path) -> None:
    tabla = graficas_generar(SKILL, "riesgo_rentabilidad", "todas", datos=cubo)["tabla"]
    assert [fila[0] for fila in tabla["filas"]] == ["DARIA 2.0", "r.Reca champ"]
    # (9000 - 100 - 1300) / 300
    assert tabla["filas"][0][1] == pytest.approx(7600 / 300)
