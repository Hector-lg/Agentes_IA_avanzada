"""Identidad visual del portal: la de Banamex (banamex.com y la App Banamex).

`dashboard/.streamlit/config.toml` pone el tema de Streamlit: botones en píldora rojos, fondo
verde agua, barra lateral verde azulado y la tipografía. Este módulo agrega lo que el tema no
cubre (tarjetas blancas, chips, insignias y la navegación por etapa) y arma esas piezas en HTML.
Todo texto que llega de los datos pasa por `html.escape`.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from functools import cache
from html import escape
from pathlib import Path

import streamlit as st

TINTA = "#003746"  # títulos, barra lateral y texto de los botones secundarios
ROJO = "#FF1B44"  # acción principal y marca
AGUA = "#008294"  # enlaces
TEXTO = "#292C33"
SUAVE = "#5B6B70"
BORDE = "#DAE9EE"
AGUA_CLARO = "#EDF6F7"  # resalte del menú y subpaneles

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

/* Barra lateral: logo de Banamex, menú en un panel blanco (como banamex.com) y usuario */
[data-testid="stSidebarHeader"] {{ padding-top: 1.5rem; }}
.bc-marca {{ margin: -6px 6px 14px; }}
.bc-marca b {{ display: block; color: #fff; font-size: 1rem; }}
.bc-marca small {{ color: #A9C7CF; font-size: 0.8rem; }}
.st-key-bc-menu {{
  background: #fff; border-radius: 24px; padding: 12px 10px; gap: 2px;
  box-shadow: 0 10px 30px rgba(0, 20, 28, 0.25);
}}
.st-key-bc-menu [data-testid="stPageLink"] a, .bc-grupo, .bc-pronto {{
  display: flex; align-items: center; gap: 4px; min-height: 42px; margin: 0;
  border-radius: 14px; padding: 6px 12px; box-sizing: border-box;
}}
.st-key-bc-menu [data-testid="stElementContainer"] {{ margin: 0 !important; }}
.st-key-bc-menu [data-testid="stPageLink"] p, .bc-grupo b {{
  color: {TINTA} !important; font-weight: 700; font-size: 0.94rem;
}}
.st-key-bc-menu [data-testid="stPageLink"] a:hover, [class*="st-key-bc-grupo-"]:hover .bc-grupo,
.bc-grupo.bc-abierta, [class*="st-key-bc-nav-activa"] [data-testid="stPageLink"] a {{
  background: {AGUA_CLARO} !important;
}}
.st-key-bc-menu [data-testid="stPageLink"] a::after, .bc-grupo::after {{
  content: ""; flex: none; width: 7px; height: 7px; margin-left: auto;
  border-top: 2px solid {TINTA}; border-right: 2px solid {TINTA}; transform: rotate(45deg);
}}
[class*="st-key-bc-nav-activa"] [data-testid="stPageLink"] a::after {{ opacity: 0; }}
.st-key-bc-menu code, .bc-grupo code, .bc-pronto code {{
  background: {TINTA}; color: #fff; border-radius: 6px; padding: 2px 6px; margin-right: 8px;
  font-family: inherit; font-size: 0.72rem; font-weight: 700;
}}
[class*="st-key-bc-nav-activa"] code, .bc-grupo.bc-abierta code {{ background: {ROJO} !important; }}
[class*="st-key-bc-nav-alerta"] [data-testid="stPageLink"] p::after {{
  content: ""; display: inline-block; width: 10px; height: 10px; margin-left: 10px;
  border-radius: 50%; background: {ROJO}; vertical-align: middle;
}}
.bc-pronto {{ color: #8AA3AA; font-weight: 600; font-size: 0.94rem; }}
.bc-pronto code {{ background: #C3D3D8; }}
.bc-pronto small {{
  margin-left: auto; border-radius: 999px; padding: 2px 8px; background: #EDF2F3; color: {SUAVE};
  font-size: 0.66rem; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase;
}}
/* Subpanel de una etapa con varias páginas: se abre al pasar el mouse o con el teclado.
   Es fijo y anclado a su encabezado (CSS anchor positioning) para salir por fuera de la barra
   sin quitarle el scroll. Sin soporte de anclas, o en el celular, va debajo de la opción. */
[class*="st-key-bc-grupo-"] {{ gap: 0; anchor-scope: --bc-grupo; }}
.bc-grupo {{ anchor-name: --bc-grupo; }}
[class*="st-key-bc-sub-"] {{
  display: none; position: fixed; position-anchor: --bc-grupo; width: 250px;
  top: calc(anchor(top) - 12px); left: calc(anchor(right) + 20px);
  z-index: 1000000; gap: 2px; padding: 12px 10px; border-radius: 22px; background: {AGUA_CLARO};
  box-shadow: 0 10px 30px rgba(0, 20, 28, 0.25);
}}
[class*="st-key-bc-sub-"]::before {{
  content: ""; position: absolute; top: 0; bottom: 0; left: -26px; width: 26px;
}}
[class*="st-key-bc-grupo-"]:hover [class*="st-key-bc-sub-"],
[class*="st-key-bc-grupo-"]:focus-within [class*="st-key-bc-sub-"] {{ display: flex; }}
[class*="st-key-bc-sub-"] [data-testid="stPageLink"] a::after {{ display: none; }}
[class*="st-key-bc-sub-"] [data-testid="stPageLink"] a:hover,
[class*="st-key-bc-sub-"] [class*="st-key-bc-nav-activa"] [data-testid="stPageLink"] a {{
  background: #fff !important;
}}
@supports not (anchor-name: --bc-grupo) {{
  [class*="st-key-bc-sub-"] {{
    display: flex; position: static; width: auto; margin: 2px 0 4px 18px; box-shadow: none;
  }}
}}
@media (max-width: 767px) {{
  [class*="st-key-bc-sub-"] {{
    display: flex; position: static; width: auto; margin: 2px 0 4px 18px; box-shadow: none;
  }}
}}
.st-key-bc-usuario {{ margin-top: 18px; padding: 0 6px; }}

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

/* Incidencia (bandeja tipo Jira): lozenge corto, cuerpo y ficha lateral */
.bc-lozenge {{
  display: inline-block; border-radius: 3px; font-size: 0.72rem; font-weight: 700;
  letter-spacing: 0.04em; text-transform: uppercase; padding: 2px 8px;
  white-space: nowrap; vertical-align: middle;
}}
.bc-lozenges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
.bc-issue {{
  display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 8px 28px;
  background: #fff; border: 1px solid {BORDE}; border-radius: 16px; padding: 20px 24px;
  margin-top: 16px;
}}
.bc-issue-clave {{
  margin: 0; font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 0.82rem; font-weight: 700; color: {AGUA};
}}
.bc-issue h3 {{ font-size: 1.35rem; margin: 4px 0 0; padding: 0; }}
.bc-issue-bloque {{ margin-top: 16px; }}
.bc-issue-texto {{ margin: 0; color: {TEXTO}; line-height: 1.55; white-space: pre-wrap; }}
.bc-ficha {{ border-left: 1px solid {BORDE}; padding-left: 20px; }}
.bc-ficha dl {{ margin: 0; }}
.bc-ficha dt {{
  font-size: 0.72rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
  color: {SUAVE}; margin-top: 12px;
}}
.bc-ficha dt:first-child {{ margin-top: 0; }}
.bc-ficha dd {{ margin: 2px 0 0; color: {TINTA}; font-weight: 600; }}
.bc-lectura {{ margin-top: 16px; }}
@media (max-width: 800px) {{
  .bc-issue {{ grid-template-columns: 1fr; }}
  .bc-ficha {{ border-left: 0; border-top: 1px solid {BORDE}; padding: 12px 0 0; }}
}}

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


RECURSOS = Path(__file__).resolve().parents[3] / "dashboard" / "recursos"

# Pantalla de entrada (Entrar, sesión vencida, login sin configurar), pensada para escritorio: una
# tarjeta blanca con un panel azul a la izquierda (logo en blanco, mensaje y el símbolo de marca de
# agua) y el título y el botón a la derecha. En el celular el panel se oculta y queda la columna del
# botón con el logo a color. El login de Keycloak tiene la misma composición (tema `basecards` en
# infra/keycloak/themes).
CSS_ENTRADA = f"""
[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stApp"] [data-testid="stMainBlockContainer"] {{ max-width: 1040px; padding-top: 8vh; }}
.st-key-bc-entrada-tarjeta {{
  background: #fff; border-radius: 24px; padding: 14px;
  box-shadow: 0 18px 50px rgba(0, 55, 70, 0.12);
}}
.st-key-bc-entrada-tarjeta [data-testid="stHorizontalBlock"] {{ gap: 0; align-items: stretch; }}
.st-key-bc-entrada-tarjeta [data-testid="stColumn"]:last-child {{
  padding: 56px 52px 32px; align-self: center;
}}
.bc-entrada-panel {{
  position: relative; overflow: hidden; box-sizing: border-box; min-height: 560px; height: 100%;
  border-radius: 16px; padding: 44px 40px; color: #fff;
  background: linear-gradient(160deg, {TINTA} 0%, #0B4757 100%);
}}
.bc-entrada-panel::after {{
  content: ""; position: absolute; right: -90px; bottom: -90px; width: 380px; height: 370px;
  background: var(--bc-simbolo) no-repeat center / contain; opacity: 0.12; pointer-events: none;
}}
.bc-entrada-panel img {{ height: 36px; width: auto; display: block; }}
.bc-entrada-panel h2 {{
  color: #fff !important; font-size: 2rem; font-weight: 600; line-height: 1.25;
  margin: 72px 0 16px; padding: 0; max-width: 380px;
}}
.bc-entrada-panel p {{ color: #CFE3E8; font-size: 1rem; line-height: 1.55; max-width: 360px; }}
.bc-entrada .bc-solo-movil {{ display: none; height: 40px; width: auto; margin-bottom: 20px; }}
.bc-entrada h1 {{
  font-size: 1.7rem !important; font-weight: 700; color: {TINTA} !important; margin: 0; padding: 0;
}}
.bc-entrada .bc-entrada-ceja {{ color: {SUAVE}; font-size: 0.95rem; margin: 4px 0 28px; }}
.bc-entrada p {{ color: {TEXTO}; font-size: 1rem; line-height: 1.5; }}
.st-key-bc-entrada-boton button {{ min-height: 48px; font-weight: 700; }}
.bc-entrada-pie {{ color: {SUAVE}; font-size: 0.8rem; margin-top: 40px; }}
@media (max-width: 760px) {{
  [data-testid="stApp"] [data-testid="stMainBlockContainer"] {{ padding-top: 4vh; }}
  .st-key-bc-entrada-tarjeta [data-testid="stColumn"]:first-child {{ display: none; }}
  .st-key-bc-entrada-tarjeta [data-testid="stColumn"]:last-child {{ padding: 32px 22px 20px; }}
  .bc-entrada .bc-solo-movil {{ display: block; }}
}}
"""

PANEL_TITULO = "Analítica y agentes para el portafolio de tarjetas"
PANEL_TEXTO = (
    "Curvas de cosecha, hallazgos del corte, tickets y documentos que se verifican contra el "
    "cálculo antes de publicarse."
)


@cache
def _data_uri(nombre: str) -> str:
    datos = base64.b64encode((RECURSOS / nombre).read_bytes()).decode("ascii")
    return f"data:image/png;base64,{datos}"


@contextmanager
def entrada(
    titulo: str, texto_entrada: str, ceja: str = "Agentes de analítica · Data Science Cards"
) -> Iterator[None]:
    """Tarjeta de la pantalla de entrada. Lo que va dentro del `with` (botón, aviso) queda en la
    columna derecha, debajo del título."""
    st.html(
        f"<style>{CSS_ENTRADA}"
        f'[data-testid="stApp"] {{ --bc-simbolo: url("{_data_uri("banamex_simbolo_grande_blanco.png")}"); }}'
        "</style>"
    )
    with st.container(key="bc-entrada-tarjeta"):
        panel, formulario = st.columns([1.05, 1])
        with panel:
            st.html(
                f'<div class="bc-entrada-panel">'
                f'<img src="{_data_uri("banamex_logo_blanco.png")}" alt="Banamex">'
                f"<h2>{texto(PANEL_TITULO)}</h2><p>{texto(PANEL_TEXTO)}</p></div>"
            )
        with formulario:
            st.html(
                f'<div class="bc-entrada">'
                f'<img class="bc-solo-movil" src="{_data_uri("banamex_logo.png")}" alt="Banamex">'
                f'<h1>{texto(titulo)}</h1><div class="bc-entrada-ceja">{texto(ceja)}</div>'
                f"<p>{texto(texto_entrada)}</p></div>"
            )
            yield
            st.html(
                '<div class="bc-entrada-pie">Uso interno de la plataforma Base Cards. Si no '
                "tienes usuario, pídelo a quien la administra.</div>"
            )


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


def lozenge(etiqueta: str, tono: str = "gris") -> str:
    """Prioridad o estado en rectángulo corto, como el status de una incidencia."""
    return f'<span class="bc-lozenge bc-t-{tono}">{texto(etiqueta)}</span>'


def incidencia(
    clave: str,
    titulo: str,
    lozenges: Iterable[tuple[str, str]],
    bloques: Iterable[tuple[str, str]],
    ficha: Iterable[tuple[str, str]],
) -> str:
    """Panel de una incidencia: clave, título, lozenges, bloques de texto y ficha lateral.

    Los bloques vacíos no se pintan. Todo texto de datos pasa por `texto`.
    """
    marcas = "".join(lozenge(etiqueta, tono) for etiqueta, tono in lozenges)
    cuerpo = "".join(
        '<div class="bc-issue-bloque">'
        f'<p class="bc-ceja">{texto(ceja)}</p>'
        f'<p class="bc-issue-texto">{texto(cuerpo_txt)}</p></div>'
        for ceja, cuerpo_txt in bloques
        if str(cuerpo_txt or "").strip()
    )
    datos = "".join(
        f"<dt>{texto(campo)}</dt><dd>{texto(valor)}</dd>" for campo, valor in ficha
    )
    return (
        '<article class="bc-issue"><div class="bc-issue-main">'
        f'<p class="bc-issue-clave">{texto(clave)}</p><h3>{texto(titulo)}</h3>'
        f'<div class="bc-lozenges">{marcas}</div>{cuerpo}</div>'
        f'<aside class="bc-ficha"><p class="bc-ceja">Detalles</p><dl>{datos}</dl></aside>'
        "</article>"
    )


def marca(titulo: str = "Agentes", subtitulo: str = "") -> str:
    """Nombre del portal, debajo del logo de Banamex (`st.logo`)."""
    pie = f"<small>{texto(subtitulo)}</small>" if subtitulo else ""
    return f'<div class="bc-marca"><b>{texto(titulo)}</b>{pie}</div>'


def grupo(etapa: str, titulo: str, abierta: bool = False) -> str:
    """Encabezado de una etapa con varias páginas; `abierta` si una de ellas está abierta."""
    clase = "bc-grupo bc-abierta" if abierta else "bc-grupo"
    return f'<div class="{clase}"><code>{texto(etapa)}</code><b>{texto(titulo)}</b></div>'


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
