"""Extremo a extremo de las dos skills con un cubo sintético diminuto."""

from __future__ import annotations

from pathlib import Path

import pytest
from pptx import Presentation

from basecards.herramientas.verificacion import documento_verificar_cifras
from tests.integracion.flujo import CASOS, RAIZ_REPO, generar_deck

SEGMENTOS = (("DARIA 2.0", "Base", 9000), ("r.Reca champ", "Base", 6000))


@pytest.fixture
def cubo(tmp_path: Path) -> Path:
    filas = [
        "VINTAGE,STRATEGY,STRATEGY_SEGMENT,MOB,ACCOUNTS,ENRACCTS,ENRAMTS,"
        + "OVER30ACCTS,NCLAMTS,REVENUE,EXPENSES_TOTAL"
    ]
    for estrategia, segmento, ingreso in SEGMENTOS:
        for mob in range(13):
            filas.append(
                f"202401,{estrategia},{segmento},{mob},300,300,100000,"
                f"{mob},{mob * 100},{mob * ingreso},1000"
            )
    archivo = tmp_path / "cubo.csv"
    archivo.write_text("\n".join(filas) + "\n", encoding="utf-8")
    return archivo


@pytest.fixture(autouse=True)
def predicciones_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    ruta = RAIZ_REPO / "data" / "predicciones" / "mock" / "202609.parquet"
    if not ruta.is_file():
        pytest.skip("falta el mock local de predicciones")
    monkeypatch.setenv("BASECARDS_PREDICCIONES", str(ruta))


@pytest.mark.parametrize("nombre", list(CASOS))
def test_deck_sin_discrepancias(nombre: str, cubo: Path, tmp_path: Path) -> None:
    salida = tmp_path / f"{nombre}.pptx"
    resultado = generar_deck(nombre, cubo, salida)
    assert resultado.ok, [str(d) for d in resultado.detalle]
    assert len(Presentation(str(salida)).slides) == (7 if nombre.startswith("seg") else 6)


def test_una_cifra_alterada_se_detecta(cubo: Path, tmp_path: Path) -> None:
    salida = tmp_path / "deck.pptx"
    generar_deck("rentabilidad", cubo, salida)
    resultado = documento_verificar_cifras(salida, {"otra": 123456.0})
    assert not resultado.ok
