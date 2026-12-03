"""Monitoreo del modelo de IA: cálculos de la página para líderes y administradores.

Lee las llamadas que ``basecards.plataforma.metricas_llm`` guarda en el JSONL local (una por
petición al LLM) y arma lo que la página muestra: indicadores del periodo, la serie por hora o
por día y el desglose por agente y por modelo. La página solo acomoda estos resultados.

En modo local (``PORTAL_SIN_LOGIN=1``) y sin llamadas guardadas, la página usa ``ejemplo``:
datos inventados con la misma forma, marcados como ejemplo en pantalla.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from basecards.plataforma import metricas_llm

ZONA = "America/Mexico_City"
#: periodo → días hacia atrás (``None``: todo lo guardado).
PERIODOS: dict[str, int | None] = {
    "Últimas 24 horas": 1,
    "Últimos 7 días": 7,
    "Últimos 30 días": 30,
    "Todo": None,
}
NOMBRE_AGENTE = {
    "copiloto": "Copiloto",
    "soporte": "Soporte (tickets)",
    "presentaciones": "Presentaciones y documentos",
    "tarea": "Tareas en segundo plano",
}
NOMBRE_PRIORIDAD = {
    "copiloto": "Copiloto",
    "ticket": "Soporte (tickets)",
    "presentacion": "Presentaciones y documentos",
    "segundo_plano": "Tareas en segundo plano",
    "critico": "Tareas críticas",
}
COLUMNAS = [
    "fecha",
    "agente",
    "modelo",
    "tokens_entrada",
    "tokens_salida",
    "duracion_s",
    "error",
]


def nombre_agente(fila: dict[str, Any]) -> str:
    """Nombre para la pantalla: el agente si vino; si no, el de su prioridad."""
    agente = fila.get("agente")
    if agente:
        return NOMBRE_AGENTE.get(str(agente), str(agente).replace("_", " ").capitalize())
    prioridad = str(fila.get("prioridad") or "segundo_plano")
    return NOMBRE_PRIORIDAD.get(prioridad, prioridad.replace("_", " ").capitalize())


def desde_periodo(periodo: str, ahora: datetime | None = None) -> datetime | None:
    dias = PERIODOS.get(periodo)
    if dias is None:
        return None
    return (ahora or datetime.now(UTC)) - timedelta(days=dias)


def tabla(filas: list[dict[str, Any]]) -> pd.DataFrame:
    """Una fila por llamada, con la fecha en hora del centro de México y el error como bool."""
    if not filas:
        return pd.DataFrame(columns=COLUMNAS)
    df = pd.DataFrame(
        {
            "fecha": pd.to_datetime([f["fecha"] for f in filas], utc=True, format="ISO8601"),
            "agente": [nombre_agente(f) for f in filas],
            "modelo": [str(f.get("modelo") or "sin modelo") for f in filas],
            "tokens_entrada": [f.get("tokens_entrada") for f in filas],
            "tokens_salida": [f.get("tokens_salida") for f in filas],
            "duracion_s": [f.get("duracion_s") for f in filas],
            "error": [bool(f.get("error")) for f in filas],
        }
    )
    df["fecha"] = df["fecha"].dt.tz_convert(ZONA)
    for columna in ("tokens_entrada", "tokens_salida", "duracion_s"):
        df[columna] = pd.to_numeric(df[columna], errors="coerce")
    return df.sort_values("fecha", ignore_index=True)


def cargar(periodo: str, ahora: datetime | None = None) -> pd.DataFrame:
    """Las llamadas guardadas del periodo."""
    return tabla(metricas_llm.leer(desde=desde_periodo(periodo, ahora)))


def indicadores(df: pd.DataFrame) -> dict[str, float | int | None]:
    """Llamadas, tokens, latencia p50 y p95 (segundos) y tasa de error (0 a 1)."""
    llamadas = len(df)
    duraciones = df["duracion_s"].dropna() if llamadas else pd.Series(dtype=float)
    entrada = int(df["tokens_entrada"].fillna(0).sum()) if llamadas else 0
    salida = int(df["tokens_salida"].fillna(0).sum()) if llamadas else 0
    errores = int(df["error"].sum()) if llamadas else 0
    return {
        "llamadas": llamadas,
        "tokens_entrada": entrada,
        "tokens_salida": salida,
        "tokens_total": entrada + salida,
        "p50_s": float(duraciones.quantile(0.5)) if len(duraciones) else None,
        "p95_s": float(duraciones.quantile(0.95)) if len(duraciones) else None,
        "errores": errores,
        "tasa_error": errores / llamadas if llamadas else None,
    }


def _resumen(grupo: pd.DataFrame) -> pd.Series:
    datos = indicadores(grupo)
    return pd.Series(
        {
            "Llamadas": datos["llamadas"],
            "Tokens de entrada": datos["tokens_entrada"],
            "Tokens de salida": datos["tokens_salida"],
            "Tiempo típico (s)": datos["p50_s"],
            "Tiempo p95 (s)": datos["p95_s"],
            "Errores": datos["errores"],
        }
    )


def por_tiempo(df: pd.DataFrame, por_hora: bool) -> pd.DataFrame:
    """Llamadas, tokens y latencias por hora o por día (el índice es el inicio del intervalo)."""
    if df.empty:
        return pd.DataFrame()
    clave = df["fecha"].dt.floor("h") if por_hora else df["fecha"].dt.floor("D")
    serie = df.groupby(clave).apply(_resumen, include_groups=False)
    serie.index.name = "Hora" if por_hora else "Día"
    return serie


def llamadas_por_agente(df: pd.DataFrame, por_hora: bool) -> pd.DataFrame:
    """Llamadas por intervalo y agente, en formato largo para la gráfica de barras."""
    if df.empty:
        return pd.DataFrame(columns=["Intervalo", "Agente", "Llamadas"])
    clave = df["fecha"].dt.floor("h" if por_hora else "D").rename("Intervalo")
    conteo = df.groupby([clave, df["agente"].rename("Agente")]).size()
    return conteo.rename("Llamadas").reset_index()


def desglose(df: pd.DataFrame, columna: str) -> pd.DataFrame:
    """Resumen por ``agente`` o por ``modelo``, de más a menos llamadas, con su participación."""
    if df.empty:
        return pd.DataFrame()
    resumen = df.groupby(columna).apply(_resumen, include_groups=False)
    resumen = resumen.sort_values("Llamadas", ascending=False)
    total = resumen["Tokens de entrada"] + resumen["Tokens de salida"]
    resumen.insert(3, "Participación en tokens", total / total.sum() if total.sum() else 0.0)
    resumen.index.name = "Agente" if columna == "agente" else "Modelo"
    return resumen.reset_index()


def ejemplo(ahora: datetime | None = None, dias: int = 30, semilla: int = 7) -> list[dict]:
    """Llamadas inventadas con la forma del JSONL, para ver la página en modo local."""
    azar = random.Random(semilla)
    ahora = ahora or datetime.now(UTC)
    perfiles = [
        # agente, prioridad, modelo, peso, tokens de entrada, de salida, segundos
        ("copiloto", "copiloto", "qwen3.8:latest", 5, (900, 3500), (120, 600), (3, 14)),
        ("presentaciones", "presentacion", "qwen3.8:latest", 3, (1200, 2200), (150, 450), (4, 12)),
        ("soporte", "ticket", "qwen3.8:latest", 2, (700, 1800), (80, 300), (2, 8)),
        (None, "segundo_plano", "qwen3.5:9b", 1, (400, 1200), (60, 200), (1, 5)),
    ]
    pesos = [p[3] for p in perfiles]
    filas = []
    for dia in range(dias, -1, -1):
        base = (ahora - timedelta(days=dia)).replace(hour=0, minute=0, second=0, microsecond=0)
        habil = base.weekday() < 5
        for _ in range(azar.randint(25, 60) if habil else azar.randint(0, 8)):
            fecha = base + timedelta(hours=azar.randint(14, 25), minutes=azar.randint(0, 59))
            if fecha > ahora:
                continue
            agente, prioridad, modelo, _, ent, sal, seg = azar.choices(perfiles, pesos)[0]
            fallo = azar.random() < 0.03
            filas.append(
                {
                    "fecha": fecha.isoformat(timespec="seconds"),
                    "modelo": modelo,
                    "prioridad": prioridad,
                    "agente": agente,
                    "tokens_entrada": None if fallo else azar.randint(*ent),
                    "tokens_salida": None if fallo else azar.randint(*sal),
                    "duracion_s": round(azar.uniform(*seg) * (1 + azar.random() ** 6 * 3), 2),
                    "error": azar.choice(["ReadTimeout", "SemaforoTimeout"]) if fallo else None,
                }
            )
    return sorted(filas, key=lambda f: f["fecha"])


def miles(valor: float | None) -> str:
    """12345 → '12,345'; 1.5 millones → '1.5 M'."""
    if valor is None:
        return "Sin datos"
    if abs(valor) >= 1_000_000:
        return f"{valor / 1_000_000:,.1f} M"
    return f"{valor:,.0f}"


def segundos(valor: float | None) -> str:
    return "Sin datos" if valor is None else f"{valor:,.1f} s"


def porcentaje(valor: float | None) -> str:
    return "Sin datos" if valor is None else f"{valor:.1%}"


__all__ = [
    "PERIODOS",
    "cargar",
    "desglose",
    "ejemplo",
    "indicadores",
    "llamadas_por_agente",
    "miles",
    "nombre_agente",
    "por_tiempo",
    "porcentaje",
    "segundos",
    "tabla",
]
