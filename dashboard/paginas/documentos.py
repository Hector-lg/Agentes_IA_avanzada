"""E6 · Documentos: generar una presentación con una skill, revisarla y aprobar su publicación.

El agente de presentaciones calcula las métricas con el DSL de la skill (DuckDB), redacta con
marcadores, ensambla el .pptx o el reporte Word y verifica cada cifra (0 discrepancias) antes de pedir la
aprobación. Aquí el analista ve el reporte de verificación y las miniaturas, descarga el
archivo y decide: aprobar (se publica), pedir ajustes o rechazar.

Con login habla con la API (`basecards.portal.presentaciones.BackendAPI`); en modo local corre
el servicio dentro del portal.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from basecards.portal import estado, sesion, tema
from basecards.portal import presentaciones as pres
from basecards.portal.cliente import SesionExpirada, SinPermiso
from basecards.portal.presentaciones import (
    DECISIONES,
    DEFAULTS,
    ESTADOS,
    ErrorPresentaciones,
    etiqueta,
    filas_verificacion,
    puede_decidir,
)

usuario: sesion.Usuario = st.session_state["usuario"]
# La portada lleva el nombre de quien entró; en modo local no hay persona real.
presentador = None if sesion.sin_login() else usuario.nombre
backend = pres.backend_para(usuario)


def llamar(funcion, *args, **kwargs):
    """Muestra el motivo y detiene la página si la acción no se pudo hacer."""
    try:
        return funcion(*args, **kwargs)
    except SesionExpirada:
        st.warning(
            "Tu sesión expiró. Da clic en **Salir** y entra otra vez; el trabajo sigue en el "
            "servidor.",
            icon=":material/lock_clock:",
        )
    except SinPermiso as exc:
        st.error(f"Tu rol no alcanza para esta acción: {exc}", icon=":material/block:")
    except ErrorPresentaciones as exc:
        st.error(str(exc), icon=":material/error:")
    except Exception as exc:  # noqa: BLE001 - la API caída no tumba el portal
        st.error(f"La API de presentaciones no respondió: {exc}", icon=":material/cloud_off:")
    st.stop()


st.title("Documentos")
st.caption(
    "Presentaciones del agente E6: métricas por DSL en DuckDB, narrativa con marcadores y "
    "verificación de cifras antes de publicar."
)

# --- Generar -----------------------------------------------------------------------------
skills = llamar(backend.skills)
if "analista" in usuario.roles:
    versiones = {s["nombre"]: pres.nombre_skill(s) for s in skills}
    cortes = [str(c) for c in estado.cortes_disponibles()] or ["202609"]
    tab_generar, tab_pedir = st.tabs(["Generar documento", "Pedir una skill nueva"])
    with tab_generar:
        skill = st.selectbox("Skill", list(versiones), format_func=versiones.get)
        with st.form("generar", border=True):
            columnas = st.columns(2)
            corte = columnas[0].selectbox("Corte", cortes)
            defecto = DEFAULTS.get(skill or "", {"cohorte": "todas", "mob_min": 0, "mob_max": 12})
            cohorte = columnas[1].text_input(
                "Cohorte (AAAAMM o todas)", value=defecto["cohorte"], max_chars=6
            )
            mob = st.slider(
                "Meses en libros (MOB)", 0, 32, (defecto["mob_min"], defecto["mob_max"])
            )
            redaccion = st.radio(
                "Redacción",
                ["llm", "plantilla"],
                format_func={
                    "llm": "LLM local de la plataforma",
                    "plantilla": "Texto de prueba (sin LLM)",
                }.get,
                horizontal=True,
                # En modo local se abre con el texto de prueba para no llamar al LLM sin querer.
                index=1 if sesion.sin_login() else 0,
                help="El texto de prueba sirve para revisar el flujo sin Ollama; no es un análisis.",
            )
            if st.form_submit_button("Generar", type="primary", icon=":material/slideshow:"):
                creado = llamar(
                    backend.crear,
                    {
                        "skill": skill,
                        "cohorte": cohorte.strip(),
                        "corte": corte,
                        "mob_min": mob[0],
                        "mob_max": mob[1],
                        "redaccion": redaccion,
                        "presentado_por": presentador,
                    },
                )
                st.session_state["trabajo"] = creado["id"]
                st.toast("Presentación en proceso.", icon=":material/hourglass_top:")
    with tab_pedir:
        st.caption(
            "Parte de una skill aprobada. Un líder de riesgo revisa el borrador y el documento "
            "de ejemplo antes de aprobarla; después se genera tu documento."
        )
        with st.form("pedir_skill", border=False):
            base = st.selectbox("Basada en", list(versiones), format_func=versiones.get)
            nueva = st.text_input("Nombre de la skill", placeholder="ej. reporte-riesgo-trimestral")
            formato = st.radio(
                "Formato",
                ["pptx", "docx"],
                format_func={"pptx": "Presentación", "docx": "Reporte Word"}.get,
                horizontal=True,
            )
            motivo = st.text_area("Para qué la necesitas", max_chars=1000)
            if st.form_submit_button("Pedir aprobación", icon=":material/add_task:"):
                defecto_base = DEFAULTS.get(
                    base or "", {"cohorte": "todas", "mob_min": 0, "mob_max": 12}
                )
                pedido = llamar(
                    backend.solicitar_skill,
                    {
                        "base": base,
                        "nombre": nueva.strip().lower().replace(" ", "-"),
                        "motivo": motivo.strip(),
                        "formato": formato,
                        "corte": cortes[0],
                        "redaccion": "plantilla" if sesion.sin_login() else "llm",
                        "presentado_por": presentador,
                        **defecto_base,
                    },
                )
                st.session_state["trabajo"] = pedido["id"]
                st.toast("Skill enviada a aprobación.", icon=":material/add_task:")

# --- Trabajos ----------------------------------------------------------------------------
st.divider()
st.subheader("Tus trabajos")
trabajos = llamar(backend.listar)
if not trabajos:
    st.info("Todavía no hay presentaciones. Genera la primera arriba.", icon=":material/info:")
    st.stop()

ids = [t["id"] for t in trabajos]
elegido = st.session_state.get("trabajo")
indice = ids.index(elegido) if elegido in ids else 0
por_id = {t["id"]: t for t in trabajos}
seleccion = st.selectbox(
    "Trabajo",
    ids,
    index=indice,
    format_func=lambda i: etiqueta(por_id[i]),
    # La clave cambia con los estados para que la etiqueta no quede vieja tras el refresco.
    key="selector-" + "".join(t["estado"][:2] for t in trabajos),
)
st.session_state["trabajo"] = seleccion
trabajo = llamar(backend.obtener, seleccion)

# El detalle va en su propio recuadro: se distingue del formulario de arriba.
with st.container(border=True):
    nombre_estado, tono = ESTADOS.get(trabajo["estado"], (trabajo["estado"], "gris"))
    chips = [(nombre_estado, tono), (f"Skill {trabajo['skill']}", "gris")]
    if trabajo["redaccion"] == "plantilla":
        chips.append(("Texto de prueba", "durazno"))
    st.html(tema.chips(chips))

    if trabajo["estado"] == "en_proceso":

        @st.fragment(run_every="2s")
        def esperar() -> None:
            """Barra con la etapa del grafo; vuelve a pintar la página al salir de "en proceso"."""
            actual = llamar(backend.obtener, trabajo["id"])
            if actual["estado"] != "en_proceso":
                st.rerun()
            avance = min(max(float(actual.get("avance") or 0.0), 0.02), 0.98)
            st.progress(avance, text=f"{actual.get('paso') or 'Iniciando el agente'}…")
            st.caption(
                "El agente calcula, grafica, redacta y verifica. Con el LLM tarda unos minutos; "
                "la página se actualiza sola."
            )

        esperar()
        st.stop()

    if trabajo["estado"] == "error":
        error = trabajo.get("error") or {}
        st.error(
            f"**{error.get('codigo', 'E-GRA-001')}** en `{error.get('origen', 'grafo')}`: "
            f"{error.get('mensaje', 'el flujo se detuvo')}",
            icon=":material/error:",
        )

    # --- Verificación ------------------------------------------------------------------------
    verificacion = trabajo.get("verificacion")
    if verificacion:
        discrepancias = int(verificacion.get("discrepancias", 0) or 0)
        st.html(
            tema.kpis(
                [
                    tema.kpi(
                        "Verificación de cifras",
                        "0 discrepancias"
                        if discrepancias == 0
                        else f"{discrepancias} discrepancias",
                        "RB-06: cada número del deck contra el cálculo",
                    ),
                    tema.kpi(
                        "Cifras revisadas",
                        str(verificacion.get("cifras_encontradas", "—")),
                        f"esperadas {verificacion.get('cifras_esperadas', '—')}",
                    ),
                    tema.kpi(
                        "Miniaturas", str(trabajo.get("miniaturas", 0)), "una por diapositiva"
                    ),
                ]
            )
        )
        filas = filas_verificacion(verificacion)
        if filas:
            st.dataframe(pd.DataFrame(filas), hide_index=True)

    # --- Archivo y miniaturas ----------------------------------------------------------------
    if trabajo.get("archivo_pptx"):
        sufijo = pres.extension(trabajo["archivo_pptx"])
        columnas = st.columns(2)
        columnas[0].download_button(
            f"Descargar {sufijo}" + ("" if trabajo["publicado"] else " (borrador)"),
            data=llamar(backend.archivo, trabajo["id"], "pptx"),
            file_name=trabajo["archivo_pptx"],
            mime=pres.MIME[sufijo],
            icon=":material/download:",
        )
        if trabajo.get("tiene_pdf"):
            columnas[1].download_button(
                "Descargar .pdf",
                data=llamar(backend.archivo, trabajo["id"], "pdf"),
                file_name=trabajo["archivo_pptx"].removesuffix(sufijo) + ".pdf",
                mime="application/pdf",
                icon=":material/picture_as_pdf:",
            )
        elif trabajo["publicado"]:
            columnas[1].caption("Sin PDF: la conversión necesita el sandbox con LibreOffice.")

    if trabajo.get("miniaturas"):
        # Abierto solo cuando el analista las necesita para decidir; en un trabajo ya
        # terminado quedan recogidas para no llenar la pantalla.
        with st.expander(
            f"Miniaturas ({trabajo['miniaturas']})",
            expanded=trabajo["estado"] == "aprobacion_publicacion",
        ):
            rejilla = st.columns(3)
            for n in range(int(trabajo["miniaturas"])):
                rejilla[n % 3].image(
                    llamar(backend.miniatura, trabajo["id"], n), caption=f"Página {n + 1}"
                )
    elif trabajo["estado"] == "aprobacion_publicacion":
        st.caption(
            "Sin miniaturas: se generan en el sandbox (LibreOffice y pdftoppm). Descarga el "
            "borrador para revisarlo."
        )

    # --- Skill propuesta (S-09: la aprueba lider_riesgo) ---------------------------------------
    pendiente = trabajo.get("pendiente") or {}
    if trabajo["estado"] == "aprobacion_skill":
        st.subheader("Skill propuesta")
        base_pedida = (pendiente.get("diff") or {}).get("base")
        st.markdown(
            f"**{pendiente.get('skill')}** {pendiente.get('version_propuesta') or ''}, skill nueva "
            f"basada en **{base_pedida}**"
            if base_pedida
            else f"**{pendiente.get('skill')}** {pendiente.get('version_actual') or '—'} → "
            f"**{pendiente.get('version_propuesta') or '—'}** (cambio {pendiente.get('cambio') or '—'})"
        )
        st.caption(
            f"Motivo: {pendiente.get('motivo') or '—'} · Vence: "
            f"{str(pendiente.get('vence_en') or '—')[:16].replace('T', ' ')} UTC"
        )
        if not puede_decidir(trabajo, usuario):
            st.info(
                "Pediste esta skill. Un líder de riesgo revisa el borrador y el documento de "
                "ejemplo; si la aprueba, tu documento se genera solo."
                if base_pedida
                else "El paquete trae campos o categorías que la skill no conocía. Un líder de "
                "riesgo revisa el diff y el deck de ejemplo; si la aprueba, la presentación sigue sola.",
                icon=":material/gavel:",
            )
        deck = pendiente.get("deck_ejemplo") or {}
        cifras = deck.get("cifras_clave") or pendiente.get("cifras_clave") or {}
        if cifras:
            st.dataframe(
                pd.DataFrame({"Marcador": list(cifras), "Valor": list(cifras.values())}),
                hide_index=True,
            )
        discrepancias = (deck.get("verificacion") or {}).get("discrepancias")
        if deck.get("archivo"):
            st.download_button(
                f"Descargar deck de ejemplo ({discrepancias} discrepancias)",
                data=llamar(backend.archivo, trabajo["id"], "ejemplo"),
                file_name=deck["archivo"],
                mime=pres.MIME[pres.extension(deck["archivo"])],
                icon=":material/download:",
            )
        for archivo, texto in ((pendiente.get("diff") or {}).get("archivos") or {}).items():
            with st.expander(f"Diff de {archivo}"):
                st.code(texto, language="diff")

    if trabajo.get("promocion"):
        promocion = trabajo["promocion"]
        st.success(
            f"Skill aprobada: {promocion.get('etiqueta')} por {promocion.get('aprobador')}.",
            icon=":material/verified:",
        )

    # --- Decisión ----------------------------------------------------------------------------
    if puede_decidir(trabajo, usuario):
        st.subheader("Tu decisión")
        st.write(
            "Aprobar mueve la skill a aprobadas/, sube su versión y la etiqueta; después sigue la "
            "presentación. Pedir cambios o rechazar la deja como borrador."
            if trabajo["estado"] == "aprobacion_skill"
            else "Aprobar publica el archivo verificado. Pedir ajustes o rechazar lo deja como "
            "borrador."
        )
        comentarios = st.text_area(
            "Comentarios", max_chars=2000, key=f"comentarios-{trabajo['id']}"
        )
        botones = st.columns(3)
        for columna, (clave, texto) in zip(botones, DECISIONES.items(), strict=True):
            if columna.button(
                texto, type="primary" if clave == "aprobar" else "secondary", key=f"d-{clave}"
            ):
                llamar(backend.decidir, trabajo["id"], clave, comentarios or None)
                st.toast(f"Decisión registrada: {texto}.", icon=":material/check:")
                st.rerun()

    if trabajo.get("decisiones"):
        with st.expander("Historial de decisiones"):
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Fecha": d.get("timestamp"),
                            "Tipo": d.get("tipo"),
                            "Decisión": DECISIONES.get(d.get("decision"), d.get("decision")),
                            "Quién": d.get("aprobador_id"),
                            "Comentarios": d.get("comentarios") or "",
                        }
                        for d in trabajo["decisiones"]
                    ]
                ),
                hide_index=True,
            )
