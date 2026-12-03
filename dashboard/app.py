"""Portal de la plataforma Base Cards (servicio `dashboard`, Manual §3.3 y §3.4).

    python -m basecards.portal        # login con Keycloak; lee OIDC_* del .env
    streamlit run dashboard/app.py    # con [auth] en .streamlit/secrets.toml o PORTAL_SIN_LOGIN=1

El empleado entra con `st.login` y ve solo las páginas de sus roles (`basecards.portal.sesion`).
Cada tablero de `paginas/` sigue corriendo solo con `streamlit run`.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from basecards.portal import resumen, sesion, tema

PAGINAS = Path(__file__).resolve().parent / "paginas"
RECURSOS = Path(__file__).resolve().parent / "recursos"
# Navegación por etapa del flujo (mock del equipo), con el menú de banamex.com: una entrada por
# etapa y, si la etapa tiene varias páginas, un subpanel que se abre al pasar el mouse.
# Sin páginas: la etapa llega en otro PR.
MENU = [
    ("E0", "Inicio", [("inicio", "Inicio")]),
    ("E1", "Ingesta", [("ingesta", "Ingesta y validación")]),
    (
        "E2",
        "Modelo MPDC",
        [("mpdc_vintage", "Curvas de vintage"), ("mpdc_rentabilidad", "Riesgo × rentabilidad")],
    ),
    ("E4", "Tickets", [("tickets", "Tickets")]),
    ("E5", "Chat y copiloto", [("copiloto", "Chat y copiloto")]),
    ("E6", "Documentos", [("documentos", "Documentos")]),
    ("E7", "Auditoría", [("auditoria", "Auditoría")]),
    ("IA", "Monitoreo", [("monitoreo", "Monitoreo del modelo de IA")]),
]


def login_configurado() -> bool:
    try:
        return "auth" in st.secrets
    except FileNotFoundError:  # no hay ningún secrets.toml
        return False


def entrar() -> None:
    with tema.entrada(
        "Entra a Base Cards",
        "Portal de analítica y agentes sobre el cubo Base Cards. Entra con tu usuario de la "
        "plataforma.",
    ):
        if st.button(
            "Entrar",
            type="primary",
            icon=":material/login:",
            key="bc-entrada-boton",
            width="stretch",
        ):
            st.login()


def configurar_login() -> None:
    with tema.entrada("Base Cards", "El portal todavía no puede pedir tu usuario."):
        st.error(
            "El login no está configurado. Arranca el portal con `python -m basecards.portal`, "
            "que toma `OIDC_CLIENT_SECRET` y `STREAMLIT_COOKIE_SECRET` del `.env`. Para probarlo "
            "solo en tu máquina, sin Keycloak, usa `PORTAL_SIN_LOGIN=1`.",
            icon=":material/lock:",
        )


def sesion_vencida() -> None:
    with tema.entrada(
        "Tu sesión terminó",
        "La sesión dura una jornada de trabajo. Entra otra vez con tu usuario; los documentos y "
        "trabajos que dejaste siguen en el servidor.",
    ):
        if st.button(
            "Entrar de nuevo",
            type="primary",
            icon=":material/login:",
            key="bc-entrada-boton",
            width="stretch",
        ):
            st.logout()


def sin_acceso() -> None:
    st.title("Sin acceso")
    st.write(
        "Tu usuario entró, pero no tiene un rol de la plataforma (analista, dueño de datos, "
        "líder de riesgo, admin o auditor). Pídelo a quien administra Keycloak."
    )


def enlace(pagina: st.Page, etiqueta: str, clave: str, estado: str) -> None:
    """Entrada del menú; `estado` (activa, alerta o normal) va en la clave para el CSS."""
    with st.container(key=f"bc-nav-{estado}-{clave}"):
        st.page_link(pagina, label=etiqueta)


def barra_lateral(usuario: sesion.Usuario, paginas: dict, actual: st.Page) -> None:
    """Logo, menú por etapa (la página abierta resaltada) y el usuario."""
    alertas = {"ingesta"} if resumen.alerta_e1(st.session_state.get("corte")) else set()
    with st.sidebar:
        st.html(tema.marca())
        with st.container(key="bc-menu"):
            for etapa, titulo, items in MENU:
                visibles = [(clave, nombre) for clave, nombre in items if clave in paginas]
                if not items:
                    st.html(tema.pronto(etapa, titulo))
                elif len(items) == 1 and visibles:
                    clave = visibles[0][0]
                    estado = "activa" if paginas[clave] is actual else "normal"
                    estado = "alerta" if estado == "normal" and clave in alertas else estado
                    enlace(paginas[clave], f"`{etapa}` {titulo}", clave, estado)
                elif visibles:
                    abierta = any(paginas[clave] is actual for clave, _ in visibles)
                    with st.container(key=f"bc-grupo-{etapa.lower()}"):
                        st.html(tema.grupo(etapa, titulo, abierta))
                        with st.container(key=f"bc-sub-{etapa.lower()}"):
                            for clave, nombre in visibles:
                                estado = "activa" if paginas[clave] is actual else "normal"
                                enlace(paginas[clave], nombre, clave, estado)
        with st.container(key="bc-usuario"):
            st.markdown(f"**{usuario.nombre}**")
            st.caption(" · ".join(filter(None, [", ".join(usuario.roles), usuario.area])))
            if sesion.sin_login():
                st.selectbox(
                    "Ver como",
                    list(sesion.USUARIOS_LOCALES),
                    format_func=lambda clave: sesion.USUARIOS_LOCALES[clave].nombre,
                    key="usuario_local",
                )
                st.warning(
                    "Modo local sin login: no lo uses en el servidor.", icon=":material/warning:"
                )
            elif st.button("Salir", icon=":material/logout:"):
                st.logout()


st.set_page_config(
    page_title="Base Cards", page_icon=RECURSOS / "banamex_simbolo.png", layout="wide"
)

configurado = login_configurado()
if sesion.sin_login():
    usuario = sesion.USUARIOS_LOCALES.get(
        st.session_state.get("usuario_local"), sesion.USUARIO_LOCAL
    )
elif configurado:
    usuario = sesion.usuario_desde_claims(st.user.to_dict())
else:
    usuario = None

tema.aplicar()
if usuario is not None and sesion.vencida(usuario):
    st.navigation([st.Page(sesion_vencida, title="Entrar", icon=":material/login:")]).run()
elif usuario is None:  # la pantalla de entrada lleva su propio logo
    pagina = entrar if configurado else configurar_login
    st.navigation([st.Page(pagina, title="Entrar", icon=":material/login:")]).run()
else:
    st.logo(
        RECURSOS / "banamex_logo_blanco.png",
        size="large",
        icon_image=RECURSOS / "banamex_simbolo.png",
    )
    st.session_state["usuario"] = usuario
    paginas = {
        clave: st.Page(PAGINAS / f"{clave}.py", title=nombre, default=clave == "inicio")
        for _, _, items in MENU
        for clave, nombre in items
        if usuario.puede(clave)
    }
    if not paginas:
        st.navigation([st.Page(sin_acceso, title="Sin acceso", icon=":material/block:")]).run()
    else:
        actual = st.navigation(list(paginas.values()), position="hidden")
        barra_lateral(usuario, paginas, actual)
        actual.run()
