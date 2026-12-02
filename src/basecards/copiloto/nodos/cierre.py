"""Nodo Cierre del Copiloto: validación, marcadores y revisión humana, sin LLM.

Reporte ya intentó el JSON dos veces. Si no llegó una salida, o si la que
llegó no cita llamadas reales, este nodo no vuelve a preguntarle al modelo:
deja ``requiere_revision_humana`` y sustituye ``{{m.*}}`` solo cuando cada
marcador tiene una cifra en el registro de llamadas.
"""

from __future__ import annotations

from typing import Any

from basecards.copiloto.confianza import calcular_confianza, indice_de_cifras
from basecards.copiloto.esquema import EsquemaError, validar_salida, validar_salida_conversacional
from basecards.copiloto.estado import EstadoCopiloto
from basecards.copiloto.nodos.reporte import error_memo
from basecards.copiloto.nodos.triage import NodoEstado
from basecards.plataforma.config import Settings, obtener_settings
from basecards.presentaciones.marcadores import MarcadorError, parsear, render_marcadores

MOTIVO_OK = "ok"


def nodo_cierre(settings: Settings | None = None) -> NodoEstado:
    """Devuelve el nodo que cierra en código la salida del Reporte."""
    cfg = settings or obtener_settings()
    umbral = float(cfg.confianza_min)
    max_pasos = int(cfg.max_pasos_react)

    def _nodo(estado: EstadoCopiloto) -> dict[str, Any]:
        if (estado.get("triage") or {}).get("tipo") == "exploracion_cubo":
            return _cierre_exploracion(estado)
        salida = estado.get("salida")
        pasos = int(estado.get("pasos_usados") or 0)
        previa = bool(estado.get("requiere_revision_humana"))
        if not isinstance(salida, dict):
            return _cierre_rechazado(
                None,
                confianza_llm=None,
                esquema_invalido=True,
                previa=previa,
                pasos=pasos,
                max_pasos=max_pasos,
                umbral=umbral,
            )
        try:
            validar_salida(salida)
        except EsquemaError:
            return _cierre_rechazado(
                salida,
                confianza_llm=_numero_llm(salida.get("confianza")),
                esquema_invalido=True,
                previa=previa,
                pasos=pasos,
                max_pasos=max_pasos,
                umbral=umbral,
                llamadas=list(estado.get("llamadas") or []),
            )
        confianza_llm = _numero_llm(salida.get("confianza"))
        memo_error = error_memo(salida.get("borrador_memo"))
        resultado = calcular_confianza(
            salida.get("evidencia"),
            estado.get("llamadas"),
            memo=str(salida.get("borrador_memo") or ""),
            rentabilidad=salida.get("rentabilidad_esperada"),
            confianza_llm=confianza_llm,
            llm_pide_revision=salida.get("requiere_revision_humana") is True,
            pasos_usados=pasos,
            max_pasos=max_pasos,
            umbral=umbral,
        )
        motivos = list(resultado.motivos)
        if memo_error:
            motivos.append("memo_invalido")
        publicar = memo_error is None and "evidencia_invalida" not in motivos
        nueva = dict(salida)
        if publicar:
            try:
                nueva = _sustituir(nueva, list(estado.get("llamadas") or []))
            except MarcadorError:
                motivos.append("evidencia_invalida")
                publicar = False
                nueva = dict(salida)
        if previa and "revision_previa" not in motivos:
            motivos.append("revision_previa")
        revision = resultado.requiere_revision_humana or not publicar or previa
        nueva["confianza"] = resultado.confianza
        nueva["requiere_revision_humana"] = revision
        return {
            "salida": nueva,
            "requiere_revision_humana": revision,
            "confianza_llm": confianza_llm,
            "motivo_cierre": ",".join(motivos) if motivos else MOTIVO_OK,
        }

    return _nodo


def _cierre_exploracion(estado: EstadoCopiloto) -> dict[str, Any]:
    """Publica el texto del panorama. No recalcula confianza ni pide revisión.

    La bandera que haya dejado Análisis (por ejemplo, evidencia vacía) no se
    hereda: esta ruta no es un dictamen.
    """
    return {
        "salida": _publicar_exploracion(estado.get("salida")),
        "requiere_revision_humana": False,
        "motivo_cierre": MOTIVO_OK,
    }


def _publicar_exploracion(salida: Any) -> dict[str, Any]:
    if isinstance(salida, dict):
        candidato = {k: v for k, v in salida.items() if k != "requiere_revision_humana"}
        candidato.setdefault("tipo", "exploracion_cubo")
        try:
            return validar_salida_conversacional(candidato)
        except EsquemaError:
            texto = candidato.get("respuesta_texto")
            if isinstance(texto, str) and texto.strip():
                return validar_salida_conversacional(
                    {"tipo": "exploracion_cubo", "respuesta_texto": texto.strip()}
                )
    return validar_salida_conversacional(
        {
            "tipo": "exploracion_cubo",
            "respuesta_texto": (
                "No pude resumir el cubo con la información que devolvió el análisis."
            ),
        }
    )


def _cierre_rechazado(
    salida: dict[str, Any] | None,
    *,
    confianza_llm: float | None,
    esquema_invalido: bool,
    previa: bool,
    pasos: int,
    max_pasos: int,
    umbral: float,
    llamadas: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    resultado = calcular_confianza(
        (salida or {}).get("evidencia") if isinstance(salida, dict) else None,
        llamadas,
        confianza_llm=confianza_llm,
        llm_pide_revision=bool(salida and salida.get("requiere_revision_humana") is True),
        pasos_usados=pasos,
        max_pasos=max_pasos,
        esquema_invalido=esquema_invalido,
        umbral=umbral,
    )
    motivos = list(resultado.motivos)
    if previa:
        motivos.append("revision_previa")
    cuerpo = dict(salida) if isinstance(salida, dict) else None
    if cuerpo is not None and "confianza" in cuerpo:
        cuerpo["confianza"] = resultado.confianza
        cuerpo["requiere_revision_humana"] = True
    return {
        "salida": cuerpo,
        "requiere_revision_humana": True,
        "confianza_llm": confianza_llm,
        "motivo_cierre": ",".join(motivos) if motivos else "esquema_invalido",
    }


def _sustituir(salida: dict[str, Any], llamadas: list[dict[str, Any]]) -> dict[str, Any]:
    """Cambia cada marcador por la cifra de la llamada que lo respalda."""
    indice = indice_de_cifras(llamadas)
    nueva = dict(salida)
    nueva["borrador_memo"] = _render(str(salida.get("borrador_memo") or ""), indice, None)
    rentabilidad = salida.get("rentabilidad_esperada")
    if isinstance(rentabilidad, str):
        nueva["rentabilidad_esperada"] = _render(rentabilidad, indice, None)
    evidencia: list[dict[str, Any]] = []
    for item in salida.get("evidencia") or []:
        copia = dict(item)
        cifra = copia.get("cifra")
        if isinstance(cifra, str):
            real = indice.id_real(str(copia.get("llamada_id") or ""))
            copia["cifra"] = _render(cifra, indice, real)
        evidencia.append(copia)
    nueva["evidencia"] = evidencia
    return nueva


def _render(texto: str, indice: Any, llamada_real: str | None) -> str:
    metricas: dict[str, float] = {}
    for marcador in parsear(texto):
        valor = indice.valor(marcador.metrica, marcador.cohorte, marcador.mob, llamada_real)
        if valor is None:
            raise MarcadorError(f"el marcador {marcador.texto} no tiene cifra en las llamadas")
        metricas[marcador.texto] = valor
    if not metricas:
        return texto
    return render_marcadores(texto, metricas)


def _numero_llm(valor: Any) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return float(valor)


__all__ = ["MOTIVO_OK", "nodo_cierre"]
