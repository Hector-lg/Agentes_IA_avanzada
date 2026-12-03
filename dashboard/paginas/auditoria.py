"""E7 · Auditoría: revisión humana de lo que proponen los agentes y bitácora con cadena de hashes.

Corre dentro del portal. Las aprobaciones y la bitácora salen de la API con el token del
usuario (`basecards.portal.auditoria`); la API vuelve a validar el rol. Cada lectura queda en
la bitácora, así que la página guarda lo que leyó en la sesión y solo vuelve a pedirlo con
**Actualizar**, al buscar o después de decidir.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from basecards.portal import auditoria, copiloto, sesion, tema
from basecards.portal.cliente import SesionExpirada, SinPermiso

usuario: sesion.Usuario = st.session_state["usuario"]
backend = auditoria.backend_para(usuario, st.session_state)
ve_bitacora = auditoria.ve_bitacora(usuario) or backend.ejemplo


def llamar(funcion, *args, **kwargs):
    """Muestra el motivo y detiene la página si la acción no se pudo hacer."""
    try:
        return funcion(*args, **kwargs)
    except SesionExpirada:
        st.warning(
            "Tu sesión expiró. Da clic en **Salir** y entra otra vez.", icon=":material/lock_clock:"
        )
    except SinPermiso as exc:
        st.error(f"Tu rol no alcanza para esta acción: {exc}", icon=":material/block:")
    except auditoria.ErrorAuditoria as exc:
        st.error(str(exc), icon=":material/error:")
    st.stop()


def leido(clave: str, funcion, *args, **kwargs) -> Any:
    """Lo que la página ya leyó en esta sesión; lo pide a la API solo la primera vez."""
    clave = f"e7_{clave}"
    if clave not in st.session_state:
        st.session_state[clave] = llamar(funcion, *args, **kwargs)
    return st.session_state[clave]


def olvidar(*claves: str) -> None:
    for clave in claves:
        st.session_state.pop(f"e7_{clave}", None)


def encabezado_aprobacion(fila: dict[str, Any]) -> str:
    nombre, tono = auditoria.ESTADOS.get(fila["estado"], (fila["estado"], "gris"))
    agente = auditoria.NOMBRE_AGENTE.get(fila["agente"], fila["agente"])
    quien = (
        f"Pide {fila.get('solicitante') or 'alguien'} · {auditoria.fecha_corta(fila['creado_en'])}"
    )
    return (
        '<div class="bc-fila"><span>'
        f"{tema.insignia(agente, 'cielo')} {tema.insignia('Rol: ' + fila['rol_requerido'], 'gris')}"
        f"</span>{tema.insignia(nombre, tono)}</div>"
        f"<p class='bc-nota'>{tema.texto(quien)}</p>"
    )


def borrador(detalle: dict[str, Any]) -> None:
    payload = detalle.get("payload") or {}
    datos = payload.get("borrador") if isinstance(payload.get("borrador"), dict) else {}
    if payload.get("motivo"):
        st.markdown(f"**Motivo de la revisión:** {payload['motivo']}")
    if not datos:
        st.caption("El agente no dejó un borrador válido.")
        return
    chips = []
    if datos.get("nivel_riesgo"):
        nivel = str(datos["nivel_riesgo"])
        chips.append((f"Riesgo {nivel}", copiloto.TONOS_RIESGO.get(nivel, "gris")))
    if datos.get("accion_sugerida"):
        accion = str(datos["accion_sugerida"])
        chips.append((f"Acción: {accion}", copiloto.TONOS_ACCION.get(accion, "gris")))
    if isinstance(datos.get("confianza"), int | float):
        chips.append((f"Confianza {datos['confianza']:.2f}", "gris"))
    st.html(tema.chips(chips))
    if datos.get("borrador_memo"):
        st.text(str(datos["borrador_memo"]))
    vista = copiloto.vista_salida(datos)
    if vista["hay_evidencia"]:
        st.dataframe(pd.DataFrame(vista["evidencia"]), hide_index=True)


def decidir(fila: dict[str, Any]) -> None:
    if not auditoria.puede_resolver(usuario, fila):
        st.caption(f"Solo el rol {fila['rol_requerido']} decide esta aprobación.")
        return
    with st.form(key=f"e7_decidir_{fila['id']}", border=False):
        comentario = st.text_area(
            "Comentario",
            placeholder="Obligatorio para rechazar",
            height=68,
            key=f"e7_coment_{fila['id']}",
        )
        izq, der, _ = st.columns([1, 1, 3])
        aprobar = izq.form_submit_button("Aprobar", type="primary", width="stretch")
        rechazar = der.form_submit_button("Rechazar", width="stretch")
    if aprobar or rechazar:
        decision = "aprobar" if aprobar else "rechazar"
        error = auditoria.error_de_decision(decision, comentario)
        if error:
            st.warning(error, icon=":material/edit_note:")
            return
        llamar(backend.resolver, fila["id"], decision, comentario)
        st.session_state["e7_aviso"] = (
            f"{'Aprobaste' if aprobar else 'Rechazaste'} la propuesta de "
            f"{auditoria.NOMBRE_AGENTE.get(fila['agente'], fila['agente'])}."
        )
        olvidar("pendientes", "resueltas", "detalles", "bitacora", "verificacion")
        st.rerun()


def por_aprobar(pendientes: list[dict[str, Any]], buscada: str | None) -> None:
    """`buscada`: la aprobación que se abrió desde otra página (`?aprobacion=<id>`); va primero."""
    if not pendientes:
        st.info("No hay propuestas esperando revisión.", icon=":material/task_alt:")
        return
    detalles: dict[str, Any] = leido("detalles", dict)
    pendientes = sorted(pendientes, key=lambda f: f["id"] != buscada)
    for fila in pendientes:
        with st.container(border=True, key=f"bc-aprobacion-{fila['id']}"):
            st.html(encabezado_aprobacion(fila))
            st.markdown(f"**{auditoria.titulo_resumen(fila.get('resumen'))}**")
            with st.expander("Ver borrador y evidencia", expanded=fila["id"] == buscada):
                if fila["id"] not in detalles:
                    detalles[fila["id"]] = llamar(backend.aprobacion, fila["id"])
                borrador(detalles[fila["id"]])
            decidir(fila)


def resueltas(filas: list[dict[str, Any]]) -> None:
    if not filas:
        st.caption("Todavía no hay propuestas resueltas.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Fecha": auditoria.fecha_corta(f["creado_en"]),
                    "Agente": auditoria.NOMBRE_AGENTE.get(f["agente"], f["agente"]),
                    "Estado": auditoria.ESTADOS.get(f["estado"], (f["estado"],))[0],
                    "Pidió": f.get("solicitante") or "",
                    "Resumen": auditoria.titulo_resumen(f.get("resumen")),
                }
                for f in filas
            ]
        ),
        hide_index=True,
    )


def bitacora() -> None:
    with st.form("e7_filtros"):
        a, b, c = st.columns([2, 2, 1])
        quien = a.text_input("Usuario", key="e7_f_usuario")
        agente = b.text_input("Agente", key="e7_f_agente", placeholder="copiloto, soporte…")
        limite = c.selectbox("Filas", [25, 50, 100, 200], index=1, key="e7_f_limite")
        buscar = st.form_submit_button("Buscar", icon=":material/search:")
    if buscar:
        olvidar("bitacora")
        st.session_state["e7_paginas"] = [None]
    paginas: list[int | None] = st.session_state.setdefault("e7_paginas", [None])
    pagina = leido(
        "bitacora",
        backend.bitacora,
        limite=limite,
        usuario=quien,
        agente=agente,
        desde_id=paginas[-1],
    )
    st.dataframe(auditoria.tabla_bitacora(pagina["filas"]), hide_index=True)
    atras, adelante, _ = st.columns([1, 1, 3])
    if len(paginas) > 1 and atras.button("Más recientes", icon=":material/arrow_upward:"):
        paginas.pop()
        olvidar("bitacora")
        st.rerun()
    if pagina.get("siguiente_id") and adelante.button(
        "Más antiguas", icon=":material/arrow_downward:"
    ):
        paginas.append(pagina["siguiente_id"])
        olvidar("bitacora")
        st.rerun()
    if auditoria.puede_exportar(usuario) or backend.ejemplo:
        if st.button("Preparar exportación (JSONL)", icon=":material/download:"):
            st.session_state["e7_export"] = llamar(backend.exportar)
        if "e7_export" in st.session_state:
            st.download_button(
                "Descargar bitácora",
                st.session_state["e7_export"],
                file_name="bitacora_basecards.jsonl",
                mime="application/x-ndjson",
            )
    st.caption(
        "Cada fila guarda el SHA-256 de la anterior: si alguien cambia una, la cadena deja de "
        "cerrar. Leer la bitácora también queda registrado."
    )


st.title("Auditoría")
st.caption(
    "Revisión humana de lo que proponen los agentes (E7) y bitácora append-only con cadena "
    "de hashes."
)
cabecera, accion = st.columns([4, 1], vertical_alignment="center")
if backend.ejemplo:
    cabecera.html(tema.chips([("Datos de ejemplo · modo local", "durazno")]))
if accion.button("Actualizar", icon=":material/refresh:", width="stretch"):
    olvidar("pendientes", "resueltas", "detalles", "bitacora", "verificacion")
if "e7_aviso" in st.session_state:
    st.success(st.session_state.pop("e7_aviso"), icon=":material/check_circle:")

pendientes = leido("pendientes", backend.aprobaciones, "pendiente")
hechas = leido("resueltas", backend.aprobaciones, "") or []
hechas = [f for f in hechas if f["estado"] != "pendiente"]
mias = sum(auditoria.puede_resolver(usuario, f) for f in pendientes)
tarjetas = [
    tema.kpi(
        "Por aprobar",
        str(len(pendientes)),
        f"{mias} las decide tu rol" if mias else "Solo lectura para tu rol",
    ),
    tema.kpi(
        "Resueltas",
        str(len(hechas)),
        f"{sum(f['estado'] == 'aprobada' for f in hechas)} aprobadas · "
        f"{sum(f['estado'] == 'rechazada' for f in hechas)} rechazadas",
    ),
]
if ve_bitacora:
    verificacion = leido("verificacion", backend.verificar)
    rota = verificacion.get("fila_rota") or {}
    tarjetas.append(
        tema.kpi(
            "Cadena de hashes",
            "Íntegra" if verificacion["integra"] else "Rota",
            f"{verificacion['filas_revisadas']:,} filas revisadas"
            if verificacion["integra"]
            else f"Se rompe en la fila {rota.get('id')}: {rota.get('motivo')}",
        )
    )
st.html(tema.kpis(tarjetas))

nombres = ["Por aprobar", "Resueltas", *(["Bitácora"] if ve_bitacora else [])]
pestanas = st.tabs(nombres)
buscada = st.query_params.get("aprobacion")
if buscada:
    hecha = next((f for f in hechas if f["id"] == buscada), None)
    if any(f["id"] == buscada for f in pendientes):
        st.info(f"Abriste la propuesta {buscada}; va primero en la lista.", icon=":material/link:")
    elif hecha:
        estado_hecha = auditoria.ESTADOS.get(hecha["estado"], (hecha["estado"],))[0].lower()
        st.info(f"La propuesta {buscada} ya está {estado_hecha}.", icon=":material/task_alt:")
    else:
        st.warning(
            f"No encontré la propuesta {buscada}: no existe o no le corresponde a tu rol.",
            icon=":material/search_off:",
        )
with pestanas[0]:
    por_aprobar(pendientes, buscada)
with pestanas[1]:
    resueltas(hechas)
if ve_bitacora:
    with pestanas[2]:
        if backend.ejemplo and not auditoria.ve_bitacora(usuario):
            st.caption("En el servidor, la bitácora solo la ven los roles auditor y admin.")
        bitacora()
