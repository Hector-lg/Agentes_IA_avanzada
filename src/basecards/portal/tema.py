"""Identidad visual del portal: la de Banamex (banamex.com y la App Banamex).

`dashboard/.streamlit/config.toml` pone el tema de Streamlit: botones en píldora rojos, fondo
verde agua, barra lateral verde azulado y la tipografía. Este módulo agrega lo que el tema no
cubre (tarjetas blancas, chips, insignias y la navegación por etapa) y arma esas piezas en HTML.
Todo texto que llega de los datos pasa por `html.escape`.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable
from html import escape
from pathlib import Path

import streamlit as st

TINTA = "#003746"  # títulos, barra lateral y texto de los botones secundarios
ROJO = "#FF1B44"  # acción principal y marca
AGUA = "#008294"  # enlaces
TEXTO = "#292C33"
SUAVE = "#5B6B70"
BORDE = "#DAE9EE"
LOGO_RUTA = Path(__file__).resolve().parents[3] / "config" / "branding" / "assets" / "banamex.svg"

# Tonos de chips e insignias: (fondo, texto), con contraste AA sobre fondo blanco.
TONOS = {
    "menta": ("#DDF7EB", "#0B5E45"),
    "durazno": ("#FFE6D3", "#953A00"),
    "rosa": ("#FFE0E5", "#B0102F"),
    "cielo": ("#DCEFF4", "#00566A"),
    "lila": ("#F1E4FB", "#5B2380"),
    "gris": ("#EDF2F3", "#44555B"),
}
TONO_SEVERIDAD = {
    "critica": "rosa",
    "alta": "durazno",
    "media": "cielo",
    "baja": "gris",
    "info": "gris",
}

CSS = f"""
[data-testid="stApp"]::before {{
  content: ""; position: fixed; inset: 0 0 auto 0; height: 4px; background: {ROJO}; z-index: 1000000;
}}
[data-testid="stMainBlockContainer"] {{ padding-top: 2.2rem; max-width: 1320px; }}
h1, h2, h3 {{ color: {TINTA}; letter-spacing: -0.01em; }}
[data-testid="stMainBlockContainer"] h1 {{ font-size: 2rem; font-weight: 600; color: {TINTA} !important; }}

/* Barra lateral: marca, navegación por etapa y usuario */
.bc-marca {{ display: flex; gap: 10px; align-items: center; margin: 4px 0 18px; }}
.bc-logo-wrap {{ background: #fff; border-radius: 8px; padding: 6px 8px; width: 176px; }}
.bc-logo-wrap img {{ display: block; width: 100%; height: auto; }}
.bc-marca b {{ display: block; font-size: 1.02rem; color: #fff; }}
.bc-marca small {{ color: #A9C7CF; font-size: 0.8rem; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] a {{
  border-radius: 10px; padding: 8px 10px; color: #E8F3F5;
}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover {{ background: #0B4757; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] p {{ font-size: 0.95rem; }}
[data-testid="stSidebar"] [data-testid="stPageLink"] code, .bc-pronto code {{
  background: #0B4757; color: #fff; border-radius: 6px; padding: 2px 6px; margin-right: 8px;
  font-family: inherit; font-size: 0.72rem; font-weight: 700;
}}
.st-key-bc-nav-activa [data-testid="stPageLink"] a {{ background: #fff !important; }}
.st-key-bc-nav-activa [data-testid="stPageLink"] p {{ color: {TINTA} !important; font-weight: 600; }}
.st-key-bc-nav-activa [data-testid="stPageLink"] code {{ background: {ROJO} !important; }}
.bc-pronto {{ display: flex; align-items: center; padding: 8px 10px; color: #7FA3AD; font-size: 0.95rem; }}
.bc-pronto small {{ margin-left: auto; font-size: 0.68rem; letter-spacing: 0.06em; text-transform: uppercase; }}

/* Tarjetas */
.bc-card, .st-key-bc-card-dictamen, .st-key-bc-card-servicios {{
  background: #fff; border: 1px solid {BORDE}; border-radius: 16px; padding: 20px 24px;
}}
.st-key-bc-card-dictamen, .st-key-bc-card-servicios {{ gap: 0.5rem; }}
.bc-ceja {{
  font-size: 0.74rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  color: {SUAVE}; margin: 0 0 6px;
}}
.bc-card h3, .bc-dictamen h3 {{ font-size: 1.15rem; margin: 0 0 6px; padding: 0; }}
.bc-dictamen h2 {{ font-size: 1.6rem; font-weight: 600; margin: 0; padding: 0; display: inline; }}
.bc-dictamen p {{ color: {SUAVE}; margin: 10px 0 0; line-height: 1.5; }}
.bc-nota {{ color: {SUAVE}; font-size: 0.84rem; margin: 4px 0 0; }}

/* Chips e insignias */
.bc-chips {{ display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }}
.bc-chip, .bc-insignia {{
  display: inline-block; border-radius: 999px; font-size: 0.78rem; font-weight: 600;
  padding: 4px 12px; white-space: nowrap; vertical-align: middle;
}}
.bc-insignia {{ font-size: 0.74rem; padding: 3px 10px; }}
{"".join(f".bc-t-{n} {{ background: {f}; color: {c}; }}" for n, (f, c) in TONOS.items())}

/* Indicadores */
.bc-kpis {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); }}
.bc-kpi .bc-valor {{ font-size: 2rem; font-weight: 600; color: {TINTA}; line-height: 1.2; }}
.bc-kpi .bc-valor small {{ font-size: 1rem; color: {SUAVE}; font-weight: 400; }}

/* Pipeline del corte */
.bc-fila {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
.bc-pasos {{
  display: grid; gap: 12px; margin-top: 14px; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
}}
.bc-paso {{ border: 1px solid {BORDE}; border-radius: 12px; padding: 14px; background: #fff; }}
.bc-paso code {{
  background: {TINTA}; color: #fff; border-radius: 6px; padding: 2px 6px; font-family: inherit;
  font-size: 0.72rem; font-weight: 700;
}}
.bc-paso b {{ display: block; color: {TINTA}; margin: 12px 0 8px; }}
.bc-paso-esperando {{ background: #FFF6EC; border-color: #FFD2AE; }}

/* Pendientes y actividad */
.bc-lista {{ list-style: none; margin: 8px 0 0 !important; padding: 0 !important; }}
.bc-lista li {{
  display: flex; gap: 12px; align-items: flex-start; padding: 12px 0;
  border-top: 1px solid {BORDE}; margin: 0 !important;
}}
.bc-lista li:first-child {{ border-top: 0; }}
.bc-lista b {{ display: block; color: {TINTA}; font-weight: 600; }}
.bc-lista small {{ color: {SUAVE}; }}
.bc-lista .bc-insignia {{ min-width: 76px; text-align: center; }}
.bc-tabla {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.9rem; }}
.bc-tabla th {{ text-align: left; color: {SUAVE}; font-weight: 600; padding: 8px 6px; }}
.bc-tabla td {{ border-top: 1px solid {BORDE}; padding: 10px 6px; vertical-align: top; }}
.bc-tabla td:first-child {{ white-space: nowrap; color: {SUAVE}; }}
.bc-tabla code {{ font-size: 0.78rem; color: {TINTA}; background: none; }}

/* Acciones con forma de botón (enlaces de página): contorno y principal */
.st-key-bc-boton-sec a, .st-key-bc-boton-pri a {{
  justify-content: center; border-radius: 24px; padding: 9px 18px; border: 1.5px solid {TINTA};
  background: #fff;
}}
.st-key-bc-boton-sec p, .st-key-bc-boton-pri p {{ color: {TINTA}; font-weight: 700; }}
.st-key-bc-boton-pri a {{ background: {ROJO}; border-color: {ROJO}; }}
.st-key-bc-boton-pri a:hover {{ background: #E0002E; }}
.st-key-bc-boton-pri p {{ color: #fff; }}
@media (max-width: 640px) {{
  .st-key-bc-boton-sec, .st-key-bc-boton-pri {{ width: 100% !important; }}
  [data-testid="stMainBlockContainer"] h1 {{ font-size: 1.6rem; }}
}}
"""


def aplicar() -> None:
    """Agrega el CSS del portal a la página (una vez por corrida)."""
    st.html(f"<style>{CSS}</style>")


def texto(valor: object) -> str:
    return escape(str(valor))


def chip(etiqueta: str, tono: str = "gris") -> str:
    return f'<span class="bc-chip bc-t-{tono}">{texto(etiqueta)}</span>'


def insignia(etiqueta: str, tono: str = "gris") -> str:
    return f'<span class="bc-insignia bc-t-{tono}">{texto(etiqueta)}</span>'


def chips(pares: Iterable[tuple[str, str]]) -> str:
    """Fila de chips alineada a la derecha: [(etiqueta, tono)]."""
    return '<div class="bc-chips">' + "".join(chip(e, t) for e, t in pares) + "</div>"


def _logo_data_uri() -> str:
    """Devuelve el SVG empaquetado para que el sidebar funcione sin ruta pública."""
    try:
        contenido = base64.b64encode(LOGO_RUTA.read_bytes()).decode("ascii")
    except OSError:
        return ""
    return f"data:image/svg+xml;base64,{contenido}"


def marca(titulo: str = "Agentes", subtitulo: str = "") -> str:
    logo = _logo_data_uri()
    imagen = f'<div class="bc-logo-wrap"><img src="{logo}" alt="Banamex"></div>' if logo else ""
    return (
        f'<div class="bc-marca">{imagen}<span><b>{texto(titulo)}</b>'
        f"<small>{texto(subtitulo)}</small></span></div>"
    )


def pronto(etapa: str, titulo: str) -> str:
    """Entrada de la navegación para una página que todavía no existe."""
    return (
        f'<div class="bc-pronto"><code>{texto(etapa)}</code>{texto(titulo)}'
        "<small>pronto</small></div>"
    )


def kpi(ceja: str, valor: str, nota: str = "", sufijo: str = "") -> str:
    extra = f" <small>{texto(sufijo)}</small>" if sufijo else ""
    return (
        f'<div class="bc-card bc-kpi"><p class="bc-ceja">{texto(ceja)}</p>'
        f'<div class="bc-valor">{texto(valor)}{extra}</div>'
        f'<p class="bc-nota">{texto(nota)}</p></div>'
    )


def kpis(tarjetas: Iterable[str]) -> str:
    return '<div class="bc-kpis">' + "".join(tarjetas) + "</div>"
