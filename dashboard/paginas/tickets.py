"""E4 · Tickets: hallazgos K-01 del Agente de Soporte, bandeja local y feedback.

Misma forma que Documentos (E6): la página solo acomoda; la lógica vive en
`basecards.portal.soporte_vista`. Corre dentro del portal (`python -m basecards.portal`).

Variables: FECHA_CORTE, DIR_PREDICCIONES, DIR_CORTES, BANDEJA_TICKETS.
"""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from basecards.portal import sesion, soporte_vista, tema

ORDEN_PRIO = {"critica": 0, "alta": 1, "media": 2, "baja": 3, "info": 4}
TONO_PRIO = tema.TONO_SEVERIDAD
NOMBRE_PRIO = {
    "critica": "Crítica",
    "alta": "Alta",
    "media": "Media",
    "baja": "Baja",
    "info": "Info",
}
NOMBRE_ESTADO = {"abierto": "Abierto", "en_revision": "En revisión", "cerrado": "Cerrado"}
NOMBRE_FEEDBACK = {"util": "Útil", "no_util": "No útil"}


def _celda(valor: object) -> str:
    if isinstance(valor, str):
        return valor
    if valor is None or pd.isna(valor):
        return ""
    return str(valor)


def _indice_elegido(estado: object, predeterminado: int | None) -> int | None:
    filas = getattr(getattr(estado, "selection", None), "rows", None) or []
    if filas:
        return int(filas[0])
    return predeterminado


def _tono_estado(estado: str) -> str:
    return "menta" if estado == "cerrado" else "cielo"


@st.cache_data(ttl=60, show_spinner="Calculando hallazgos K-01…")
def cargar_hallazgos(corte: int):
    return soporte_vista.filas_hallazgos(soporte_vista.hallazgos_k01_detalle(corte))


usuario: sesion.Usuario | None = st.session_state.get("usuario")
st.html("<style>[data-testid='stMainBlockContainer']{max-width:1680px;}</style>")
st.title("Tickets")
st.caption(
    "Agente de Soporte (E3→E4): cohortes fuera de la curva esperada, diagnóstico determinista "
    "y bandeja local con feedback útil / no útil."
)

cortes = soporte_vista.cortes_disponibles() or list(
    filter(None, [st.session_state.get("corte"), int(os.environ.get("FECHA_CORTE") or 0), 202609])
)
preferido = int(st.session_state.get("corte") or os.environ.get("FECHA_CORTE") or 0)
if preferido and preferido not in cortes:
    cortes = [preferido, *cortes]
corte = int(
    st.selectbox(
        "Corte (AAAAMM)",
        cortes,
        index=cortes.index(preferido) if preferido in cortes else 0,
    )
)
st.session_state["corte"] = corte

try:
    tabla = cargar_hallazgos(corte)
except FileNotFoundError as e:
    st.info(str(e), icon=":material/hourglass_empty:")
    st.code(f"python -m basecards.modelo.puntuar --corte {corte}", language="bash")
    st.stop()
except ValueError as e:
    st.error(str(e), icon=":material/error:")
    st.stop()

sevs = tabla["severidad"].tolist() if not tabla.empty else []
st.html(
    tema.kpis(
        [
            tema.kpi("Hallazgos K-01", f"{len(tabla):,}", "cohortes fuera de intervalo"),
            tema.kpi(
                "Por severidad",
                soporte_vista.por_severidad(sevs) if sevs else "—",
                "críticos y altos piden revisión",
            ),
            tema.kpi(
                "Monto NCL en exceso",
                f"${float(tabla['monto_ncl'].sum()):,.0f}" if not tabla.empty else "$0",
                "suma de hallazgos K-01",
            ),
        ]
    )
)

tab_hallazgos, tab_tickets, tab_dictamen = st.tabs(
    ["Hallazgos K-01", "Mis tickets", "Dictamen del corte"]
)

with tab_hallazgos:
    st.subheader("Cohortes fuera de intervalo")
    if tabla.empty:
        st.success("Sin hallazgos K-01 en este corte.", icon=":material/check_circle:")
    else:
        vista = tabla.copy()
        vista["severidad"] = vista["severidad"].map(
            lambda s: soporte_vista.NOMBRE_SEVERIDAD.get(s, s)
        )
        evento_hallazgos = st.dataframe(
            vista,
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            key="bc-hallazgos",
            column_config={
                "hallazgo_id": st.column_config.TextColumn("Hallazgo", width=180),
                "regla": st.column_config.TextColumn("Regla", width=90),
                "severidad": st.column_config.TextColumn("Severidad", width=110),
                "descripcion": st.column_config.TextColumn("Descripción", width=520),
                "filas": st.column_config.NumberColumn("Filas", width=80),
                "monto_ncl": st.column_config.NumberColumn("Monto NCL", format="$%.0f", width=130),
                "vintage": st.column_config.TextColumn("Vintage", width=120),
                "strategy": st.column_config.TextColumn("Strategy", width=140),
                "mob": st.column_config.TextColumn("MOB", width=70),
                "indicador": st.column_config.TextColumn("Indicador", width=130),
            },
        )
        elegido = _indice_elegido(evento_hallazgos, None)
        if elegido is not None and 0 <= elegido < len(tabla):
            fila = tabla.iloc[elegido]
            descripcion = _celda(fila["descripcion"]) or "Sin descripción"
            st.html(
                '<div class="bc-card bc-lectura">'
                f'<p class="bc-ceja">{tema.texto(_celda(fila["hallazgo_id"]))}</p>'
                f'<p class="bc-issue-texto">{tema.texto(descripcion)}</p>'
                "</div>"
            )
    if st.button(
        "Generar / actualizar tickets",
        type="primary",
        icon=":material/confirmation_number:",
        help="Prioridad, confianza y diagnóstico RA-13; crea solo los tickets que faltan.",
    ):
        with st.spinner("Sincronizando bandeja…"):
            st.cache_data.clear()
            res = soporte_vista.sincronizar_tickets(corte)
        st.success(
            f"Hallazgos {res['hallazgos']}: {len(res['tickets_creados'])} nuevos, "
            f"{res['tickets_omitidos']} ya existían (total {res['tickets_totales']}).",
            icon=":material/check_circle:",
        )
        st.rerun()

with tab_tickets:
    st.subheader("Bandeja local")
    caja = soporte_vista.bandeja()
    tickets = sorted(
        caja.listar(corte=corte),
        key=lambda t: (ORDEN_PRIO.get(t.prioridad, 9), t.ticket_id),
    )
    if not tickets:
        st.info(
            "Aún no hay tickets de este corte. En **Hallazgos K-01** usa "
            "**Generar / actualizar tickets**.",
            icon=":material/info:",
        )
    else:
        evento_tickets = st.dataframe(
            soporte_vista.filas_tickets(tickets),
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            key="bc-tickets",
            column_config={
                "ticket_id": st.column_config.TextColumn("Clave", width=150),
                "prioridad": st.column_config.TextColumn("Prioridad", width=110),
                "estado": st.column_config.TextColumn("Estado", width=130),
                "regla": st.column_config.TextColumn("Regla", width=90),
                "titulo": st.column_config.TextColumn("Título", width=360),
                "confianza": st.column_config.NumberColumn("Confianza", format="%.3f", width=110),
                "causa": st.column_config.TextColumn("Causa probable", width=320),
                "solucion": st.column_config.TextColumn("Solución", width=320),
                "feedback": st.column_config.TextColumn("Feedback", width=110),
                "hallazgo_id": st.column_config.TextColumn("Hallazgo", width=180),
            },
        )
        indice = _indice_elegido(evento_tickets, 0)
        if indice is None or not 0 <= indice < len(tickets):
            indice = 0
        t = tickets[indice]
        st.html(
            tema.incidencia(
                t.ticket_id,
                t.titulo,
                [
                    (NOMBRE_PRIO.get(t.prioridad, t.prioridad), TONO_PRIO.get(t.prioridad, "gris")),
                    (NOMBRE_ESTADO.get(t.estado, t.estado), _tono_estado(t.estado)),
                ],
                [
                    ("Descripción", t.descripcion),
                    ("Causa probable", t.causa_probable or ""),
                    ("Solución sugerida", t.solucion_sugerida or ""),
                ],
                [
                    ("Prioridad", NOMBRE_PRIO.get(t.prioridad, t.prioridad)),
                    ("Estado", NOMBRE_ESTADO.get(t.estado, t.estado)),
                    ("Confianza", f"{t.confianza:.2f}"),
                    ("Regla", t.regla_id),
                    ("Hallazgo", t.hallazgo_id),
                    ("Feedback", NOMBRE_FEEDBACK.get(t.feedback or "", "—")),
                ],
            )
        )
        b1, b2, b3 = st.columns(3)
        if b1.button("Útil", key=f"util-{t.ticket_id}", icon=":material/thumb_up:"):
            caja.registrar_feedback(t.ticket_id, "util")
            st.rerun()
        if b2.button("No útil", key=f"no-{t.ticket_id}", icon=":material/thumb_down:"):
            caja.registrar_feedback(t.ticket_id, "no_util")
            st.rerun()
        if b3.button(
            "Cerrar ticket",
            key=f"cerrar-{t.ticket_id}",
            disabled=t.estado == "cerrado",
        ):
            caja.ticket_actualizar_campos(t.ticket_id, estado="cerrado")
            st.rerun()

with tab_dictamen:
    st.subheader("Dictamen apto / no apto")
    caja = soporte_vista.bandeja()
    actual = caja.obtener_dictamen(corte)
    if actual:
        tono = "rosa" if actual.dictamen == "no_apto" else "menta"
        st.html(tema.chips([(actual.dictamen, tono)]))
        st.write(actual.motivo)
        st.caption(f"Tickets abiertos al dictaminar: {actual.tickets_abiertos}")
    else:
        st.caption("Todavía no hay dictamen registrado para este corte.")

    motivo = st.text_input("Motivo", value=actual.motivo if actual else "")
    d1, d2 = st.columns(2)
    if d1.button("Marcar apto", type="primary"):
        try:
            caja.corte_dictaminar(corte, "apto", motivo=motivo or "sin críticos")
            st.success("Corte marcado como apto.")
            st.rerun()
        except Exception as ex:  # noqa: BLE001
            st.error(str(ex))
    if d2.button("Marcar no apto"):
        try:
            caja.corte_dictaminar(corte, "no_apto", motivo=motivo or "hallazgos críticos")
            st.success("Corte marcado como no apto.")
            st.rerun()
        except Exception as ex:  # noqa: BLE001
            st.error(str(ex))
            st.caption("`no_apto` requiere al menos un ticket crítico abierto.")
