"""E4 · Tickets: hallazgos K-01 del Agente de Soporte, bandeja local y feedback.

Misma forma que Documentos (E6): la página solo acomoda; la lógica vive en
`basecards.portal.soporte_vista`. Corre dentro del portal (`python -m basecards.portal`).

Variables: FECHA_CORTE, DIR_PREDICCIONES, DIR_CORTES, BANDEJA_TICKETS.
"""

from __future__ import annotations

import os

import streamlit as st

from basecards.portal import sesion, soporte_vista, tema

ORDEN_PRIO = {"critica": 0, "alta": 1, "media": 2, "baja": 3, "info": 4}
TONO_PRIO = tema.TONO_SEVERIDAD


@st.cache_data(ttl=60, show_spinner="Calculando hallazgos K-01…")
def cargar_hallazgos(corte: int):
    return soporte_vista.filas_hallazgos(soporte_vista.hallazgos_k01_detalle(corte))


usuario: sesion.Usuario | None = st.session_state.get("usuario")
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
        st.dataframe(
            vista,
            hide_index=True,
            width="stretch",
            column_config={
                "monto_ncl": st.column_config.NumberColumn("Monto NCL", format="$%.0f"),
                "descripcion": st.column_config.TextColumn("Descripción", width="large"),
            },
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
        st.dataframe(
            soporte_vista.filas_tickets(tickets),
            hide_index=True,
            width="stretch",
            column_config={
                "causa": st.column_config.TextColumn("Causa probable", width="medium"),
                "solucion": st.column_config.TextColumn("Solución", width="medium"),
            },
        )
        st.markdown("#### Detalle y feedback")
        for t in tickets:
            chips = [
                (t.prioridad, TONO_PRIO.get(t.prioridad, "gris")),
                (t.estado, "cielo" if t.estado != "cerrado" else "gris"),
            ]
            if t.feedback:
                chips.append((t.feedback, "menta" if t.feedback == "util" else "rosa"))
            with st.expander(f"{t.ticket_id} · {t.titulo}", expanded=t.prioridad in {"critica", "alta"}):
                st.html(tema.chips(chips))
                st.write(t.descripcion)
                if t.causa_probable:
                    st.markdown(f"**Causa probable:** {t.causa_probable}")
                if t.solucion_sugerida:
                    st.markdown(f"**Solución sugerida:** {t.solucion_sugerida}")
                st.caption(f"Confianza {t.confianza:.2f} · hallazgo `{t.hallazgo_id}`")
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
