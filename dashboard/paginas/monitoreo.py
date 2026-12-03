"""Monitoreo del modelo de IA: uso, tiempos de respuesta y errores del LLM, para líderes y admin.

Corre dentro del portal. Los cálculos viven en `basecards.portal.monitoreo`; los datos son las
llamadas que la API guarda en el archivo local de métricas (`METRICAS_LLM`).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import plotly.express as px
import streamlit as st

from basecards.portal import monitoreo, sesion, tema

COLORES = ["#003746", "#008294", "#7FB8C4", "#F28C38", "#B0102F"]

st.title("Monitoreo del modelo de IA")
st.caption(
    "Cuántas peticiones atiende el modelo de lenguaje de la plataforma, cuánto texto procesa y "
    "qué tan rápido responde, por agente y por modelo."
)

filtro, agrupa, accion = st.columns([2, 2, 1], vertical_alignment="bottom")
periodo = filtro.selectbox("Periodo", list(monitoreo.PERIODOS), index=1, key="mon_periodo")
por_hora = (
    agrupa.segmented_control(
        "Agrupar",
        ["Por hora", "Por día"],
        default="Por hora" if monitoreo.PERIODOS[periodo] == 1 else "Por día",
        key=f"mon_agrupa_{periodo}",
    )
    == "Por hora"
)
accion.button("Actualizar", icon=":material/refresh:", width="stretch")

ahora = datetime.now(UTC)
datos = monitoreo.cargar(periodo, ahora)
es_ejemplo = datos.empty and sesion.sin_login()
if es_ejemplo:
    desde = monitoreo.desde_periodo(periodo, ahora)
    filas = [
        f for f in monitoreo.ejemplo(ahora) if desde is None or f["fecha"] >= desde.isoformat()
    ]
    datos = monitoreo.tabla(filas)
    st.html(tema.chips([("Datos de ejemplo · modo local", "durazno")]))

if datos.empty:
    st.info(
        "Todavía no hay peticiones al modelo en este periodo. Aparecen aquí en cuanto alguien usa "
        "el copiloto, los documentos o los tickets.",
        icon=":material/monitoring:",
    )
    st.stop()

ind = monitoreo.indicadores(datos)
# Los cinco indicadores en una sola fila (el grid del tema parte en 230 px y dejaría uno solo abajo).
st.html(
    tema.kpis(
        [
            tema.kpi(
                "Peticiones",
                monitoreo.miles(ind["llamadas"]),
                f"{monitoreo.miles(ind['errores'])} con error",
            ),
            tema.kpi(
                "Tokens procesados",
                monitoreo.miles(ind["tokens_total"]),
                f"{monitoreo.miles(ind['tokens_entrada'])} de entrada · "
                f"{monitoreo.miles(ind['tokens_salida'])} de salida",
            ),
            tema.kpi(
                "Tiempo de respuesta típico",
                monitoreo.segundos(ind["p50_s"]),
                "La mitad de las peticiones responde en menos (p50)",
            ),
            tema.kpi(
                "Tiempo de respuesta alto",
                monitoreo.segundos(ind["p95_s"]),
                "95 de cada 100 peticiones responden en menos (p95)",
            ),
            tema.kpi(
                "Tasa de error",
                monitoreo.porcentaje(ind["tasa_error"]),
                "Peticiones que no obtuvieron respuesta",
            ),
        ]
    ).replace('class="bc-kpis"', 'class="bc-kpis" style="grid-template-columns: repeat(5, 1fr)"')
)

unidad = "hora" if por_hora else "día"
EJE_X = "%d/%m %H:%M" if por_hora else "%d/%m"
st.subheader(f"Actividad por {unidad}")
barras = monitoreo.llamadas_por_agente(datos, por_hora)
fig = px.bar(
    barras,
    x="Intervalo",
    y="Llamadas",
    color="Agente",
    barmode="group",
    text_auto=True,
    color_discrete_sequence=COLORES,
    labels={"Intervalo": "", "Llamadas": "Peticiones"},
)
fig.update_traces(textposition="outside", cliponaxis=False)
fig.update_layout(height=340, legend={"orientation": "h", "y": -0.2, "title": ""}, bargap=0.2)
fig.update_xaxes(tickformat=EJE_X)
st.plotly_chart(fig, key="mon_barras")

serie = monitoreo.por_tiempo(datos, por_hora)
izq, der = st.columns(2)
tiempos = serie[["Tiempo típico (s)", "Tiempo p95 (s)"]].reset_index()
fig_t = px.line(
    tiempos.melt(id_vars=serie.index.name, var_name="Medida", value_name="Segundos"),
    x=serie.index.name,
    y="Segundos",
    color="Medida",
    markers=not por_hora,
    color_discrete_sequence=COLORES,
    title="Tiempo de respuesta",
)
fig_t.update_layout(height=300, legend={"orientation": "h", "y": -0.25, "title": ""})
fig_t.update_xaxes(title="", tickformat=EJE_X)
izq.plotly_chart(fig_t, key="mon_tiempos")
tokens = serie[["Tokens de entrada", "Tokens de salida"]].reset_index()
fig_k = px.bar(
    tokens.melt(id_vars=serie.index.name, var_name="Tipo", value_name="Tokens"),
    x=serie.index.name,
    y="Tokens",
    color="Tipo",
    color_discrete_sequence=COLORES[:2],
    title="Tokens procesados",
)
fig_k.update_layout(height=300, legend={"orientation": "h", "y": -0.25, "title": ""})
fig_k.update_xaxes(title="", tickformat=EJE_X)
der.plotly_chart(fig_k, key="mon_tokens")

FORMATO = {
    "Llamadas": st.column_config.NumberColumn("Peticiones", format="localized"),
    "Tokens de entrada": st.column_config.NumberColumn(format="localized"),
    "Tokens de salida": st.column_config.NumberColumn(format="localized"),
    "Participación en tokens": st.column_config.ProgressColumn(
        format="percent", min_value=0.0, max_value=1.0
    ),
    "Tiempo típico (s)": st.column_config.NumberColumn(format="%.1f"),
    "Tiempo p95 (s)": st.column_config.NumberColumn(format="%.1f"),
    "Errores": st.column_config.NumberColumn(format="localized"),
}

st.subheader("Por agente")
st.dataframe(monitoreo.desglose(datos, "agente"), hide_index=True, column_config=FORMATO)
st.subheader("Por modelo")
st.dataframe(monitoreo.desglose(datos, "modelo"), hide_index=True, column_config=FORMATO)

with st.expander(f"Detalle por {unidad}"):
    detalle = serie.reset_index()
    detalle[serie.index.name] = detalle[serie.index.name].dt.strftime(
        "%Y-%m-%d %H:00" if por_hora else "%Y-%m-%d"
    )
    st.dataframe(detalle, hide_index=True, column_config=FORMATO)

errores = datos[datos["error"]]
if not errores.empty:
    with st.expander(f"Peticiones con error ({len(errores)})"):
        st.dataframe(
            pd.DataFrame(
                {
                    "Fecha": errores["fecha"].dt.strftime("%Y-%m-%d %H:%M"),
                    "Agente": errores["agente"],
                    "Modelo": errores["modelo"],
                    "Duración (s)": errores["duracion_s"].round(1),
                }
            ).iloc[::-1],
            hide_index=True,
        )

st.caption(
    "Horas del centro de México. El tiempo de respuesta incluye la espera en la fila cuando el "
    "modelo está ocupado con otras peticiones."
)
