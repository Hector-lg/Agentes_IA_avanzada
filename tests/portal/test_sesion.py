"""Sesión del portal: usuario desde `st.user`, acceso por rol, `[auth]` de `st.login` y arranque."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import SecretStr

from basecards.plataforma.config import Settings
from basecards.portal import __main__ as arranque
from basecards.portal import sesion


def _settings(**cambios) -> Settings:
    base = {
        "oidc_issuer": "http://localhost:8080/realms/basecards/",
        "oidc_client_secret": SecretStr("secreto-del-cliente"),
        "streamlit_cookie_secret": SecretStr("c" * 32),
    }
    return Settings(_env_file=None, **{**base, **cambios})


def test_usuario_desde_claims():
    assert sesion.usuario_desde_claims({"is_logged_in": False}) is None
    assert sesion.usuario_desde_claims({}) is None
    u = sesion.usuario_desde_claims(
        {
            "is_logged_in": True,
            "sub": "u-1",
            "preferred_username": "analista1",
            "roles": ["analista", " ", 3],
            "area": "riesgo",
            "tokens": {"access": "abc", "id": "xyz"},
        }
    )
    assert u == sesion.Usuario("u-1", "analista1", ("analista",), "riesgo", "abc")
    solo = sesion.usuario_desde_claims({"is_logged_in": True, "sub": "u-2", "roles": "admin"})
    assert (solo.nombre, solo.roles, solo.token) == ("u-2", ("admin",), "")


@pytest.mark.parametrize(
    ("roles", "ve"),
    [
        (
            ("analista",),
            {
                "inicio",
                "ingesta",
                "mpdc_vintage",
                "mpdc_rentabilidad",
                "tickets",
                "documentos",
                "copiloto",
                "auditoria",
            },
        ),
        (
            ("lider_riesgo",),
            {
                "inicio",
                "ingesta",
                "mpdc_vintage",
                "mpdc_rentabilidad",
                "tickets",
                "documentos",
                "copiloto",
                "auditoria",
            },
        ),
        (("auditor",), {"inicio", "ingesta", "auditoria"}),
        (
            ("dueno_datos",),
            {
                "inicio",
                "ingesta",
                "mpdc_vintage",
                "mpdc_rentabilidad",
                "tickets",
                "documentos",
                "copiloto",
            },
        ),
        (("svc-agente-soporte",), set()),
        ((), set()),
    ],
)
def test_acceso_por_rol(roles, ve):
    usuario = sesion.Usuario("u", "u", roles, "riesgo")
    assert {p for p in sesion.ACCESO if usuario.puede(p)} == ve


def test_sin_login(monkeypatch):
    monkeypatch.delenv("PORTAL_SIN_LOGIN", raising=False)
    assert not sesion.sin_login()
    for valor in ("1", "true", "Sí"):
        monkeypatch.setenv("PORTAL_SIN_LOGIN", valor)
        assert sesion.sin_login()
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "0")
    assert not sesion.sin_login()


def test_config_auth_desde_el_env():
    config = sesion.config_auth(_settings(), entorno={})
    assert config == {
        "redirect_uri": "http://localhost:8501/oauth2callback",
        "cookie_secret": "c" * 32,
        "client_id": "basecards-portal",
        "client_secret": "secreto-del-cliente",
        "server_metadata_url": (
            "http://localhost:8080/realms/basecards/.well-known/openid-configuration"
        ),
        "expose_tokens": ["access"],
    }
    compose = {
        "OIDC_METADATA_URL": "http://keycloak:8080/realms/basecards/.well-known/openid-configuration",
        "OIDC_REDIRECT_URI": "https://servidor/oauth2callback",
    }
    config = sesion.config_auth(_settings(), entorno=compose)
    assert config["server_metadata_url"] == compose["OIDC_METADATA_URL"]
    assert config["redirect_uri"] == compose["OIDC_REDIRECT_URI"]


def test_config_auth_sin_secretos():
    with pytest.raises(sesion.LoginNoConfigurado, match="OIDC_CLIENT_SECRET y STREAMLIT_COOKIE"):
        sesion.config_auth(
            _settings(oidc_client_secret=SecretStr(""), streamlit_cookie_secret=SecretStr("")),
            entorno={},
        )


def test_secrets_toml_se_lee_igual(tmp_path):
    config = sesion.config_auth(_settings(oidc_client_secret=SecretStr('a"b\\c ñ')), entorno={})
    ruta = arranque.escribir_secretos(config, tmp_path)
    assert tomllib.loads(ruta.read_text(encoding="utf-8")) == {"auth": config}


def test_arranque_con_y_sin_login(monkeypatch, tmp_path):
    lineas = []
    monkeypatch.setattr("streamlit.web.cli.main", lambda: lineas.append(list(arranque.sys.argv)))
    monkeypatch.setattr(arranque.sesion, "config_auth", lambda: {"client_id": "x"})
    monkeypatch.setattr(arranque.tempfile, "mkdtemp", lambda prefix: str(tmp_path))

    monkeypatch.delenv("PORTAL_SIN_LOGIN", raising=False)
    arranque.main(["--server.port", "8501"])
    base = ["streamlit", "run", str(arranque.APP)]
    secretos = str(tmp_path / "secrets.toml")
    assert lineas[-1] == [*base, "--secrets.files", secretos, "--server.port", "8501"]
    assert tomllib.loads((tmp_path / "secrets.toml").read_text(encoding="utf-8")) == {
        "auth": {"client_id": "x"}
    }

    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    arranque.main([])
    assert lineas[-1] == base
