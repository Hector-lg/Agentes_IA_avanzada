"""E5 · Chat y copiloto: una pregunta, la corrida del grafo y el resultado con evidencia.

Con login habla con la API (`basecards.portal.copiloto.BackendAPI`). En modo local responde con
un texto de prueba, sin Ollama y sin cifras. La corrida es asíncrona: la página consulta el
estado hasta que deja de estar en proceso.
"""

from __future__ import annotations

import streamlit as st

from basecards.portal import copiloto, estado, sesion, tema
from basecards.portal.cliente import SesionExpirada, SinPermiso
from basecards.portal.copiloto import (
    TOPE_PREGUNTA,
    ErrorCopiloto,
    avance_de_paso,
    chips_de,
    etiqueta,
    etiqueta_paso,
    kpis_de,
    vista_salida,
)

usuario: sesion.Usuario = st.session_state["usuario"]
backend = copiloto.backend_para(usuario)


def llamar(funcion, *args, **kwargs):
    """Muestra el motivo y detiene la página si la acción no se pudo hacer."""
    try:
        return funcion(*args, **kwargs)
    except SesionExpirada:
        st.warning(
            "Tu sesión expiró. Da clic en **Salir** y entra otra vez; la corrida sigue en el "
            "servidor.",
            icon=":material/lock_clock:",
        )
    except SinPermiso as exc:
        st.error(f"Tu rol no alcanza para esta acción: {exc}", icon=":material/block:")
    except ErrorCopiloto as exc:
        st.error(str(exc), icon=":material/error:")
    except Exception as exc:  # noqa: BLE001 - la API caída no tumba el portal
        st.error(f"La API del Copiloto no respondió: {exc}", icon=":material/cloud_off:")
    st.stop()


_TIPOS_CONVERSACION = frozenset({"exploracion_cubo", "consulta_general_o_ayuda"})


def _es_conversacional(salida: dict) -> bool:
    """Exploración y ayuda se leen como texto, no como dictamen."""
    texto = salida.get("respuesta_texto")
    return (
        salida.get("tipo") in _TIPOS_CONVERSACION and isinstance(texto, str) and bool(texto.strip())
    )


def _pintar_resumen(resumen: object) -> None:
    """Muestra datos_resumen cuando el nodo lo incluyó."""
    if resumen in (None, "", [], {}):
        return
    if isinstance(resumen, list) and all(isinstance(fila, dict) for fila in resumen):
        st.dataframe(resumen, hide_index=True)
        return
    st.json(resumen)


def _corte() -> str:
    cortes = estado.cortes_disponibles()
    return str(cortes[0]) if cortes else "sin corte"


def _punto_llm() -> str:
    if sesion.sin_login():
        return "Respuesta de prueba"
    try:
        salud = estado.salud_servicios()
    except Exception:  # noqa: BLE001 - el indicador no tumba el chat
        return "LLM no verificado"
    plataforma = salud.get("plataforma") if isinstance(salud, dict) else None
    ollama = plataforma.get("ollama") if isinstance(plataforma, dict) else None
    if ollama == "ok":
        return "LLM disponible"
    return "LLM no verificado"


def _retomar() -> None:
    st.session_state["copiloto_nueva"] = False


st.title("Chat y copiloto")
st.caption(f"corte: {_corte()} · {_punto_llm()}")

conversaciones = llamar(backend.listar) or []
columnas = st.columns([3, 1, 1])
hilo = None
if conversaciones:
    ids = [fila["thread_id"] for fila in conversaciones]
    preferido = st.session_state.get("hilo_copiloto")
    indice = ids.index(preferido) if preferido in ids else 0
    por_id = {fila["thread_id"]: fila for fila in conversaciones}
    clave = "sel-" + "-".join(f"{fila['estado']}:{fila['thread_id']}" for fila in conversaciones)
    elegido = columnas[0].selectbox(
        "Conversaciones",
        ids,
        index=indice,
        format_func=lambda i: etiqueta(por_id[i]),
        key=clave,
        on_change=_retomar,
    )
    if not st.session_state.get("copiloto_nueva"):
        hilo = elegido
        st.session_state["hilo_copiloto"] = hilo
if columnas[1].button("Nueva", icon=":material/add:"):
    st.session_state["copiloto_nueva"] = True
    st.session_state["hilo_copiloto"] = None
    st.rerun()
if columnas[2].button("Olvidar mis preferencias", icon=":material/delete:"):
    llamar(backend.olvidar)
    st.toast("Preferencias olvidadas.", icon=":material/check:")

if not conversaciones:
    st.info(
        "Todavía no hay conversaciones. Pregunta sobre cohortes, riesgo o rentabilidad.",
        icon=":material/info:",
    )
elif hilo is None:
    st.info("Nueva conversación. Pregunta sobre cohortes, riesgo o rentabilidad.")
else:
    detalle = llamar(backend.estado, hilo)
    titulo = next(
        (fila.get("titulo") or "" for fila in conversaciones if fila["thread_id"] == hilo),
        "",
    )
    with st.chat_message("user"):
        st.markdown(tema.texto(titulo))
    salida = detalle.get("salida") if isinstance(detalle.get("salida"), dict) else {}

    if detalle.get("estado") == "en_proceso":

        @st.fragment(run_every="2s")
        def esperar() -> None:
            """Barra con el nodo actual; vuelve a pintar la página al salir de "en proceso"."""
            actual = llamar(backend.estado, hilo)
            if actual.get("estado") != "en_proceso":
                st.rerun()
            paso = actual.get("paso")
            st.progress(avance_de_paso(paso), text=f"{etiqueta_paso(paso)}…")
            usados = int(actual.get("pasos_usados") or 0)
            if paso == "analisis":
                st.caption(f"Análisis: {usados} herramientas. La página se actualiza sola.")
            else:
                st.caption("La corrida sigue. La página se actualiza sola.")

        esperar()
        st.stop()

    if detalle.get("estado") == "fuera_de_alcance":
        with st.chat_message("assistant"):
            st.markdown(tema.texto(salida.get("texto") or ""))
    elif detalle.get("estado") == "error":
        st.error(str(detalle.get("error") or "La corrida falló"), icon=":material/error:")
    elif _es_conversacional(salida):
        with st.chat_message("assistant"):
            st.markdown(
                tema.texto(salida.get("respuesta_texto") or ""),
                unsafe_allow_html=False,
            )
            _pintar_resumen(salida.get("datos_resumen"))
    else:
        with st.chat_message("assistant"):
            st.caption("Triage · Análisis · Reporte · Cierre")
            st.html(tema.chips(chips_de(detalle)))
            if detalle.get("estado") == "esperando_aprobacion" or salida.get(
                "requiere_revision_humana"
            ):
                ident = detalle.get("aprobacion_id") or ""
                st.warning(
                    f"Requiere revisión humana. Ver en Aprobaciones (E7). {ident}".rstrip(),
                    icon=":material/warning:",
                )
                if ident and usuario.puede("auditoria"):
                    st.page_link(
                        "paginas/auditoria.py",
                        label="Abrir en Auditoría (E7)",
                        icon=":material/gavel:",
                        query_params={"aprobacion": ident},
                    )
            filas = vista_salida(salida)
            if not filas["hay_evidencia"]:
                st.info("Sin evidencia.", icon=":material/info:")
            else:
                indicadores = kpis_de(salida)
                if indicadores:
                    st.html(
                        tema.kpis(
                            [tema.kpi(ceja, valor, nota) for ceja, valor, nota in indicadores]
                        )
                    )
                st.dataframe(filas["evidencia"], hide_index=True)
                if filas["drivers"]:
                    st.dataframe(filas["drivers"], hide_index=True)
                memo = salida.get("borrador_memo") or ""
                if memo:
                    st.markdown(tema.texto(memo), unsafe_allow_html=False)
                st.button("Exportar memo", disabled=True, icon=":material/download:")
                st.caption("Pronto (E6)")
                llamadas = [fila["Llamada"] for fila in filas["evidencia"] if fila["Llamada"]]
                if llamadas:
                    elegida = st.selectbox("Ver llamada", llamadas)
                    cruda = llamar(backend.llamada, hilo, elegida)
                    st.text(cruda.get("herramienta") or "")
                    st.text(cruda.get("argumentos_resumidos") or "")
                    st.text(cruda.get("resultado") or "")

pregunta = st.chat_input("Pregunta sobre cohortes, riesgo o rentabilidad…")
if pregunta:
    texto = pregunta.strip()
    if not texto:
        st.warning("Escribe una pregunta.")
    elif len(texto) > TOPE_PREGUNTA:
        st.warning("La pregunta admite hasta 2000 caracteres.")
    else:
        destino = None if st.session_state.get("copiloto_nueva") or hilo is None else hilo
        creado = llamar(backend.preguntar, texto, destino)
        st.session_state["hilo_copiloto"] = creado["thread_id"]
        st.session_state["copiloto_nueva"] = False
        st.rerun()
