"""Portal de la plataforma Base Cards (servicio `dashboard`, Manual §3.3).

    streamlit run dashboard/app.py

Junta en una sola navegación el inicio (estado del corte y de los servicios) y los tableros del
MPDC. Cada tablero de `paginas/` sigue corriendo solo con `streamlit run`.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

PAGINAS = Path(__file__).parent / "paginas"

st.set_page_config(page_title="Base Cards", page_icon=":material/credit_card:", layout="wide")
st.navigation(
    {
        "Plataforma": [
            st.Page(PAGINAS / "inicio.py", title="Inicio", icon=":material/home:", default=True),
        ],
        "MPDC · curva esperada": [
            st.Page(
                PAGINAS / "mpdc_vintage.py",
                title="Curvas de vintage",
                icon=":material/show_chart:",
            ),
            st.Page(
                PAGINAS / "mpdc_rentabilidad.py",
                title="Riesgo × rentabilidad",
                icon=":material/scatter_plot:",
            ),
        ],
    }
).run()
