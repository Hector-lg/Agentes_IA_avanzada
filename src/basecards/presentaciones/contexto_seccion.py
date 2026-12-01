"""Lo que cada sección le entrega al LLM: pocos marcadores, definidos, y hechos.

No calcula métricas: elige valores ya calculados y describe el orden de las
tablas y gráficas que produjo ``graficas_generar``.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from basecards.herramientas.marcadores import PATRON_MARCADOR, formatear_valor

MOBS_CLAVE = (6, 12, 24)
CUANTILES = {"q05": "límite inferior", "q50": "valor central", "q95": "límite superior"}


def _yaml(ruta: Path) -> dict[str, Any]:
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def etiquetas_skill(skill_ruta: Path) -> list[str]:
    """Nombres de catálogo; sus dígitos no son cifras."""
    schema = json.loads((skill_ruta / "schema.json").read_text(encoding="utf-8"))
    return [str(v) for valores in schema.get("catalogos", {}).values() for v in valores]


def _metricas_de(definicion: Mapping[str, Any], todas: set[str]) -> set[str]:
    nombres = {serie["metrica"] for serie in definicion.get("series", [])}
    bandas = {n for n in nombres if n.startswith(("q05_", "q50_", "q95_"))}
    nombres |= set(definicion.get("columnas", []))
    if definicion.get("indicador"):
        nombres.add(definicion["indicador"])
    return (nombres & todas) | bandas


def titulos_graficas(skill_ruta: Path) -> dict[str, str]:
    graficas = _yaml(skill_ruta / "charts.yaml").get("graficas", {})
    return {nombre: grafica.get("titulo", nombre) for nombre, grafica in graficas.items()}


def hechos_comparacion(
    skill_ruta: Path, recurso: str | None, metricas: Mapping[str, float | int]
) -> list[str]:
    """Dice si lo observado cae dentro, arriba o abajo de la banda en los MOB clave."""
    graficas = _yaml(skill_ruta / "charts.yaml").get("graficas", {})
    valores: dict[tuple[str, int], float] = {}
    for clave, valor in metricas.items():
        if match := PATRON_MARCADOR.fullmatch(str(clave)):
            valores[match["metrica"], int(match["mob"])] = float(valor)

    hechos: list[str] = []
    for nombre, grafica in graficas.items():
        series = grafica.get("series", [])
        bandas = {s["banda"]: s["metrica"] for s in series if s.get("banda")}
        observada = next((s["metrica"] for s in series if not s.get("banda")), None)
        if recurso not in (None, nombre) or not {"inferior", "superior"} <= set(bandas):
            continue
        comunes = sorted(
            mob
            for metrica, mob in valores
            if metrica == observada
            and (bandas["inferior"], mob) in valores
            and (bandas["superior"], mob) in valores
        )
        if not comunes:
            continue
        posiciones: dict[str, list[int]] = {}
        # En MOB 0 lo observado es cero por construcción: no dice nada del riesgo.
        for mob in ({comunes[-1], *MOBS_CLAVE} & set(comunes)) - {0}:
            observado = valores[observada, mob]
            if observado > valores[bandas["superior"], mob]:
                posicion = "por encima del intervalo esperado"
            elif observado < valores[bandas["inferior"], mob]:
                posicion = "por debajo del intervalo esperado"
            else:
                posicion = "dentro del intervalo esperado"
            posiciones.setdefault(posicion, []).append(mob)
        for posicion, mobs in posiciones.items():
            lista = ", ".join(f"MOB {mob}" for mob in sorted(mobs))
            hechos.append(f'En "{grafica.get("titulo", nombre)}" lo observado está {posicion} en {lista}.')
    return hechos


def marcadores_seccion(
    skill_ruta: Path, recurso: str | None, metricas: Mapping[str, float | int]
) -> dict[str, str]:
    """Marcadores relevantes (primer, intermedios y último MOB) con su descripción."""
    definiciones = _yaml(skill_ruta / "metrics.yaml").get("metricas", {})
    elegidas = set(definiciones)
    if recurso:
        graficas = _yaml(skill_ruta / "charts.yaml").get("graficas", {})
        # Una gráfica que compara cosechas no se describe con cifras de una sola:
        # el modelo concluía que el volumen era igual en todas.
        grafica = graficas.get(recurso, {})
        series = grafica.get("series", [])
        if series and all(serie.get("agrupacion") == ["VINTAGE"] for serie in series):
            return {}
        # La tabla fuera de intervalo habla de muchas cosechas: con las cifras de
        # una sola, el modelo las copiaba y describía otra cosa.
        if grafica.get("origen") == "modelo_curva_esperada":
            return {}
        elegidas = _metricas_de(graficas.get(recurso, {}), elegidas) or elegidas
    else:
        elegidas |= {
            match["metrica"]
            for clave in metricas
            if (match := PATRON_MARCADOR.fullmatch(str(clave)))
            and match["metrica"].startswith(("q50_", "q95_"))
        }

    encontrados = [
        (match, clave, valor)
        for clave, valor in metricas.items()
        if (match := PATRON_MARCADOR.fullmatch(str(clave))) and match["metrica"] in elegidas
    ]
    mobs = sorted({int(match["mob"]) for match, _, _ in encontrados})
    clave_mobs = {*mobs[:1], *mobs[-1:], *MOBS_CLAVE}
    resultado: dict[str, str] = {}
    for match, clave, valor in encontrados:
        if int(match["mob"]) not in clave_mobs:
            continue
        nombre = match["metrica"]
        if nombre.startswith(("q05_", "q50_", "q95_")):
            cuantil, indicador = nombre.split("_", 1)
            descripcion = f"{CUANTILES[cuantil]} esperado por el modelo para {indicador}"
        else:
            descripcion = definiciones.get(nombre, {}).get("descripcion", nombre)
        if match["cohorte"] == "todas":
            descripcion += " de la cartera completa (no de una estrategia ni de un segmento)"
        resultado[clave] = (
            f"{descripcion}, MOB {match['mob']}: {formatear_valor(valor, match['formato'])}"
        )
    return resultado


def _orden(nombres: list[str]) -> str:
    return ", ".join(nombres)


def _hecho_fuera_de_intervalo(
    rotulo: str, columnas: list[str], filas: list[list[Any]], textos: list[str]
) -> str:
    """Cuántas filas quedan arriba o abajo de la banda y cuál se desvía más."""
    observado, inferior, superior = (columnas.index(c) for c in ("observado", "q05", "q95"))
    arriba = [t for f, t in zip(filas, textos, strict=True) if f[observado] > f[superior]]
    abajo = [t for f, t in zip(filas, textos, strict=True) if f[observado] < f[inferior]]
    partes = [f"La tabla {rotulo} es de tasa NCL por segmento (cosecha / estrategia)."]
    # Un segmento que se repite por encima en varios MOB es una señal sostenida, más
    # relevante que una desviación grande en un solo MOB con cifras diminutas.
    sostenidos = [texto for texto, veces in Counter(arriba).most_common() if veces > 1]
    if sostenidos:
        partes.append(
            f"Hallazgo principal: {sostenidos[0]} está peor que lo esperado en varios MOB "
            "seguidos de la tabla; va en el título."
        )
    if arriba:
        partes.append(f"Peor que lo esperado (por encima), por ejemplo: {', '.join(arriba[:3])}.")
    if abajo:
        partes.append(f"Mejor que lo esperado (por debajo), por ejemplo: {', '.join(abajo[:3])}.")
    posicion = "por encima" if filas[0][observado] > filas[0][superior] else "por debajo"
    partes.append(f"La mayor desviación es {textos[0]}, {posicion} del intervalo.")
    partes.append(
        "Son solo ejemplos: no digas cuántas filas hay de cada tipo ni generalices a toda "
        "una estrategia lo que pasa en un segmento."
    )
    return " ".join(partes)


def hechos_seccion(
    recurso: str | None,
    graficas: list[Mapping[str, Any]],
    titulos: Mapping[str, str] | None = None,
) -> list[str]:
    """Frases deterministas sobre tablas y gráficas (nombres y orden, sin cifras)."""
    hechos: list[str] = []
    for resultado in graficas:
        nombre = resultado.get("grafica_id")
        datos = resultado.get("datos")
        rotulo = f'"{(titulos or {}).get(str(nombre), nombre)}"'
        if recurso not in (None, nombre) or not isinstance(datos, Mapping):
            continue
        if "tabla" in datos:
            columnas = datos["tabla"].get("columnas", [])
            filas = datos["tabla"].get("filas", [])
            textos = [
                " / ".join(str(v) for v in fila if isinstance(v, str)) for fila in filas
            ]
            if {"observado", "q05", "q95"} <= set(columnas) and filas:
                hechos.append(_hecho_fuera_de_intervalo(rotulo, columnas, filas, textos))
                continue
            for indice, columna in enumerate(columnas):
                numeros = [
                    (fila[indice], texto)
                    for fila, texto in zip(filas, textos, strict=True)
                    if isinstance(fila[indice], float)
                ]
                if len(numeros) > 1 and columna not in {"observado", "q05", "q50", "q95"}:
                    hechos.append(
                        f"En la tabla {rotulo}, columna {columna}: el mayor es {max(numeros)[1]} "
                        f"y el menor {min(numeros)[1]}."
                    )
            textos = textos[:3]
            if textos and all(textos):
                hechos.append(
                    f"En la tabla {rotulo}, las primeras filas en orden son: {_orden(textos)}."
                )
            elif not columnas or not filas:
                hechos.append(f"La tabla {rotulo} no tiene filas.")
        elif datos.get("series"):
            categorias = datos.get("categorias", [])
            valores = next(iter(datos["series"].values()))
            if len(valores) > 1 and len(valores) == len(categorias):
                pares = sorted(zip(valores, categorias, strict=True), reverse=True)
                for extremo, (valor, _) in (("más alto", pares[0]), ("más bajo", pares[-1])):
                    empatadas = [str(c) for v, c in pares if v == valor]
                    hechos.append(
                        f"En la gráfica {rotulo}, el valor {extremo} corresponde a "
                        f"{_orden(sorted(empatadas))}."
                    )
    return hechos


__all__ = [
    "etiquetas_skill",
    "hechos_comparacion",
    "hechos_seccion",
    "marcadores_seccion",
    "titulos_graficas",
]
