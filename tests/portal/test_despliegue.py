"""El portal en Docker Compose: lo que escribe no puede ir a `data/`, que se monta de solo lectura."""

from __future__ import annotations

import yaml

from basecards.modelo.config import ROOT

COMPOSE = ROOT / "docker-compose.yml"


def test_la_bandeja_de_e4_va_en_un_volumen_escribible():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    portal = compose["services"]["dashboard"]
    ruta = portal["environment"]["BANDEJA_TICKETS"]
    montajes = [v.split(":") for v in portal["volumes"]]
    assert ["./data", "/app/data", "ro"] in montajes  # por eso la bandeja va aparte
    montaje = next(m for m in montajes if ruta.startswith(m[1] + "/"))
    assert montaje[0] in compose["volumes"]  # un volumen con nombre, no una carpeta del repo
    assert len(montaje) == 2  # sin ":ro"
