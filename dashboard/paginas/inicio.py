"""Inicio del portal: estado del corte (E1 → E2 → E3) y de los servicios de la plataforma.

Corre dentro del portal (`streamlit run dashboard/app.py`). Las cifras salen de
`basecards.portal.estado`; esta página solo las acomoda.
"""

from __future__ import annotations

import os

import streamlit as st

from basecards.portal import estado

ETIQUETA = {estado.OK: "Listo", estado.ALERTA: "Revisar", estado.FALTA: "Pendiente"}
ICONO = {
    estado.OK: ":material/check_circle:",
    estado.ALERTA: ":material/warning:",
    estado.FALTA: ":material/hourglass_empty:",
}
COLOR = {estado.OK: "green", estado.ALERTA: "orange", estado.FALTA: "gray"}
ENLACES = {
    "E2": [
        ("paginas/mpdc_vintage.py", "Curvas de vintage", ":material/show_chart:"),
        ("paginas/mpdc_rentabilidad.py", "Riesgo × rentabilidad", ":material/scatter_plot:"),
    ],
}


@st.cache_data(ttl=60, show_spinner="Leyendo el estado del corte…")
def cargar_etapas(corte: int) -> list[estado.Etapa]:
    return estado.estado_corte(corte)


@st.cache_data(ttl=30, show_spinner="Consultando la API…")
def cargar_salud() -> dict:
    return estado.salud_servicios()


def texto(valor: str) -> str:
    """Escapa `$` para que Markdown no lo lea como fórmula."""
    return valor.replace("$", r"\$")


def tarjeta(etapa: estado.Etapa) -> None:
    st.markdown(f"**{etapa.titulo}**")
    st.badge(ETIQUETA[etapa.estado], icon=ICONO[etapa.estado], color=COLOR[etapa.estado])
    st.write(texto(etapa.resumen))
    cifras = list(etapa.cifras.items())
    if cifras:
        nombre, valor = cifras[0]
        st.metric(nombre, valor)
        for nombre, valor in cifras[1:]:
            st.markdown(f"{nombre}: **{texto(valor)}**")
    if etapa.siguiente:
        st.code(etapa.siguiente, language="bash")
    for ruta, titulo, icono in ENLACES.get(etapa.clave, []):
        st.page_link(ruta, label=titulo, icon=icono)


def servicios(salud: dict) -> None:
    filas = estado.resumen_servicios(salud)
    if not filas:
        st.info(
            f"La API no responde en {salud['api']}. Levántala con "
            "`docker compose up -d api`, o cambia la dirección con `PORTAL_API_URL`.",
            icon=":material/cloud_off:",
        )
        return
    for col, (nombre, valor, nivel) in zip(st.columns(len(filas)), filas, strict=True):
        col.markdown(f"**{nombre}**")
        col.badge(valor, color={"ok": "green", "omitido": "gray"}.get(nivel, "red"))
    st.caption(f"`/health` de la plataforma y `/salud` del MPDC en {salud['api']}.")


st.title("Base Cards")
st.caption(
    "Plataforma de analítica y agentes sobre el cubo Base Cards: del corte mensual a la curva "
    "esperada del MPDC y a los hallazgos del Agente de Soporte."
)

cortes = estado.cortes_disponibles()
preferido = int(os.environ.get("FECHA_CORTE") or 0)
opciones = cortes or [preferido or 202609]
corte = st.sidebar.selectbox(
    "Corte (AAAAMM)", opciones, index=opciones.index(preferido) if preferido in opciones else 0
)

st.subheader(f"Corte {corte}: E1 → E2 → E3")
for col, etapa in zip(st.columns(3), cargar_etapas(int(corte)), strict=True):
    with col.container(border=True, height="stretch"):
        tarjeta(etapa)

st.subheader("Servicios")
servicios(cargar_salud())
