"""Portal de la plataforma Base Cards (servicio `dashboard`, Manual §3.3 y §3.4).

    python -m basecards.portal        # login con Keycloak; lee OIDC_* del .env
    streamlit run dashboard/app.py    # con [auth] en .streamlit/secrets.toml o PORTAL_SIN_LOGIN=1

El empleado entra con `st.login` y ve solo las páginas de sus roles (`basecards.portal.sesion`).
Cada tablero de `paginas/` sigue corriendo solo con `streamlit run`.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from basecards.portal import sesion

PAGINAS = Path(__file__).resolve().parent / "paginas"
SECCIONES = {
    "Plataforma": [("inicio", "Inicio", ":material/home:")],
    "MPDC · curva esperada": [
        ("mpdc_vintage", "Curvas de vintage", ":material/show_chart:"),
        ("mpdc_rentabilidad", "Riesgo × rentabilidad", ":material/scatter_plot:"),
    ],
}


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


def barra_usuario(usuario: sesion.Usuario) -> None:
    with st.sidebar:
        st.markdown(f"**{usuario.nombre}**")
        st.caption(" · ".join(filter(None, [", ".join(usuario.roles), usuario.area])))
        if sesion.sin_login():
            st.warning(
                "Modo local sin login: no lo uses en el servidor.", icon=":material/warning:"
            )
        elif st.button("Salir", icon=":material/logout:"):
            st.logout()


st.set_page_config(page_title="Base Cards", page_icon=":material/credit_card:", layout="wide")

configurado = login_configurado()
if sesion.sin_login():
    usuario = sesion.USUARIO_LOCAL
elif configurado:
    usuario = sesion.usuario_desde_claims(st.user.to_dict())
else:
    usuario = None

if usuario is None:
    pagina = entrar if configurado else configurar_login
    st.navigation([st.Page(pagina, title="Entrar", icon=":material/login:")]).run()
else:
    st.session_state["usuario"] = usuario
    barra_usuario(usuario)
    paginas = {
        seccion: [
            st.Page(PAGINAS / f"{clave}.py", title=titulo, icon=icono, default=clave == "inicio")
            for clave, titulo, icono in items
            if usuario.puede(clave)
        ]
        for seccion, items in SECCIONES.items()
    }
    paginas = {seccion: lista for seccion, lista in paginas.items() if lista}
    if not paginas:
        paginas = {"": [st.Page(sin_acceso, title="Sin acceso", icon=":material/block:")]}
    st.navigation(paginas).run()
