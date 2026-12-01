"""Confianza del Copiloto y bandera de revisión humana (Manual §5.6, RC-04).

La fórmula es la del manual:

    confianza = 0.4·evidencia_cuantitativa + 0.3·similitud + 0.3·consistencia

En Soporte esos términos salen de la regla, la desviación K-01 y el incidente
más parecido. El Copiloto no tiene hallazgos ni ``incidentes_buscar_similares``
en su catálogo, así que el mapeo de esta etapa es:

- ``evidencia_cuantitativa``: proporción de ``evidencia[]`` cuya ``llamada_id``
  existe en ``llamadas`` y cuya ``cifra``, si es un marcador ``{{m.*}}``, se
  resuelve en el resultado de esa misma llamada. Sin evidencias, 0.
- ``similitud``: 0. No se inventa un parecido con incidentes que este agente
  no busca. Con evidencia y consistencia en 1 el tope es 0.7, por encima de
  ``CONFIANZA_MIN``.
- ``consistencia``: 1 si cada ``evidencia.herramienta`` coincide con la llamada
  citada y todos los marcadores del memo, de la rentabilidad y de las cifras
  se resuelven sin dos valores distintos para la misma clave. 0.5 si hay
  llamadas válidas pero falta un marcador o el nombre de la herramienta no
  coincide. 0 si no queda evidencia válida.

El número que escribe el modelo no entra en la fórmula. Se guarda aparte.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from basecards.copiloto.herramientas.comun import ids_de_llamadas
from basecards.presentaciones.marcadores import Marcador, MarcadorError, parsear

CONFIANZA_MIN = 0.6

#: Columnas de las tablas del cubo que no son una métrica citable.
_COLUMNAS_ESTRUCTURA = frozenset(
    {"MOB", "mob", "VINTAGE", "vintage", "cohortes", "cuentas", "llamada_id"}
)


@dataclass
class IndiceCifras:
    """Cifras leídas de ``llamadas`` y el id real de cada cita."""

    ids: dict[str, str] = field(default_factory=dict)
    herramientas: dict[str, str] = field(default_factory=dict)
    valores: dict[tuple[str, str, str, int], float] = field(default_factory=dict)
    conflictos: set[tuple[str, str, str, int]] = field(default_factory=set)

    def id_real(self, llamada_id: str) -> str | None:
        return self.ids.get(str(llamada_id))

    def valor(
        self,
        metrica: str,
        cohorte: str,
        mob: int,
        llamada_real: str | None = None,
    ) -> float | None:
        """Un solo número para esa clave, o ``None`` si falta o se contradice."""
        if llamada_real is not None:
            clave = (llamada_real, metrica, cohorte, mob)
            if clave in self.conflictos:
                return None
            return self.valores.get(clave)
        vistos: list[float] = []
        for (real, met, coh, m), valor in self.valores.items():
            if (real, met, coh, m) in self.conflictos:
                continue
            if met == metrica and coh == cohorte and m == mob:
                vistos.append(valor)
        distintos = {round(valor, 6) for valor in vistos}
        if len(distintos) != 1:
            return None
        return vistos[0]


@dataclass(frozen=True)
class ResultadoConfianza:
    """Confianza recalculada y los motivos por los que haría falta un analista."""

    confianza: float
    evidencia_cuantitativa: float
    similitud: float
    consistencia: float
    requiere_revision_humana: bool
    motivos: tuple[str, ...]
    confianza_llm: float | None = None


def indice_de_cifras(llamadas: Sequence[Mapping[str, Any]] | None) -> IndiceCifras:
    """Arma el índice de cifras a partir del registro de llamadas.

    Acepta el JSON de ``resultado`` (o el dict, en pruebas). Si el loop lo
    recortó a 500 caracteres, el JSON ya no cierra y esa llamada no aporta
    cifras: el cierre no completa el número a mano.
    """
    indice = IndiceCifras(ids=ids_de_llamadas(llamadas or []))
    for llamada in llamadas or []:
        if not isinstance(llamada, Mapping):
            continue
        real = str(llamada.get("id"))
        herramienta = llamada.get("herramienta")
        if isinstance(herramienta, str):
            indice.herramientas[real] = herramienta
        datos = _objeto(llamada.get("resultado"))
        if datos is None:
            continue
        llave = _llave(datos, llamada.get("argumentos"))
        if isinstance(datos.get("por_mob"), list) and isinstance(datos.get("columnas"), list):
            _indexar_tabla(indice, real, llave, datos["columnas"], datos["por_mob"])
        if isinstance(datos.get("serie"), list) and datos.get("indicador"):
            columnas = datos.get("columnas")
            if not isinstance(columnas, list):
                columnas = ["MOB", str(datos["indicador"]), "cohortes"]
            _indexar_tabla(indice, real, llave, columnas, datos["serie"])
        if isinstance(datos.get("filas"), list) and isinstance(datos.get("columnas"), list):
            _indexar_tabla(indice, real, llave, datos["columnas"], datos["filas"])
    return indice


def calcular_confianza(
    evidencia: Sequence[Mapping[str, Any]] | None,
    llamadas: Sequence[Mapping[str, Any]] | None,
    *,
    memo: str = "",
    rentabilidad: Any = None,
    confianza_llm: float | None = None,
    llm_pide_revision: bool = False,
    pasos_usados: int = 0,
    max_pasos: int = 8,
    esquema_invalido: bool = False,
    umbral: float = CONFIANZA_MIN,
) -> ResultadoConfianza:
    """Recalcula la confianza. ``confianza_llm`` no entra en la cuenta."""
    items = [item for item in (evidencia or []) if isinstance(item, Mapping)]
    indice = indice_de_cifras(llamadas)
    textos = [memo] if isinstance(memo, str) else []
    if isinstance(rentabilidad, str):
        textos.append(rentabilidad)

    cuantitativa = _evidencia_cuantitativa(items, indice)
    consistencia = _consistencia(items, indice, textos)
    similitud = 0.0
    confianza = round(0.4 * cuantitativa + 0.3 * similitud + 0.3 * consistencia, 4)
    invalida = _evidencia_invalida(items, indice, textos)
    pasos_agotados = pasos_usados >= max_pasos
    revision = requiere_revision_humana(
        confianza=confianza,
        umbral=umbral,
        llm_pide_revision=llm_pide_revision,
        pasos_agotados=pasos_agotados,
        esquema_invalido=esquema_invalido,
        evidencia_invalida=invalida,
    )
    motivos: list[str] = []
    if llm_pide_revision:
        motivos.append("llm_pide_revision")
    if confianza < umbral:
        motivos.append("confianza_bajo_umbral")
    if pasos_agotados:
        motivos.append("pasos_agotados")
    if esquema_invalido:
        motivos.append("esquema_invalido")
    if invalida:
        motivos.append("evidencia_invalida")
    return ResultadoConfianza(
        confianza=confianza,
        evidencia_cuantitativa=round(cuantitativa, 4),
        similitud=similitud,
        consistencia=round(consistencia, 4),
        requiere_revision_humana=revision,
        motivos=tuple(motivos),
        confianza_llm=confianza_llm,
    )


def requiere_revision_humana(
    *,
    confianza: float,
    umbral: float = CONFIANZA_MIN,
    llm_pide_revision: bool = False,
    pasos_agotados: bool = False,
    esquema_invalido: bool = False,
    evidencia_invalida: bool = False,
) -> bool:
    """La bandera la decide el código, no el booleano que haya escrito el modelo."""
    return bool(
        llm_pide_revision
        or confianza < umbral
        or pasos_agotados
        or esquema_invalido
        or evidencia_invalida
    )


def _evidencia_cuantitativa(items: Sequence[Mapping[str, Any]], indice: IndiceCifras) -> float:
    if not items:
        return 0.0
    validos = sum(1 for item in items if _item_cuantitativo(item, indice))
    return validos / len(items)


def _item_cuantitativo(item: Mapping[str, Any], indice: IndiceCifras) -> bool:
    real = indice.id_real(str(item.get("llamada_id") or ""))
    if real is None:
        return False
    cifra = item.get("cifra")
    if not isinstance(cifra, str):
        return real is not None and "cifra" not in item
    marcadores = _marcadores(cifra)
    if marcadores is None:
        return False
    return all(
        indice.valor(marcador.metrica, marcador.cohorte, marcador.mob, real) is not None
        for marcador in marcadores
    )


def _consistencia(
    items: Sequence[Mapping[str, Any]],
    indice: IndiceCifras,
    textos: Sequence[str],
) -> float:
    validos = [
        item for item in items if indice.id_real(str(item.get("llamada_id") or "")) is not None
    ]
    if not validos:
        return 0.0
    if _hay_desajuste(validos, indice, textos):
        return 0.5
    return 1.0


def _hay_desajuste(
    validos: Sequence[Mapping[str, Any]],
    indice: IndiceCifras,
    textos: Sequence[str],
) -> bool:
    for item in validos:
        real = indice.id_real(str(item.get("llamada_id") or ""))
        if item.get("herramienta") != indice.herramientas.get(real or ""):
            return True
        if not _texto_resuelto(item.get("cifra"), indice, real):
            return True
    return any(not _texto_resuelto(texto, indice, None) for texto in textos)


def _evidencia_invalida(
    items: Sequence[Mapping[str, Any]],
    indice: IndiceCifras,
    textos: Sequence[str],
) -> bool:
    if any(indice.id_real(str(item.get("llamada_id") or "")) is None for item in items):
        return True
    for item in items:
        real = indice.id_real(str(item.get("llamada_id") or ""))
        if not _texto_resuelto(item.get("cifra"), indice, real):
            return True
    return any(not _texto_resuelto(texto, indice, None) for texto in textos)


def _texto_resuelto(texto: Any, indice: IndiceCifras, llamada_real: str | None) -> bool:
    if not isinstance(texto, str):
        return texto is None or isinstance(texto, (int, float)) and not isinstance(texto, bool)
    marcadores = _marcadores(texto)
    if marcadores is None:
        return False
    return all(
        indice.valor(marcador.metrica, marcador.cohorte, marcador.mob, llamada_real) is not None
        for marcador in marcadores
    )


def _marcadores(texto: str) -> list[Marcador] | None:
    try:
        return parsear(texto)
    except MarcadorError:
        return None


def _objeto(resultado: Any) -> dict[str, Any] | None:
    if isinstance(resultado, dict):
        return resultado
    if not isinstance(resultado, str):
        return None
    texto = resultado.strip()
    if texto.endswith("..."):
        return None
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return None
    if isinstance(datos, dict):
        return datos
    return None


def _llave(datos: Mapping[str, Any], argumentos: Any) -> dict[str, Any]:
    if isinstance(datos.get("llave"), dict):
        return datos["llave"]
    if isinstance(argumentos, dict) and isinstance(argumentos.get("llave"), dict):
        return argumentos["llave"]
    return {}


def _indexar_tabla(
    indice: IndiceCifras,
    real: str,
    llave: Mapping[str, Any],
    columnas: Sequence[Any],
    filas: Sequence[Any],
) -> None:
    nombres = [str(columna) for columna in columnas]
    bajos = [nombre.lower() for nombre in nombres]
    if "mob" not in bajos:
        return
    for fila in filas:
        if not isinstance(fila, (list, tuple)) or len(fila) != len(nombres):
            continue
        mob = _entero(fila[bajos.index("mob")])
        if mob is None:
            continue
        cohorte = _cohorte(llave, nombres, fila)
        for nombre, valor in zip(nombres, fila, strict=True):
            if nombre.lower() in _COLUMNAS_ESTRUCTURA:
                continue
            numero = _numero(valor)
            if numero is None:
                continue
            _anotar(indice, real, nombre, cohorte, mob, numero)


def _cohorte(llave: Mapping[str, Any], columnas: Sequence[str], fila: Sequence[Any]) -> str:
    bajos = [columna.lower() for columna in columnas]
    if "vintage" in bajos:
        valor = fila[bajos.index("vintage")]
        if valor not in (None, ""):
            return str(valor)
    vintage = llave.get("VINTAGE")
    if vintage not in (None, ""):
        return str(vintage)
    return "todas"


def _anotar(
    indice: IndiceCifras,
    real: str,
    metrica: str,
    cohorte: str,
    mob: int,
    valor: float,
) -> None:
    clave = (real, metrica, cohorte, mob)
    previo = indice.valores.get(clave)
    if previo is None:
        indice.valores[clave] = valor
        return
    if abs(previo - valor) > 1e-9:
        indice.conflictos.add(clave)
        indice.valores.pop(clave, None)


def _numero(valor: Any) -> float | None:
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, (int, float)):
        if isinstance(valor, float) and math.isnan(valor):
            return None
        return float(valor)
    if isinstance(valor, str):
        try:
            return float(valor)
        except ValueError:
            return None
    if hasattr(valor, "item"):
        try:
            return float(valor.item())
        except (TypeError, ValueError):
            return None
    return None


def _entero(valor: Any) -> int | None:
    numero = _numero(valor)
    if numero is None:
        return None
    return int(numero)


__all__ = [
    "CONFIANZA_MIN",
    "IndiceCifras",
    "ResultadoConfianza",
    "calcular_confianza",
    "indice_de_cifras",
    "requiere_revision_humana",
]
