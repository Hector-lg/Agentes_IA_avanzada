"""Lo que el portal resume de las salidas publicadas del corte."""

from __future__ import annotations

from basecards.portal import resumen
from tests.portal.conftest import CORTE, publicar_e1


def test_duracion():
    assert resumen.duracion(85.82) == "1 min 26 s"
    assert resumen.duracion(41) == "41 s"
    assert resumen.duracion(None) == ""


def test_reglas_de_e1_son_las_de_la_politica_menos_k01():
    assert resumen.reglas_e1() == 29


def test_publicado_e1(dirs):
    assert resumen.publicado_e1(CORTE, dirs["dir_cortes"]) == (None, None)
    publicar_e1(dirs, dictamen=None)
    manifiesto, validacion = resumen.publicado_e1(CORTE, dirs["dir_cortes"])
    assert manifiesto["filas"] == 1234 and validacion is None
