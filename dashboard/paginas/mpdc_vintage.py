"""Tablero del MPDC (issue #11): curvas de vintage observadas contra esperadas y cohortes fuera de
intervalo en el corte.

    streamlit run dashboard/paginas/mpdc_vintage.py

Las cifras salen de `basecards.modelo.consultas`; esta página solo filtra y dibuja.
Variables: FECHA_CORTE, DIR_PREDICCIONES, DIR_CORTES y MPDC_DIR_MODELOS.
"""

from __future__ import annotations

import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from basecards.modelo import consultas
from basecards.portal import tema

NOMBRE = {"tasa_ncl": "Tasa NCL", "tasa_over30": "Tasa Over30", None: "Todos"}
# Colores de Banamex (basecards.portal.tema): observado en tinta, esperado en rojo, banda agua
OBSERVADO, ESPERADO, BANDA = tema.TINTA, tema.ROJO, "rgba(0, 130, 148, 0.16)"
POR_FILA = 3


@st.cache_data(ttl=60, show_spinner=False)
def cargar(corte: int) -> tuple[consultas.Fuentes, dict]:
    f = consultas.fuentes(corte)
    return f, consultas.opciones(f)


@st.cache_data(show_spinner=False)
def resumen(f: consultas.Fuentes) -> pd.DataFrame:
    return consultas.resumen_corte(f)


@st.cache_data(show_spinner="Calculando las curvas…")
def curvas(
    f: consultas.Fuentes, indicador: str, estrategia: str, cosechas: tuple, segmentos: tuple
):
    return consultas.curvas_vintage(
        f, indicador, estrategias=[estrategia], cosechas=cosechas, segmentos=segmentos
    )


@st.cache_data(show_spinner=False)
def fuera(f: consultas.Fuentes, indicador: str | None, solo_corte: bool, solo_k01: bool):
    return consultas.fuera_de_intervalo(
        f, indicador=indicador, solo_corte=solo_corte, solo_k01=solo_k01
    )


def figura_curvas(datos: pd.DataFrame, cosechas: list[int]) -> go.Figure:
    """Una gráfica por cosecha: banda 5–95, q50 esperada y curva observada."""
    filas = -(-len(cosechas) // POR_FILA)
    fig = make_subplots(
        rows=filas, cols=POR_FILA, subplot_titles=[str(v) for v in cosechas], shared_yaxes=True
    )
    for i, vintage in enumerate(cosechas):
        d = datos.loc[datos["VINTAGE"] == vintage]
        fila, col, leyenda = i // POR_FILA + 1, i % POR_FILA + 1, i == 0
        trazos = [
            go.Scatter(
                x=d["MOB"], y=d["q95"], line={"width": 0}, hoverinfo="skip", showlegend=False
            ),
            go.Scatter(
                x=d["MOB"],
                y=d["q05"],
                name="Banda 5–95",
                fill="tonexty",
                fillcolor=BANDA,
                line={"width": 0},
                legendgroup="banda",
                showlegend=leyenda,
            ),
            go.Scatter(
                x=d["MOB"],
                y=d["q50"],
                name="Esperado (q50)",
                line={"color": ESPERADO, "dash": "dash"},
                legendgroup="q50",
                showlegend=leyenda,
            ),
            go.Scatter(
                x=d["MOB"],
                y=d["observado"],
                name="Observado",
                mode="lines+markers",
                line={"color": OBSERVADO},
                legendgroup="obs",
                showlegend=leyenda,
            ),
        ]
        for trazo in trazos:
            fig.add_trace(trazo, row=fila, col=col)
    fig.update_yaxes(tickformat=".1%")
    fig.update_xaxes(title_text="MOB", row=filas)
    fig.update_layout(height=280 * filas, margin={"t": 40, "b": 10}, legend={"orientation": "h"})
    return fig


st.set_page_config(page_title="MPDC · Curvas de vintage", layout="wide")
st.title("Curvas de vintage del MPDC")
corte_default = int(os.environ.get("FECHA_CORTE") or consultas.CORTE_DEFAULT)
corte = st.sidebar.number_input("Corte (AAAAMM)", value=corte_default, step=1, format="%d")
try:
    f, op = cargar(int(corte))
except consultas.DatosNoDisponibles as e:
    st.error(str(e))
    st.stop()
st.caption(f"Corte {f.corte} · MPDC v{f.version_modelo} · puntuado {f.creado}")

# Resumen del corte: filas del mes fuera de la banda y candidatas a K-01
for col, fila in zip(st.columns(len(op["indicadores"])), resumen(f).itertuples(), strict=False):
    col.metric(
        f"{NOMBRE[fila.indicador]}: filas del corte fuera de la banda",
        f"{fila.pct_fuera:.1f}%",
        help=(
            f"{fila.filas_corte:,} filas del mes del corte: {fila.pct_arriba:.1f}% arriba de q95 "
            f"y {fila.pct_abajo:.1f}% abajo de q05. Con la banda 5–95 se espera alrededor de 10%. "
            f"Candidatas a K-01 (ENRACCTS ≥ {consultas.enraccts_min()}): "
            f"{fila.candidatas_k01_corte} en el mes del corte y {fila.candidatas_k01} en total."
        ),
        border=True,
    )

# Curvas observadas contra esperadas
indicador = st.sidebar.radio("Indicador", op["indicadores"], format_func=NOMBRE.get)
estrategia = st.sidebar.selectbox("Estrategia", sorted(op["cosechas"]))
disponibles = op["cosechas"][estrategia]
cosechas = st.sidebar.multiselect("Cosechas", disponibles, default=disponibles[-6:])
segmentos = st.sidebar.multiselect("Segmentos (vacío: todos)", op["segmentos"][estrategia])

st.subheader(f"{NOMBRE[indicador]} de {estrategia}: observado contra esperado")
st.caption(
    "Por cosecha y MOB: observado = Σ numerador / Σ denominador del corte; la q50 y la banda son "
    "el promedio de las cohortes ponderado por la misma exposición (la banda del grupo real es "
    "más angosta)."
)
if cosechas:
    datos = curvas(f, indicador, estrategia, tuple(sorted(cosechas)), tuple(segmentos))
    st.plotly_chart(figura_curvas(datos, sorted(cosechas)))
    with st.expander("Datos de la gráfica"):
        st.dataframe(datos, hide_index=True)
else:
    st.info("Elige al menos una cosecha.")

# Cohortes fuera de intervalo, insumo visual de K-01
st.subheader("Cohortes fuera de intervalo")
c1, c2, c3 = st.columns(3)
ind_tabla = c1.selectbox(
    "Indicador de la tabla", [None, *op["indicadores"]], format_func=NOMBRE.get
)
solo_corte = c2.toggle("Solo el mes del corte", value=True)
solo_k01 = c3.toggle(f"Solo candidatas a K-01 (ENRACCTS ≥ {consultas.enraccts_min()})")
tabla = fuera(f, ind_tabla, solo_corte, solo_k01)
total = int(tabla["total"].iat[0]) if len(tabla) else 0
st.caption(
    f"{total:,} filas fuera de la banda; se muestran las {len(tabla):,} de mayor desviación."
)
porcentaje = st.column_config.NumberColumn(format="percent")
primero = ["indicador", "desviacion", "lado", "observado", "q05", "q50", "q95"]
st.dataframe(
    tabla,
    hide_index=True,
    column_order=[*primero, *(c for c in tabla.columns if c not in {*primero, "total"})],
    column_config={
        **{c: porcentaje for c in ("observado", "q05", "q50", "q95")},
        "desviacion": st.column_config.NumberColumn(
            "desviación",
            format="%.2f",
            help="PRD §6.6: pasa de 1 fuera de la banda. 99 indica que la banda no tiene ancho de "
            "ese lado (q50 = q95 o q05 = q50).",
        ),
        "nclamts": st.column_config.NumberColumn(format="dollar"),
    },
)
