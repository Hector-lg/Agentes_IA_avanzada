"""Demo E1 → E2 → E3 con un corte (issue #12): `make demo` o `python -m basecards.modelo.demo`.

1. E1: con `--csv` ingiere y valida el corte; si no, usa el Parquet y el dictamen que ya existen.
2. E2: puntúa con el champion y transporta: Postgres si hay `APP_DB_URL` y el evento en Redis si
   hay `REDIS_URL` (`basecards.modelo.persistencia`).
3. E3: toma el evento `predicciones_listas` (de Redis si se publicó; si no, del JSON) y corre K-01
   del Agente de Soporte sobre las predicciones, leídas de Postgres si se escribieron.

En Docker Compose (`docker compose --profile e2 run --rm mpdc`) recorre el transporte completo;
fuera de él, solo Parquet y JSON, que ya cubren el contrato.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from basecards.ingesta.corte import ingerir_csv, leer_manifiesto
from basecards.modelo import persistencia
from basecards.modelo.puntuar import NOMBRE_EVENTO, PuntuacionError, dir_predicciones, puntuar
from basecards.soporte.pipeline_e3 import comparar_curva_esperada
from basecards.soporte.predicciones import cargar_predicciones
from basecards.soporte.predicciones.esquema import validar_esquema_predicciones

log = logging.getLogger("basecards.modelo.demo")


def _ok(estado: dict | None) -> bool:
    return bool(estado and estado.get("ok"))


def demo(
    corte: int,
    *,
    csv: str | Path | None = None,
    dir_cortes: str | Path | None = None,
    dir_modelos: str | Path | None = None,
    dir_salida: str | Path | None = None,
) -> dict[str, Any]:
    """Recorre E1 → E2 → E3 y devuelve un resumen por etapa."""
    t0 = time.perf_counter()
    if csv:
        manifiesto = ingerir_csv(csv, corte, dir_cortes=dir_cortes, validar=True).manifiesto
    else:
        manifiesto = leer_manifiesto(corte, dir_cortes=dir_cortes)
    e1 = {
        "dictamen": (manifiesto.get("validacion") or {}).get("dictamen"),
        "filas": manifiesto.get("filas"),
    }

    evento = puntuar(
        corte,
        dir_cortes=dir_cortes,
        dir_modelos=dir_modelos,
        dir_salida=dir_salida,
        transporte=True,
    )
    r = evento["resumen"]
    e2 = {
        "version_modelo": evento["version_modelo"],
        "filas_predicciones": r["filas_predicciones"],
        "pct_fuera_filas_nuevas": {
            ind: v["pct_fuera_de_intervalo_filas_nuevas"] for ind, v in r["por_indicador"].items()
        },
        "postgres": evento.get("postgres"),
        "redis": evento.get("redis"),
    }

    # E3: el evento que dispararía al Agente de Soporte y las predicciones por el mismo transporte
    if _ok(evento.get("redis")):
        recibidos = persistencia.leer_eventos(os.environ["REDIS_URL"])
        recibido = next(e for e in recibidos if e["id"] == evento["redis"]["id"])
        origen_evento = "redis"
    else:
        salida = dir_predicciones(corte, dir_salida)
        recibido = json.loads((salida / NOMBRE_EVENTO).read_text(encoding="utf-8"))
        origen_evento = "json"
    if _ok(evento.get("postgres")):
        fuente, pred = "postgres", cargar_predicciones(corte, fuente="postgres")
    else:
        fuente = "parquet"
        pred = pd.read_parquet(dir_predicciones(corte, dir_salida) / "predicciones.parquet")
        validar_esquema_predicciones(pred)
    hallazgos = comparar_curva_esperada(predicciones=pred)
    e3 = {
        "evento": origen_evento,
        "corte_evento": recibido["corte_id"],
        "fuente_predicciones": fuente,
        "hallazgos_k01": len(hallazgos),
        "por_severidad": dict(Counter(h.severidad for h in hallazgos)),
    }
    return {
        "corte": int(corte),
        "E1": e1,
        "E2": e2,
        "E3": e3,
        "duracion_s": round(time.perf_counter() - t0, 1),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="basecards.modelo.demo", description="Demo E1 → E2 → E3")
    p.add_argument("--corte", type=int, default=int(os.environ.get("FECHA_CORTE") or 202609))
    p.add_argument("--csv", default=None, help="CSV del corte (si no, usa el Parquet ya ingerido)")
    p.add_argument("--dir-cortes", default=None)
    p.add_argument("--dir-modelos", default=None)
    p.add_argument("--dir-salida", default=None)
    args = p.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        res = demo(
            args.corte,
            csv=args.csv,
            dir_cortes=args.dir_cortes,
            dir_modelos=args.dir_modelos,
            dir_salida=args.dir_salida,
        )
    except (PuntuacionError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
