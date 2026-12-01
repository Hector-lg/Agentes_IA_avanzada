"""Tablero del MPDC (issue #11): mapa riesgo × rentabilidad, ranking de estrategias y calidad del
modelo.

    streamlit run dashboard/paginas/mpdc_rentabilidad.py

Las cifras salen de `basecards.modelo.consultas`; esta página solo filtra y dibuja.
Variables: FECHA_CORTE, DIR_PREDICCIONES, DIR_CORTES y MPDC_DIR_MODELOS.
"""

from __future__ import annotations

import os

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from basecards.modelo import consultas
from basecards.portal import tema

NOMBRE = {"tasa_ncl": "Tasa NCL", "tasa_over30": "Tasa Over30", "margen_por_cuenta": "Margen"}
COLORES = {"backtest con CQR": tema.TINTA, "filas del corte": tema.ROJO}


@st.cache_data(ttl=60, show_spinner=False)
def cargar(corte: int) -> tuple[consultas.Fuentes, dict]:
    f = consultas.fuentes(corte)
    return f, consultas.opciones(f)


@st.cache_data(show_spinner=False)
def mapa(f: consultas.Fuentes, por_segmento: bool, familia: str | None, desde: int, hasta: int):
    return consultas.riesgo_rentabilidad(
        f, por_segmento=por_segmento, familia=familia, vintage_desde=desde, vintage_hasta=hasta
    )


@st.cache_data(show_spinner=False)
def calidad(f: consultas.Fuentes) -> dict:
    return consultas.calidad_modelo(f)


def figura_mapa(datos: pd.DataFrame, umbrales: dict[str, float], por_segmento: bool) -> go.Figure:
    """NCL esperada contra margen esperado; el tamaño es el número de cuentas."""
    fig = px.scatter(
        datos,
        x="tasa_ncl_q50",
        y="margen_por_cuenta_q50",
        size="cuentas",
        color="STRATEGY",
        hover_name="STRATEGY_SEGMENT" if por_segmento else "STRATEGY",
        hover_data={"ranking": True, "cohortes": True, "tasa_over30_q50": ":.1%"},
        labels={
            "tasa_ncl_q50": "Tasa NCL esperada a MOB 12",
            "margen_por_cuenta_q50": "Margen por cuenta esperado a MOB 12",
            "STRATEGY": "Estrategia",
            "tasa_over30_q50": "Over30 esperada",
        },
    )
    for nivel, valor in umbrales.items():
        fig.add_vline(
            x=valor, line_dash="dot", line_color="gray", annotation_text=f"riesgo {nivel}"
        )
    fig.update_xaxes(tickformat=".1%")
    fig.update_layout(height=480, legend={"orientation": "h", "y": -0.2})
    return fig


def figura_cobertura(cob: pd.DataFrame, rango: dict[str, float]) -> go.Figure:
    """Cobertura de la banda 5–95 por indicador × familia, con el rango de la promoción."""
    cob = cob.assign(indicador=cob["indicador"].map(NOMBRE))
    fig = px.bar(
        cob,
        x="familia",
        y="cobertura",
        color="fuente",
        barmode="group",
        facet_col="indicador",
        color_discrete_map=COLORES,
        labels={"cobertura": "Cobertura", "familia": "", "fuente": ""},
    )
    fig.add_hrect(
        y0=rango.get("cobertura_min", 0.85),
        y1=rango.get("cobertura_max", 0.95),
        fillcolor="green",
        opacity=0.08,
        line_width=0,
    )
    fig.add_hline(y=0.90, line_dash="dot", line_color="gray")
    fig.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))
    fig.update_yaxes(tickformat=".0%", range=[0.7, 1.0])
    fig.update_layout(height=360, legend={"orientation": "h", "y": -0.2})
    return fig


def figura_pinball(pin: pd.DataFrame) -> go.Figure:
    """Mejora de la pinball q50 del MPDC contra cada baseline, por origen del backtest."""
    pin = pin.assign(indicador=pin["indicador"].map(NOMBRE), origen=pin["origen"].astype(str))
    fig = px.bar(
        pin,
        x="origen",
        y="mejora_pct",
        color="baseline",
        barmode="group",
        facet_col="indicador",
        labels={"mejora_pct": "Mejora de la pinball q50 (%)", "origen": "Origen", "baseline": ""},
    )
    fig.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))
    fig.update_xaxes(type="category")
    fig.update_layout(height=360, legend={"orientation": "h", "y": -0.25})
    return fig


st.set_page_config(page_title="MPDC · Riesgo × rentabilidad", layout="wide")
st.title("Riesgo × rentabilidad y calidad del MPDC")
corte_default = int(os.environ.get("FECHA_CORTE") or consultas.CORTE_DEFAULT)
corte = st.sidebar.number_input("Corte (AAAAMM)", value=corte_default, step=1, format="%d")
try:
    f, op = cargar(int(corte))
except consultas.DatosNoDisponibles as e:
    st.error(str(e))
    st.stop()
q = calidad(f)
st.caption(
    f"Corte {f.corte} · MPDC v{f.version_modelo} · entrenado hasta {q['modelo']['entrenado_hasta']}"
    f" · puntuado {f.creado}"
)

# Filtros del mapa y del ranking
por_segmento = st.sidebar.toggle("Estrategia × segmento", value=True)
familia = st.sidebar.selectbox(
    "Familia", [None, "Recalibration", "DARIA"], format_func=lambda v: v or "Todas"
)
cosechas = sorted({v for vs in op["cosechas"].values() for v in vs})
desde, hasta = st.sidebar.select_slider("Cosechas", cosechas, value=(cosechas[0], cosechas[-1]))
datos = mapa(f, por_segmento, familia, desde, hasta)

st.subheader("Mapa riesgo × rentabilidad a MOB 12")
st.caption(
    "Promedios de las cohortes ponderados por sus cuentas originadas. El margen ya descuenta la "
    "NCL; las líneas punteadas son los umbrales del nivel de riesgo del modelo."
)
if datos.empty:
    st.info("No hay cohortes con esos filtros.")
else:
    st.plotly_chart(figura_mapa(datos, q["umbrales"], por_segmento))

    st.subheader("Ranking de estrategias por margen esperado")
    porcentaje = st.column_config.NumberColumn(format="percent")
    columnas = [
        c
        for c in (
            "ranking",
            "STRATEGY",
            "STRATEGY_SEGMENT",
            "FAMILIA",
            "cohortes",
            "cuentas",
            "margen_por_cuenta_q05",
            "margen_por_cuenta_q50",
            "margen_por_cuenta_q95",
            "margen_por_cuenta_observado",
            "tasa_ncl_q50",
            "tasa_over30_q50",
        )
        if c in datos.columns
    ]
    st.dataframe(
        datos,
        hide_index=True,
        column_order=columnas,
        column_config={
            "tasa_ncl_q50": porcentaje,
            "tasa_over30_q50": porcentaje,
            **{c: st.column_config.NumberColumn(format="%.0f") for c in columnas if "margen" in c},
        },
    )

# Calidad del modelo
st.subheader("Calidad del modelo")
k = q["kpis"]
(m1, m2), (m3, m4) = st.columns(2), st.columns(2)
ayuda = "Backtest fuera de tiempo con 4 orígenes; rango entre los 3 indicadores."
m1.metric(
    "Mejora de la pinball q50 vs curva promedio",
    "{:.0f}–{:.0f}%".format(*k["mejora_vs_curva_pct"]),
    help=ayuda,
    border=True,
)
m2.metric(
    "Mejora vs árbol de regresión",
    "{:.0f}–{:.0f}%".format(*k["mejora_vs_arbol_pct"]),
    help=ayuda,
    border=True,
)
m3.metric(
    "Spearman del ranking", f"{k['spearman']:.3f}", help="Estrategia × segmento.", border=True
)
m4.metric(
    "MAPE de Over30 a 3 MOB (M4)",
    f"{k['mape_m4_pct']:.1f}%",
    help="Agregado por estrategia × cosecha × MOB; el KPI pide 15% o menos.",
    border=True,
)
st.markdown("**Cobertura de la banda 5–95** (zona verde: rango para ser champion; línea: 90%)")
st.plotly_chart(figura_cobertura(q["cobertura"], q["promocion"]))
st.caption(
    "Backtest con CQR: errores de 1 a 6 meses después de cada origen. Filas del corte: el mes que "
    "el modelo no vio, a 1 mes de lo entrenado."
)
st.markdown("**Mejora de la pinball q50 contra los baselines, por origen del backtest**")
st.plotly_chart(figura_pinball(q["pinball"]))
with st.expander("Métricas del backtest"):
    st.dataframe(q["resumen"], hide_index=True)
