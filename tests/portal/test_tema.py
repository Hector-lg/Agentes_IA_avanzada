"""Identidad visual del portal: el tema de Streamlit y las piezas HTML de `basecards.portal.tema`."""

from __future__ import annotations

import tomllib

import pytest

from basecards.modelo.config import ROOT
from basecards.portal import tema


def luminancia(color: str) -> float:
    canales = [int(color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in canales)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    claro, oscuro = sorted([luminancia(a), luminancia(b)], reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def test_config_de_streamlit_usa_los_colores_del_tema():
    config = tomllib.loads((ROOT / "dashboard" / ".streamlit" / "config.toml").read_text("utf-8"))
    assert config["theme"]["primaryColor"] == tema.ROJO
    assert config["theme"]["linkColor"] == tema.AGUA
    assert config["theme"]["sidebar"]["backgroundColor"] == tema.TINTA
    assert config["theme"]["chartCategoricalColors"][:2] == [tema.TINTA, tema.ROJO]


@pytest.mark.parametrize("tono", sorted(tema.TONOS))
def test_cada_tono_tiene_clase_y_contraste_aa(tono):
    fondo, texto = tema.TONOS[tono]
    assert f".bc-t-{tono} {{ background: {fondo}; color: {texto}; }}" in tema.CSS
    assert contraste(fondo, texto) >= 4.5
    assert contraste(tema.SUAVE, "#FFFFFF") >= 4.5  # notas sobre las tarjetas


def test_cada_severidad_tiene_tono():
    assert set(tema.TONO_SEVERIDAD.values()) <= set(tema.TONOS)


def test_el_texto_de_los_datos_se_escapa():
    peligroso = '<img src=x onerror="alert(1)">'
    for pieza in (
        tema.chip(peligroso),
        tema.insignia(peligroso, "rosa"),
        tema.kpi(peligroso, peligroso, peligroso, sufijo=peligroso),
        tema.marca(peligroso, peligroso),
        tema.pronto("E9", peligroso),
        tema.grupo("E9", peligroso),
        tema.lozenge(peligroso, "rosa"),
        tema.incidencia(
            peligroso,
            peligroso,
            [(peligroso, "rosa")],
            [(peligroso, peligroso)],
            [(peligroso, peligroso)],
        ),
    ):
        assert peligroso not in pieza
        assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in pieza


def test_piezas():
    assert tema.chips([("Fecha de corte 202609", "cielo")]) == (
        '<div class="bc-chips"><span class="bc-chip bc-t-cielo">Fecha de corte 202609</span></div>'
    )
    kpi = tema.kpi("Reglas con hallazgos", "7", "2 alta", sufijo="de 29")
    assert '<div class="bc-valor">7 <small>de 29</small></div>' in kpi
    assert tema.kpis([kpi, kpi]).count('class="bc-card bc-kpi"') == 2
    assert "<code>E4</code>Tickets<small>pronto</small>" in tema.pronto("E4", "Tickets")
    assert tema.grupo("E2", "Modelo MPDC") == (
        '<div class="bc-grupo"><code>E2</code><b>Modelo MPDC</b></div>'
    )
    assert tema.grupo("E2", "Modelo MPDC", abierta=True).startswith(
        '<div class="bc-grupo bc-abierta">'
    )


def test_logos_de_banamex_con_fondo_transparente():
    from PIL import Image

    recursos = ROOT / "dashboard" / "recursos"
    for nombre in ("banamex_logo.png", "banamex_logo_blanco.png", "banamex_simbolo.png"):
        imagen = Image.open(recursos / nombre)
        assert imagen.mode == "RGBA" and imagen.height == 96
        assert imagen.getpixel((0, 0))[3] == 0  # la esquina es transparente


def test_la_barra_lateral_conserva_su_scroll():
    """El subpanel del menú sale de la barra anclado y fijo, sin quitarle el scroll a la barra
    (con `overflow: visible` ya no se podía bajar a los filtros de los tableros)."""
    assert "overflow: visible" not in tema.CSS
    assert "position: fixed; position-anchor: --bc-grupo" in tema.CSS
    assert "@supports not (anchor-name: --bc-grupo)" in tema.CSS  # sin anclas: debajo
