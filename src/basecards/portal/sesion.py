"""Sesión del portal: quién entró, qué páginas ve según su rol y con qué token llama a la API.

El empleado entra con `st.login` contra Keycloak (cliente `basecards-portal`, Manual §3.4). La
identidad sale de los claims del ID token (`sub`, `name`, `roles` y `area`). El access token va
como Bearer a la API, que lo vuelve a validar (RP-03).

La sesión dura una jornada (8 h): el realm emite el access token por lo mismo que dura la sesión de
Keycloak, porque `st.login` no lo renueva. Cuando vence, el portal regresa a la pantalla de login
(`vencida`) en vez de dejar al usuario dentro con un token que la API ya rechaza.

Sin login configurado, el portal solo abre con `PORTAL_SIN_LOGIN=1`: modo local para desarrollo,
sin token y con dos personas de prueba que se eligen en la barra lateral (`USUARIOS_LOCALES`).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from basecards.api.auth import ROLES_HUMANOS
from basecards.plataforma.config import Settings, obtener_settings

REDIRECT_DEFAULT = "http://localhost:8501/oauth2callback"

# Tabla RBAC del Manual §3.4: `analista` ve los tableros y lo heredan `dueno_datos` y
# `lider_riesgo`; `admin` administra modelos; `auditor` solo lee bitácora y artefactos.
TABLEROS = frozenset({"analista", "dueno_datos", "lider_riesgo", "admin"})
ACCESO: dict[str, frozenset[str]] = {
    "inicio": ROLES_HUMANOS,
    "ingesta": ROLES_HUMANOS,
    "mpdc_vintage": TABLEROS,
    "mpdc_rentabilidad": TABLEROS,
    "tickets": TABLEROS,
    "documentos": TABLEROS,
    "copiloto": TABLEROS,
    # E7: quien decide aprobaciones (analista, lider_riesgo) y quien audita (auditor, admin),
    # como `aprobaciones_leer` en `policy`. El dueño de datos no entra.
    "auditoria": frozenset({"analista", "lider_riesgo", "auditor", "admin"}),
    # Monitoreo del modelo de IA (uso, tiempos y errores del LLM): para quien lidera o administra.
    "monitoreo": frozenset({"lider_riesgo", "admin"}),
}


# Estado técnico de la plataforma (Postgres, Redis, Ollama, MPDC y la validación del token): solo para
# quien la administra. A los usuarios de negocio no les dice nada que puedan resolver.
SERVICIOS = frozenset({"admin"})


class LoginNoConfigurado(RuntimeError):
    """Faltan las variables con que el portal arma `st.login`."""


@dataclass(frozen=True)
class Usuario:
    id: str
    nombre: str
    roles: tuple[str, ...]
    area: str
    token: str = ""  # access token de Keycloak; vacío en modo local

    def puede(self, pagina: str) -> bool:
        return bool(set(self.roles) & ACCESO.get(pagina, frozenset()))


def ve_servicios(usuario: Usuario | None) -> bool:
    """El recuadro de servicios del inicio (`SERVICIOS`)."""
    return usuario is not None and bool(set(usuario.roles) & SERVICIOS)


# Modo local (demo): dos personas, porque la plataforma separa funciones. Quien pide una skill
# nueva no puede aprobarla (S-09, E-AUT-004), así que un solo usuario nunca podría hacerlo todo.
# `local` tiene todos los roles menos `lider_riesgo`: genera, publica y ve el resto de las
# páginas. `local-lider` es el `lider_riesgo` que aprueba las skills nuevas.
USUARIO_LOCAL = Usuario(
    id="local",
    nombre="Modo local",
    roles=("analista", "dueno_datos", "admin", "auditor"),
    area="local",
)
USUARIO_LIDER_LOCAL = Usuario(
    id="local-lider", nombre="Modo local (líder de riesgo)", roles=("lider_riesgo",), area="local"
)
USUARIOS_LOCALES: dict[str, Usuario] = {u.id: u for u in (USUARIO_LOCAL, USUARIO_LIDER_LOCAL)}


def sin_login() -> bool:
    """`PORTAL_SIN_LOGIN=1`: el portal abre sin Keycloak (solo para correrlo en tu máquina)."""
    return os.environ.get("PORTAL_SIN_LOGIN", "").strip().lower() in {"1", "true", "si", "sí"}


def _roles(crudo: Any) -> tuple[str, ...]:
    if isinstance(crudo, str):
        crudo = [crudo]
    if not isinstance(crudo, list | tuple):
        return ()
    return tuple(r.strip() for r in crudo if isinstance(r, str) and r.strip())


def usuario_desde_claims(claims: Mapping[str, Any]) -> Usuario | None:
    """`st.user` como `Usuario`; None si no ha entrado."""
    if not claims.get("is_logged_in"):
        return None
    sub = str(claims.get("sub") or "")
    nombre = claims.get("name") or claims.get("preferred_username") or claims.get("email") or sub
    tokens = claims.get("tokens") or {}
    return Usuario(
        id=sub,
        nombre=str(nombre),
        roles=_roles(claims.get("roles")),
        area=str(claims.get("area") or ""),
        token=str(tokens.get("access") or ""),
    )


def vencimiento(token: str) -> float | None:
    """`exp` del access token (segundos epoch), o None si no se puede leer.

    No valida la firma: solo decide si mandar al usuario a entrar otra vez. La API sigue
    validando firma, emisor y expiración en cada llamada (RP-03).
    """
    partes = token.split(".")
    if len(partes) != 3:
        return None
    carga = partes[1] + "=" * (-len(partes[1]) % 4)
    try:
        exp = json.loads(base64.urlsafe_b64decode(carga)).get("exp")
    except (binascii.Error, ValueError, AttributeError):
        return None
    return float(exp) if isinstance(exp, int | float) and not isinstance(exp, bool) else None


def vencida(usuario: Usuario, ahora: float | None = None, margen: float = 60.0) -> bool:
    """True si el token del usuario ya venció o vence en menos de `margen` segundos.

    Sin token (modo local) o sin `exp` legible no se decide aquí: la API lo rechaza con 401 y la
    página pide entrar otra vez.
    """
    exp = vencimiento(usuario.token) if usuario.token else None
    return exp is not None and exp - (time.time() if ahora is None else ahora) < margen


def config_auth(
    settings: Settings | None = None, entorno: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """Sección `[auth]` de `st.login` con las variables del `.env` (Anexo B del Manual).

    `OIDC_METADATA_URL` permite que el servidor del portal llegue a Keycloak por otra dirección
    que el navegador (en Compose, `http://keycloak:8080`); por defecto se deriva de `OIDC_ISSUER`.
    """
    s = settings or obtener_settings()
    env = os.environ if entorno is None else entorno
    secreto = s.oidc_client_secret.get_secret_value()
    cookie = s.streamlit_cookie_secret.get_secret_value()
    requeridas = {"OIDC_CLIENT_SECRET": secreto, "STREAMLIT_COOKIE_SECRET": cookie}
    faltan = [nombre for nombre, valor in requeridas.items() if not valor]
    if faltan:
        raise LoginNoConfigurado(f"Faltan {' y '.join(faltan)} en el entorno o en .env.")
    emisor = s.oidc_issuer.rstrip("/")
    return {
        "redirect_uri": env.get("OIDC_REDIRECT_URI") or REDIRECT_DEFAULT,
        "cookie_secret": cookie,
        "client_id": s.oidc_client_id,
        "client_secret": secreto,
        "server_metadata_url": env.get("OIDC_METADATA_URL")
        or f"{emisor}/.well-known/openid-configuration",
        "expose_tokens": ["access"],
    }


def toml_auth(config: Mapping[str, Any]) -> str:
    """`secrets.toml` con la sección `[auth]`. JSON escapa las cadenas como TOML."""
    return "\n".join(["[auth]", *(f"{k} = {json.dumps(v)}" for k, v in config.items())]) + "\n"
