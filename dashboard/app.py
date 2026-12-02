"""Portal de la plataforma Base Cards (servicio `dashboard`, Manual §3.3 y §3.4).

    python -m basecards.portal        # login con Keycloak; lee OIDC_* del .env
    streamlit run dashboard/app.py    # con [auth] en .streamlit/secrets.toml o PORTAL_SIN_LOGIN=1

El empleado entra con `st.login` y ve solo las páginas de sus roles (`basecards.portal.sesion`).
Cada tablero de `paginas/` sigue corriendo solo con `streamlit run`.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from basecards.portal import sesion, tema

PAGINAS = Path(__file__).resolve().parent / "paginas"
# Navegación por etapa del flujo (mock del equipo). Sin clave: la página llega en otro PR.
MENU = [
    ("E0", "inicio", "Inicio"),
    ("E1", "ingesta", "Ingesta"),
    ("E2", "mpdc_vintage", "Curvas de vintage"),
    ("E2", "mpdc_rentabilidad", "Riesgo × rentabilidad"),
    ("E4", "tickets", "Tickets"),
    ("E5", "copiloto", "Chat y copiloto"),
    ("E6", "documentos", "Documentos"),
    ("E7", None, "Auditoría"),
]


def login_configurado() -> bool:
    try:
        return "auth" in st.secrets
    except FileNotFoundError:  # no hay ningún secrets.toml
        return False


def entrar() -> None:
    st.title("Base Cards")
    st.write(
        "Portal de analítica y agentes sobre el cubo Base Cards. "
        "Entra con tu usuario de la plataforma."
    )
    if st.button("Entrar", type="primary", icon=":material/login:"):
        st.login()


def configurar_login() -> None:
    st.title("Base Cards")
    st.error(
        "El login no está configurado. Arranca el portal con `python -m basecards.portal`, que "
        "toma `OIDC_CLIENT_SECRET` y `STREAMLIT_COOKIE_SECRET` del `.env`. Para probarlo solo en "
        "tu máquina, sin Keycloak, usa `PORTAL_SIN_LOGIN=1`.",
        icon=":material/lock:",
    )


def sin_acceso() -> None:
    st.title("Sin acceso")
    st.write(
        "Tu usuario entró, pero no tiene un rol de la plataforma (analista, dueño de datos, "
        "líder de riesgo, admin o auditor). Pídelo a quien administra Keycloak."
    )


def barra_lateral(usuario: sesion.Usuario, paginas: dict, actual: st.Page) -> None:
    """Marca, una entrada por etapa (la página abierta resaltada) y el usuario."""
    with st.sidebar:
        st.html(tema.marca())
        for etapa, clave, titulo in MENU:
            if clave is None:
                st.html(tema.pronto(etapa, titulo))
            elif clave in paginas:
                clase = "activa" if paginas[clave] is actual else clave
                with st.container(key=f"bc-nav-{clase}"):
                    st.page_link(paginas[clave], label=f"`{etapa}` {titulo}")
        st.divider()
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


st.set_page_config(page_title="Base Cards", page_icon=":material/credit_card:", layout="wide")

configurado = login_configurado()
if sesion.sin_login():
    usuario = sesion.USUARIOS_LOCALES.get(
        st.session_state.get("usuario_local"), sesion.USUARIO_LOCAL
    )
elif configurado:
    usuario = sesion.usuario_desde_claims(st.user.to_dict())
else:
    usuario = None

if usuario is None:
    pagina = entrar if configurado else configurar_login
    st.navigation([st.Page(pagina, title="Entrar", icon=":material/login:")]).run()
else:
    st.session_state["usuario"] = usuario
    paginas = {
        clave: st.Page(PAGINAS / f"{clave}.py", title=titulo, default=clave == "inicio")
        for _, clave, titulo in MENU
        if clave is not None and usuario.puede(clave)
    }
    if not paginas:
        st.navigation([st.Page(sin_acceso, title="Sin acceso", icon=":material/block:")]).run()
    else:
        actual = st.navigation(list(paginas.values()), position="hidden")
        tema.aplicar()
        barra_lateral(usuario, paginas, actual)
        actual.run()
