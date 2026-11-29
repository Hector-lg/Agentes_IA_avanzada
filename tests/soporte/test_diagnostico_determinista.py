from __future__ import annotations

from basecards.soporte.config import cargar_plantillas_diagnostico
from basecards.soporte.diagnostico_determinista import CATEGORIAS, diagnosticar_determinista
from basecards.soporte.hallazgos import Hallazgo


def test_plantillas_cubren_reglas_principales():
    cfg = cargar_plantillas_diagnostico()
    plantillas = cfg["plantillas"]
    for rid in ["R-01", "R-14", "R-16", "P-01", "C-01", "K-01", "N-01"]:
        assert rid in plantillas
        assert plantillas[rid]["categoria_causa"] in CATEGORIAS


def test_diagnostico_k01():
    h = Hallazgo(
        regla_id="K-01",
        severidad="alta",
        descripcion="fuera de intervalo",
        filas_afectadas=1,
        total_filas=10,
        pct_filas=10.0,
        detalle={"hallazgo_id": "K-01-202609-abc", "desviacion": 1.8},
    )
    d = diagnosticar_determinista(h)
    assert d.hallazgo_id == "K-01-202609-abc"
    assert d.categoria_causa == "deterioro_riesgo"
    assert d.pendiente_de_diagnostico is True
    assert d.fuente == "determinista"
    assert d.causa_probable
    assert d.solucion_sugerida


def test_diagnostico_regla_desconocida_usa_default():
    h = Hallazgo(
        regla_id="Z-99",
        severidad="baja",
        descripcion="x",
        filas_afectadas=1,
        total_filas=1,
        pct_filas=100.0,
        detalle={"hallazgo_id": "Z-99-1"},
    )
    d = diagnosticar_determinista(h)
    assert d.categoria_causa == "desconocida"
