"""`python -m basecards.portal [opciones de Streamlit]`: arranca el portal con el login de Keycloak.

Arma la sección `[auth]` de `st.login` con las variables del `.env` (OIDC_* y
STREAMLIT_COOKIE_SECRET) en un `secrets.toml` temporal y corre `streamlit run dashboard/app.py`.
Así las contraseñas no se versionan ni se copian a mano. Las opciones extra pasan a Streamlit,
por ejemplo `--server.port 8501`. Con `PORTAL_SIN_LOGIN=1` arranca sin login.
"""

from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
from pathlib import Path

from basecards.modelo.config import ROOT
from basecards.portal import sesion

APP = ROOT / "dashboard" / "app.py"


def escribir_secretos(config: dict, carpeta: str | Path | None = None) -> Path:
    """`secrets.toml` solo con `[auth]`, legible solo por el usuario que corre el portal."""
    if carpeta is None:
        carpeta = tempfile.mkdtemp(prefix="basecards-portal-")
        atexit.register(shutil.rmtree, carpeta, ignore_errors=True)
    ruta = Path(carpeta) / "secrets.toml"
    ruta.write_text(sesion.toml_auth(config), encoding="utf-8")
    ruta.chmod(0o600)
    return ruta


def argumentos(extra: list[str], secretos: Path | None) -> list[str]:
    """Línea de `streamlit run` para el portal."""
    opciones = ["--secrets.files", str(secretos)] if secretos else []
    return ["streamlit", "run", str(APP), *opciones, *extra]


def main(argv: list[str] | None = None) -> int:
    from streamlit.web import cli

    secretos = None if sesion.sin_login() else escribir_secretos(sesion.config_auth())
    sys.argv = argumentos(list(sys.argv[1:] if argv is None else argv), secretos)
    return cli.main()


if __name__ == "__main__":
    raise SystemExit(main())
