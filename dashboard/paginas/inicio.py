"""Inicio del portal: el corte, su dictamen y lo que espera una decisión (diseño del equipo).

Corre dentro del portal (`python -m basecards.portal`). Las cifras salen de
`basecards.portal.resumen` y `basecards.portal.estado`; esta página solo las acomoda con las
piezas de `basecards.portal.tema`. Al rol `admin` le muestra además el estado de los servicios y
si la API acepta su token; los demás roles no lo ven.
"""

from __future__ import annotations

import os

import streamlit as st

from basecards.portal import auditoria, cliente, estado, resumen, sesion, tema

TONO_PASO = {"completo": "menta", "revisar": "durazno", "esperando": "durazno", "pendiente": "gris"}
NOMBRE_PASO = {"completo": "Completo", "revisar": "Revisar", "esperando": "Esperando"}
TONO_TIPO = {"Código": "gris", "Código · ML": "cielo", "Código + LLM": "lila", "Persona": "durazno"}
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
NOMBRE_NIVEL = {
    "critica": "Crítico",
    "alta": "Alto",
    "media": "Medio",
    "pendiente": "Pendiente",
    "aprobar": "Aprobar",
}


@st.cache_data(ttl=60, show_spinner="Leyendo el estado del corte…")
def cargar(corte: int) -> resumen.Resumen:
    return resumen.resumen(corte)


@st.cache_data(ttl=30, show_spinner="Consultando la API…")
def cargar_salud() -> dict:
    return estado.salud_servicios()


@st.cache_data(ttl=30, show_spinner=False)
def pendientes_api(token: str) -> list[dict]:
    return auditoria.BackendAPI(cliente.ClienteAPI(token)).aprobaciones("pendiente")


def por_aprobar(usuario: sesion.Usuario | None) -> list[dict]:
    """Propuestas de los agentes que decide el rol del usuario (E7). Sin API, ninguna."""
    if usuario is None or not usuario.puede("auditoria"):
        return []
    try:
        if usuario.token and not sesion.sin_login():
            filas = pendientes_api(usuario.token)
        else:  # modo local: el ejemplo de la página E7
            filas = auditoria.backend_para(usuario, st.session_state).aprobaciones("pendiente")
    except (auditoria.ErrorAuditoria, cliente.ErrorSesion):
        return []
    return [f for f in filas if auditoria.puede_resolver(usuario, f)]


def aviso_aprobacion(fila: dict) -> resumen.Aviso:
    agente = auditoria.NOMBRE_AGENTE.get(fila["agente"], fila["agente"])
    return resumen.Aviso(
        "aprobar",
        f"{agente} · {auditoria.titulo_resumen(fila.get('resumen'))}",
        f"Pide {fila.get('solicitante') or 'alguien'} · "
        f"{auditoria.fecha_corta(fila.get('creado_en'))}",
    )


def plural(n: int, singular: str, plural_: str) -> str:
    return f"{n:,} {singular if n == 1 else plural_}"


def dictamen(r: resumen.Resumen, usuario: sesion.Usuario | None) -> None:
    graves = r.graves
    if r.dictamen_final is None:
        titulo, insignia = "Sin dictamen", tema.insignia("E1 pendiente", "gris")
        texto = r.etapas[0].resumen + f" Corre: {r.etapas[0].siguiente}"
    else:
        apto = r.dictamen_final == "apto"
        titulo = "Apto para reportes" if apto else "No apto para reportes"
        tono = ("durazno" if graves else "menta") if apto else "rosa"
        etiqueta = plural(graves, "hallazgo grave", "hallazgos graves") if graves else "Sin graves"
        insignia = tema.insignia(etiqueta, tono)
        reglas = len(r.reglas_con_hallazgos)
        fuera = sum(h["severidad"] in resumen.GRAVES for h in r.k01)
        texto = (
            f"La validación E1 encontró hallazgos en {reglas} de {r.reglas_total} reglas. "
            f"K-01 marca {plural(len(r.k01), 'cohorte', 'cohortes')} fuera del intervalo del "
            f"MPDC, {fuera} de severidad crítica o alta."
        )
        if r.dictamen_e4:
            texto = (
                f"El Agente de Soporte lo dictaminó {r.dictamen_final} "
                f"({r.dictamen_e4.get('motivo')}). " + texto
            )
    with st.container(key="bc-card-dictamen"):
        izq, der = st.columns([3, 2], vertical_alignment="center")
        izq.html(
            '<div class="bc-dictamen"><p class="bc-ceja">Dictamen del corte</p>'
            f"<h2>{tema.texto(titulo)}</h2> {insignia}<p>{tema.texto(texto)}</p></div>"
        )
        acciones = der.container(horizontal=True, horizontal_alignment="right")
        with acciones.container(key="bc-boton-sec", width="content"):
            st.page_link("paginas/ingesta.py", label="Ver hallazgos E1")
        if usuario is not None and usuario.puede("tickets") and graves:
            with acciones.container(key="bc-boton-pri", width="content"):
                st.page_link("paginas/tickets.py", label="Abrir tickets")
        elif usuario is not None and usuario.puede("mpdc_vintage"):
            with acciones.container(key="bc-boton-pri", width="content"):
                st.page_link("paginas/mpdc_vintage.py", label="Curvas fuera de banda")


def tickets(r: resumen.Resumen) -> str:
    """Cuarto indicador del mock, cuando E4 ya publicó tickets."""
    abiertos = r.tickets_abiertos
    revision = sum(t.estado == "en_revision" for t in abiertos)
    nota = estado.por_severidad([t.prioridad for t in abiertos]) if abiertos else "Ninguno"
    return tema.kpi(
        "Tickets abiertos",
        f"{len(abiertos):,}",
        nota + (f" · {revision} en revisión manual" if revision else ""),
    )


def indicadores(r: resumen.Resumen) -> None:
    m = r.manifiesto or {}
    e1 = [h.get("severidad", "") for h in r.hallazgos_e1 if h.get("severidad") != "info"]
    evento = (r.evento or {}).get("resumen") or {}
    ncl = ((evento.get("por_indicador") or {}).get("tasa_ncl") or {}).get(
        "pct_fuera_de_intervalo_filas_nuevas"
    )
    columnas = len(m.get("columnas") or [])
    archivo = (m.get("fuente") or {}).get("archivo", "")
    st.html(
        tema.kpis(
            [
                tema.kpi(
                    "Filas ingeridas",
                    f"{int(m.get('filas', 0)):,}",
                    f"{columnas} columnas · {archivo}" if m else "Sin ingesta",
                ),
                tema.kpi(
                    "Reglas con hallazgos",
                    str(len(r.reglas_con_hallazgos)),
                    estado.por_severidad(e1) + " · sin contar N-01",
                    sufijo=f"de {r.reglas_total}",
                ),
                tema.kpi(
                    "Cohortes fuera de intervalo",
                    f"{len(r.k01):,}",
                    "K-01 contra el MPDC · "
                    + estado.por_severidad([h["severidad"] for h in r.k01]),
                ),
                tickets(r)
                if r.tickets
                else tema.kpi(
                    "Predicciones del MPDC",
                    f"{int(evento.get('filas_predicciones', 0)):,}",
                    r.etapas[1].cifras.get("Modelo", "Sin scoring")
                    + (f" · {ncl:.1f}% fuera de banda en NCL" if ncl is not None else ""),
                ),
            ]
        )
    )


def pipeline(r: resumen.Resumen, aprobaciones: int) -> None:
    leyenda = tema.chips(
        [("Código", "gris"), ("ML", "cielo"), ("LLM", "lila"), ("Persona", "durazno")]
    )
    pasos = []
    for p in resumen.pipeline(r, aprobaciones):
        tipo = tema.insignia(p.tipo, TONO_TIPO.get(p.tipo, "gris"))
        estado_paso = tema.insignia(NOMBRE_PASO.get(p.estado, "Pendiente"), TONO_PASO[p.estado])
        pasos.append(
            f'<div class="bc-paso bc-paso-{p.estado}"><div class="bc-fila">'
            f"<code>{tema.texto(p.etapa)}</code>{estado_paso}</div>"
            f"<b>{tema.texto(p.titulo)}</b>{tipo}<p class='bc-nota'>{tema.texto(p.nota)}</p></div>"
        )
    st.html(
        '<div class="bc-card"><div class="bc-fila"><h3>Pipeline de este corte</h3>'
        f'{leyenda}</div><div class="bc-pasos">{"".join(pasos)}</div></div>'
    )


def atencion(r: resumen.Resumen, pendientes: list[dict]) -> str:
    filas = []
    for a in resumen.avisos(r, extra=[aviso_aprobacion(f) for f in pendientes]):
        tono = tema.TONO_SEVERIDAD.get(a.nivel, "durazno")
        filas.append(
            f"<li>{tema.insignia(NOMBRE_NIVEL.get(a.nivel, a.nivel.capitalize()), tono)}"
            f"<div><b>{tema.texto(a.titulo)}</b><small>{tema.texto(a.detalle)}</small></div></li>"
        )
    cuerpo = (
        f'<ul class="bc-lista">{"".join(filas)}</ul>'
        if filas
        else ('<p class="bc-nota">Nada espera una decisión en este corte.</p>')
    )
    return f'<div class="bc-card"><h3>Requiere tu atención</h3>{cuerpo}</div>'


def fecha(iso: str) -> str:
    """'2026-11-30T05:30:43+00:00' → '30 nov 05:30'."""
    return f"{int(iso[8:10])} {MESES[int(iso[5:7]) - 1]} {iso[11:16]}"


def huella(sha: str) -> str:
    return f"{sha[:8]}…" if sha else "—"


def actividad(r: resumen.Resumen) -> str:
    filas = "".join(
        f"<tr><td>{tema.texto(fecha(e.cuando))}</td><td>{tema.texto(e.que)}</td>"
        f'<td title="{tema.texto(e.huella)}"><code>{tema.texto(huella(e.huella))}</code></td></tr>'
        for e in resumen.actividad(r)
    )
    return (
        '<div class="bc-card"><h3>Actividad reciente</h3>'
        '<p class="bc-nota">Lo que publicó cada etapa, con la huella SHA-256 del archivo (UTC).</p>'
        '<table class="bc-tabla"><thead><tr><th>Fecha</th><th>Qué pasó</th><th>Huella</th></tr>'
        f"</thead><tbody>{filas}</tbody></table></div>"
    )


def servicios(salud: dict, token: str) -> None:
    with st.container(key="bc-card-servicios"):
        st.html('<p class="bc-ceja">Servicios de la plataforma</p>')
        filas = estado.resumen_servicios(salud)
        if not filas:
            st.info(
                f"La API no responde en {salud['api']}. Levántala con "
                "`docker compose up -d api`, o cambia la dirección con `PORTAL_API_URL`.",
                icon=":material/cloud_off:",
            )
            return
        sesion_api = cliente.verificar_token(token, salud["api"]) if token else None
        if sesion_api:
            filas.append(("Tu sesión", *sesion_api))
        for col, (nombre, valor, nivel) in zip(st.columns(len(filas)), filas, strict=True):
            col.markdown(f"**{nombre}**")
            col.badge(valor, color={"ok": "green", "omitido": "gray"}.get(nivel, "red"))
        nota = " **Tu sesión**: la API valida tu token con `GET /modelo`." if token else ""
        st.caption(f"`/health` de la plataforma y `/salud` del MPDC en {salud['api']}.{nota}")
        if sesion_api and sesion_api[1] == "error" and sesion_api[0] != "sin respuesta":
            st.warning(
                f"La API no aceptó tu token: {sesion_api[0]} Los tokens de Keycloak duran 5 "
                "minutos; da clic en **Salir** y vuelve a entrar.",
                icon=":material/lock_clock:",
            )


cortes = estado.cortes_disponibles()
preferido = int(os.environ.get("FECHA_CORTE") or 0)
opciones = cortes or [preferido or 202609]
cabecera, lado = st.columns([3, 2], vertical_alignment="center")
with lado:
    corte = (
        opciones[0]
        if len(opciones) == 1
        else st.selectbox(
            "Corte (AAAAMM)",
            opciones,
            index=opciones.index(preferido) if preferido in opciones else 0,
            label_visibility="collapsed",
        )
    )
st.session_state["corte"] = int(corte)  # la página de ingesta abre el mismo corte
r = cargar(int(corte))
with lado:
    marcas = [("Datos sintéticos", "gris")] if r.sintetico else []
    st.html(tema.chips([*marcas, (f"Fecha de corte {corte}", "cielo")]))
with cabecera:
    st.title(f"Corte {corte} · Base Cards")
    st.caption("Estado del último corte cargado y lo que espera una decisión tuya.")

usuario = st.session_state.get("usuario")
pendientes = por_aprobar(usuario)
dictamen(r, usuario)
indicadores(r)
pipeline(r, len(pendientes))
izq, der = st.columns(2)
izq.html(atencion(r, pendientes))
if pendientes:
    izq.page_link(
        "paginas/auditoria.py", label="Revisar en Auditoría (E7)", icon=":material/gavel:"
    )
if r.tickets_abiertos and usuario is not None and usuario.puede("tickets"):
    izq.page_link(
        "paginas/tickets.py", label="Ver tickets (E4)", icon=":material/confirmation_number:"
    )
der.html(actividad(r))
if sesion.ve_servicios(usuario):
    servicios(cargar_salud(), usuario.token)
