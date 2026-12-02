"""Cómo habla la página E5 con el Copiloto.

Con login, todo va a la API con el token del usuario (`/copiloto`, RP-03): el portal no corre
el grafo ni manda `user_id`, roles ni área. En modo local (`PORTAL_SIN_LOGIN=1`) no hay Ollama:
la página responde con un texto de prueba, sin cifras.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote
from uuid import uuid4

import streamlit as st

from basecards.copiloto.confianza import CONFIANZA_MIN
from basecards.portal.cliente import ClienteAPI, SesionExpirada, SinPermiso
from basecards.portal.sesion import Usuario, sin_login

MENSAJE_SIN_MODELO = "El modelo no está disponible. Revisa la VPN/servidor"
TOPE_PREGUNTA = 2000
NODOS = ("triage", "analisis", "reporte", "cierre")
ETIQUETA_PASO = {
    "triage": "Triage",
    "analisis": "Análisis",
    "reporte": "Reporte",
    "cierre": "Cierre",
}
ESTADOS = {
    "en_proceso": ("En proceso", "cielo"),
    "fuera_de_alcance": ("Fuera de alcance", "gris"),
    "listo": ("Listo", "menta"),
    "esperando_aprobacion": ("Requiere revisión humana", "durazno"),
    "entregado": ("Entregado", "menta"),
    "rechazado": ("Rechazado", "rosa"),
    "error": ("Error", "rosa"),
}
TONOS_RIESGO = {"bajo": "menta", "medio": "durazno", "alto": "rosa", "critico": "rosa"}
TONOS_ACCION = {
    "escalar": "rosa",
    "recortar": "durazno",
    "ajustar": "cielo",
    "monitorear": "menta",
}
_MEMO_PRUEBA = "Respuesta de prueba. No salió de una herramienta."


class ErrorCopiloto(Exception):
    """La acción no se pudo hacer; `str(e)` es el motivo para mostrarlo tal cual."""


class Backend(Protocol):
    def listar(self) -> list[dict[str, Any]]: ...

    def preguntar(self, pregunta: str, thread_id: str | None = None) -> dict[str, Any]: ...

    def estado(self, thread_id: str) -> dict[str, Any]: ...

    def llamada(self, thread_id: str, llamada_id: str) -> dict[str, Any]: ...

    def olvidar(self) -> None: ...


class BackendAPI:
    """`/copiloto` de la API con el token del usuario."""

    def __init__(self, api: ClienteAPI) -> None:
        self.api = api

    def _pedir(self, metodo: str, ruta: str, **kwargs: Any) -> Any:
        try:
            respuesta = self.api.pedir(metodo, ruta, **kwargs)
        except (SesionExpirada, SinPermiso):
            raise
        except Exception as exc:
            raise ErrorCopiloto(f"La API del Copiloto no respondió: {exc}") from exc
        if respuesta.status_code == 503:
            raise ErrorCopiloto(MENSAJE_SIN_MODELO)
        if respuesta.status_code >= 400:
            try:
                detalle = respuesta.json().get("detail")
            except ValueError:
                detalle = None
            raise ErrorCopiloto(str(detalle or respuesta.reason_phrase))
        if respuesta.status_code == 204 or not respuesta.content:
            return None
        return respuesta.json()

    def listar(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/copiloto/sesiones")

    def preguntar(self, pregunta: str, thread_id: str | None = None) -> dict[str, Any]:
        cuerpo: dict[str, Any] = {"pregunta": pregunta}
        if thread_id:
            cuerpo["thread_id"] = thread_id
        return self._pedir("POST", "/copiloto/preguntar", json=cuerpo)

    def estado(self, thread_id: str) -> dict[str, Any]:
        return self._pedir("GET", "/copiloto/sesiones/" + quote(thread_id, safe=""))

    def llamada(self, thread_id: str, llamada_id: str) -> dict[str, Any]:
        ruta = "/copiloto/sesiones/" + quote(thread_id, safe="")
        return self._pedir("GET", f"{ruta}/llamadas/{quote(llamada_id, safe='')}")

    def olvidar(self) -> None:
        self._pedir("DELETE", "/copiloto/preferencias")


class BackendLocal:
    """Texto de prueba en el proceso del portal. No llama al modelo ni inventa cifras."""

    def __init__(self) -> None:
        self._filas: dict[str, dict[str, Any]] = {}

    def listar(self) -> list[dict[str, Any]]:
        filas = [self._vista_lista(fila) for fila in self._filas.values()]
        filas.sort(key=lambda fila: str(fila.get("actualizado") or ""), reverse=True)
        return filas

    def preguntar(self, pregunta: str, thread_id: str | None = None) -> dict[str, Any]:
        hilo = thread_id or f"local:{uuid4()}:copiloto"
        ahora = datetime.now(UTC).isoformat(timespec="seconds")
        previo = self._filas.get(hilo)
        self._filas[hilo] = {
            "thread_id": hilo,
            "titulo": pregunta.strip()[:80],
            "estado": "listo",
            "paso": "cierre",
            "avance": [],
            "pasos_usados": 0,
            "salida": _salida_prueba(),
            "aprobacion_id": None,
            "error": None,
            "creado": (previo or {}).get("creado") or ahora,
            "actualizado": ahora,
        }
        return {"thread_id": hilo, "run_id": "prueba", "estado": "listo"}

    def estado(self, thread_id: str) -> dict[str, Any]:
        fila = self._filas.get(thread_id)
        if fila is None:
            raise ErrorCopiloto("No encontrado")
        return {
            "thread_id": fila["thread_id"],
            "estado": fila["estado"],
            "paso": fila["paso"],
            "avance": [],
            "pasos_usados": fila["pasos_usados"],
            "salida": fila["salida"],
            "aprobacion_id": fila["aprobacion_id"],
            "error": fila["error"],
        }

    def llamada(self, thread_id: str, llamada_id: str) -> dict[str, Any]:
        raise ErrorCopiloto("No hay llamadas en una respuesta de prueba.")

    def olvidar(self) -> None:
        return None

    @staticmethod
    def _vista_lista(fila: dict[str, Any]) -> dict[str, Any]:
        return {
            "thread_id": fila["thread_id"],
            "titulo": fila["titulo"],
            "estado": fila["estado"],
            "creado": fila["creado"],
            "actualizado": fila["actualizado"],
        }


def _salida_prueba() -> dict[str, Any]:
    return {
        "prueba": True,
        "evidencia": [],
        "drivers": [],
        "borrador_memo": _MEMO_PRUEBA,
        "requiere_revision_humana": False,
    }


@st.cache_resource
def backend_local() -> BackendLocal:
    """Un backend de prueba por proceso del portal."""
    return BackendLocal()


def backend_para(usuario: Usuario) -> Backend:
    """API con el token del usuario; en modo local, la respuesta de prueba."""
    if sin_login():
        return backend_local()
    return BackendAPI(ClienteAPI(usuario.token))


def etiqueta(fila: dict[str, Any]) -> str:
    """Cómo se ve una conversación en el selector: título, estado y hora."""
    estado = ESTADOS.get(fila.get("estado"), (fila.get("estado"), "gris"))[0]
    hora = str(fila.get("actualizado") or "")[:16].replace("T", " ")
    titulo = fila.get("titulo") or "Conversación"
    return f"{titulo} · {estado} · {hora}"


def etiqueta_paso(paso: str | None) -> str:
    return ETIQUETA_PASO.get(paso or "", paso or "Iniciando")


def avance_de_paso(paso: str | None) -> float:
    """Fracción de la barra. El índice no publica nodos intermedios: manda `paso`."""
    if paso not in NODOS:
        return 0.08
    return (NODOS.index(paso) + 1) / (len(NODOS) + 1)


def vista_salida(salida: dict[str, Any] | None) -> dict[str, Any]:
    """Filas de evidencia y drivers. Sin evidencia no hay cifras que mostrar."""
    datos = salida or {}
    evidencia = [
        {
            "Herramienta": item.get("herramienta", ""),
            "Cifra": item.get("cifra", ""),
            "Llamada": item.get("llamada_id", ""),
        }
        for item in datos.get("evidencia") or []
        if isinstance(item, dict)
    ]
    drivers = [
        {"Feature": item.get("feature", ""), "Contribución": item.get("contribucion")}
        for item in datos.get("drivers") or []
        if isinstance(item, dict)
    ]
    return {"evidencia": evidencia, "drivers": drivers, "hay_evidencia": bool(evidencia)}


def _numero(valor: Any) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def chips_de(detalle: dict[str, Any]) -> list[tuple[str, str]]:
    """Chips de estado. Riesgo, acción y confianza baja solo si hay evidencia."""
    salida = detalle.get("salida") if isinstance(detalle.get("salida"), dict) else {}
    estado = str(detalle.get("estado") or "")
    nombre, tono = ESTADOS.get(estado, (estado or "Sin estado", "gris"))
    if estado == "rechazado" and salida.get("rechazado_por"):
        nombre = f"Rechazado por {salida['rechazado_por']}"
    pares = [(nombre, tono)]
    if salida.get("prueba"):
        pares.append(("Respuesta de prueba", "durazno"))
    if not vista_salida(salida)["hay_evidencia"]:
        return pares
    riesgo = salida.get("nivel_riesgo")
    if isinstance(riesgo, str) and riesgo in TONOS_RIESGO:
        pares.append((riesgo, TONOS_RIESGO[riesgo]))
    accion = salida.get("accion_sugerida")
    if isinstance(accion, str) and accion in TONOS_ACCION:
        pares.append((accion, TONOS_ACCION[accion]))
    confianza = salida.get("confianza")
    if _numero(confianza) and confianza < CONFIANZA_MIN:
        pares.append(("Confianza baja", "durazno"))
    return pares


def kpis_de(salida: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """Rentabilidad y confianza tal como las devolvió la API. Vacío sin evidencia."""
    datos = salida or {}
    if not vista_salida(datos)["hay_evidencia"]:
        return []
    filas: list[tuple[str, str, str]] = []
    rentabilidad = datos.get("rentabilidad_esperada")
    if rentabilidad not in (None, ""):
        filas.append(("Rentabilidad", str(rentabilidad), "citada en la evidencia"))
    if _numero(datos.get("confianza")):
        filas.append(("Confianza", str(datos["confianza"]), "calculada por código"))
    return filas
