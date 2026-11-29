"""Validación del JWT de Keycloak y construcción del ``RunContext`` (RP-03).

La firma se comprueba contra el JWKS (RS256), más la expiración y el ``iss``.
La identidad sale solo de los claims: el cuerpo de la petición no la elige.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError, PyJWTError

from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import CUENTAS_SERVICIO, RunContext

#: Roles humanos del realm. Un token válido sin ninguno de estos responde 403.
ROLES_HUMANOS = frozenset({"analista", "dueno_datos", "lider_riesgo", "admin", "auditor"})

_bearer = HTTPBearer(auto_error=False)

DETALLE_NO_ENCONTRADO = "No encontrado"


def url_jwks(settings: Settings) -> str:
    """URL de las claves públicas. Si no hay una explícita, se deriva del issuer."""
    explicita = settings.oidc_jwks_url.strip()
    if explicita:
        return explicita
    return f"{settings.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"


def decodificar_jwt(
    credencial: str,
    settings: Settings,
    *,
    clave: Any | None = None,
) -> dict[str, Any]:
    """Valida firma RS256, ``iss`` y expiración. Devuelve los claims.

    ``clave`` es la pública. Sin ella se descarga el JWKS. No acepta otro
    algoritmo: un token firmado con HMAC no pasa.
    """
    if clave is None:
        try:
            cliente = jwt.PyJWKClient(url_jwks(settings), timeout=5)
            clave = cliente.get_signing_key_from_jwt(credencial).key
        except (PyJWTError, OSError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="No se pudo validar el token.") from exc
    try:
        claims = jwt.decode(
            credencial,
            clave,
            algorithms=["RS256"],
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iss", "sub"]},
        )
    except ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="El token expiró.") from exc
    except InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="El token no es válido.") from exc
    if not isinstance(claims, dict):
        raise HTTPException(status_code=401, detail="El token no es válido.")
    return claims


def contexto_desde_claims(
    claims: dict[str, Any],
    *,
    session_id: UUID | None = None,
    run_id: UUID | None = None,
) -> RunContext:
    """Arma el ``RunContext`` del Copiloto. ``user_id``, roles y área salen del JWT."""
    user_id = _texto(claims.get("sub"))
    area = _texto(claims.get("area"))
    if not user_id or not area:
        raise HTTPException(
            status_code=401,
            detail="El token no trae la identidad del usuario.",
        )
    roles = _roles(claims)
    if not (set(roles) & ROLES_HUMANOS):
        raise HTTPException(
            status_code=403,
            detail="El token no incluye un rol de la plataforma.",
        )
    return RunContext(
        run_id=run_id or uuid4(),
        user_id=user_id,
        roles=roles,
        area=area,
        session_id=session_id or uuid4(),
        agente="copiloto",
        actuando_por=CUENTAS_SERVICIO["copiloto"],
    )


def obtener_contexto(
    request: Request,
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> RunContext:
    """Dependencia: exige el Bearer, lo valida y devuelve el ``RunContext``."""
    if credenciales is None or not credenciales.credentials.strip():
        raise HTTPException(status_code=401, detail="Falta el token de acceso.")
    claims = decodificar_jwt(
        credenciales.credentials,
        request.app.state.settings,
        clave=request.app.state.clave_jwt,
    )
    return contexto_desde_claims(claims)


def exigir_agentes(
    request: Request,
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
) -> RunContext:
    """503 si el arranque no pudo verificar la ventana del LLM (RP-09).

    Depende de ``obtener_contexto``, así un token inválido sigue respondiendo
    401 o 403 aunque los agentes estén caídos.
    """
    if not getattr(request.app.state, "agentes_disponibles", False):
        motivo = getattr(request.app.state, "motivo_agentes", "") or (
            "Los agentes no están disponibles."
        )
        raise HTTPException(status_code=503, detail=motivo)
    return contexto


def _texto(valor: Any) -> str:
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, list) and valor and isinstance(valor[0], str):
        return valor[0].strip()
    return ""


def _roles(claims: dict[str, Any]) -> list[str]:
    crudo = claims.get("roles")
    if isinstance(crudo, str) and crudo.strip():
        return [crudo.strip()]
    if isinstance(crudo, list):
        return [rol.strip() for rol in crudo if isinstance(rol, str) and rol.strip()]
    return []
