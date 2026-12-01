"""E1 · Ingesta y validación del corte: qué archivo entró, con qué esquema y qué encontró la
validación determinista (reglas R, P, C y N del Agente de Soporte).

Corre dentro del portal. Lee `manifest.json` y `hallazgos_e1.json` de `data/cortes/{corte}/`
con `basecards.portal.resumen.publicado_e1`; no vuelve a correr la ingesta.
"""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from basecards.portal import estado, resumen, tema

ORDEN = {s: i for i, s in enumerate(estado.SEVERIDADES)}


def hallazgos(validacion: dict) -> pd.DataFrame:
    filas = [
        {
            "Regla": h["regla_id"],
            "Severidad": estado.NOMBRE_SEVERIDAD.get(h["severidad"], h["severidad"]),
            "Descripción": h["descripcion"],
            "Filas": int(h.get("filas_afectadas", 0)),
            "% filas": float(h.get("pct_filas", 0.0)),
            "Monto involucrado": float(h.get("monto_involucrado", 0.0)),
            "_orden": ORDEN.get(h["severidad"], len(ORDEN)),
        }
        for h in validacion.get("hallazgos") or []
    ]
    columnas = ["Regla", "Severidad", "Descripción", "Filas", "% filas", "Monto involucrado"]
    tabla = pd.DataFrame(filas, columns=[*columnas, "_orden"])
    return tabla.sort_values(["_orden", "Filas"], ascending=[True, False]).drop(columns="_orden")


cortes = estado.cortes_disponibles()
preferido = st.session_state.get("corte") or int(os.environ.get("FECHA_CORTE") or 0)
corte = preferido if preferido in cortes else (cortes[0] if cortes else preferido or 202609)
manifiesto, validacion = resumen.publicado_e1(corte)

st.title("Ingesta y validación")
if manifiesto is None:
    st.caption(f"Corte {corte}")
    st.info(
        f"El corte {corte} no se ha ingerido. Corre: "
        f"`python -m basecards.ingesta --csv <CSV del corte> --corte {corte} --validar`",
        icon=":material/hourglass_empty:",
    )
    st.stop()

fuente = manifiesto.get("fuente") or {}
st.caption(
    f"Corte {corte} · {fuente.get('archivo', '')} · ingerido "
    f"{manifiesto['creado'][:16].replace('T', ' ')} UTC en "
    f"{resumen.duracion(manifiesto.get('duracion_s'))}"
)
vintage, mob = manifiesto.get("vintage") or ["", ""], manifiesto.get("mob") or ["", ""]
tipos = manifiesto.get("tipos") or {}
dictamen = (validacion or {}).get("dictamen")
st.html(
    tema.kpis(
        [
            tema.kpi("Filas", f"{int(manifiesto['filas']):,}", f"{len(tipos)} columnas"),
            tema.kpi(
                "Cohortes",
                f"{int(manifiesto.get('cohortes', 0)):,}",
                f"VINTAGE {vintage[0]}–{vintage[1]}",
            ),
            tema.kpi("Meses en libros", f"{mob[0]}–{mob[1]}", "MOB mínimo y máximo"),
            tema.kpi(
                "Dictamen E1",
                str(dictamen or "sin validar").replace("_", " ").capitalize(),
                f"{len((validacion or {}).get('hallazgos') or [])} hallazgos",
            ),
        ]
    )
)

st.subheader("Hallazgos de la validación")
if validacion is None:
    st.warning(
        "El corte se ingirió sin la validación E1. Vuelve a correr la ingesta con `--validar`.",
        icon=":material/warning:",
    )
else:
    st.dataframe(
        hallazgos(validacion),
        hide_index=True,
        column_config={
            "% filas": st.column_config.NumberColumn(format="%.2f%%"),
            "Monto involucrado": st.column_config.NumberColumn(format="$%,.0f"),
            "Filas": st.column_config.NumberColumn(format="%,d"),
        },
    )
    st.caption(f"La validación corre {resumen.reglas_e1()} reglas; N-01 solo normaliza espacios.")

with st.expander("Esquema y huellas del corte"):
    st.dataframe(
        pd.DataFrame({"Columna": list(tipos), "Tipo": list(tipos.values())}), hide_index=True
    )
    parquet = manifiesto.get("parquet") or {}
    st.markdown(
        f"- CSV `{fuente.get('archivo', '')}`: {int(fuente.get('bytes', 0)) / 1e6:,.1f} MB, "
        f"SHA-256 `{fuente.get('sha256', '')}`\n"
        f"- Parquet `{parquet.get('ruta', '')}`: {int(parquet.get('bytes', 0)) / 1e6:,.1f} MB, "
        f"SHA-256 `{parquet.get('sha256', '')}`"
    )
