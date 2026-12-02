---
name: reporte-de-ganacias-por-cohorte-futuras
description: Genera el reporte en Word del seguimiento de cosechas de tarjetas (volumen, Over30 y NCL
  por MOB contra la curva esperada, riesgo por estrategia y cohortes fuera de intervalo), con su PDF.
  Úsala cuando el analista pida un reporte o memo escrito, más detallado que la presentación mensual.
allowed-tools: paquete_validar metricas_calcular graficas_generar docx_ensamblar documento_verificar_cifras
  documento_convertir documento_miniaturas
salidas:
- docx
- pdf
---
# Reporte de ganacias por cohorte futuras

## Fuentes de verdad
- Columnas, tipos, catálogos y reglas del paquete: `schema.json`.
- Fórmulas, denominadores y formatos: `metrics.yaml`.
- Gráficas, ejes, series, tablas y topes de filas: `charts.yaml`.
- Branding, márgenes y estilos: `config/branding/banamex.yaml` y
  `config/branding/template_banamex.docx`.
- Si `paquete_validar` detecta campos o catálogos nuevos, propón un borrador con
  `skill_proponer_borrador`; no edites la skill aprobada ni copies esos datos aquí.

## Secciones (en este orden)
1. Portada — título y fecha de corte, sin métricas.
2. Resumen ejecutivo — 3 mensajes: la cohorte con mayor desviación, la tendencia de
   Over30 de las cosechas recientes y la estrategia con mayor riesgo.
3. Volumen por cosecha — gráfica `volumen_cosecha`.
4. Curvas Over30 vs. esperada — gráfica `curvas_over30`.
5. Curvas NCL vs. esperada — gráfica `curvas_ncl`.
6. Riesgo por estrategia — tabla `riesgo_estrategia`.
7. Cohortes fuera de intervalo — tabla `fuera_intervalo`.
8. Conclusiones y consideraciones — 3 mensajes: qué concluye el corte con sus cifras clave, qué supuestos o limitaciones hay que considerar (por ejemplo, que los datos son sintéticos o que hay cosechas con pocos meses) y qué conviene vigilar en el siguiente corte.
9. Siguientes pasos — acciones concretas, sin cifras nuevas.

## Reglas de redacción
- **Títulos con hallazgo:** cada título de sección de contenido es una oración completa que resume lo que muestra; nunca una etiqueta genérica.
- **Densidad de reporte:** cada sección lleva una gráfica o una tabla y máximo 4 viñetas de 40 palabras o menos.
- **Cero números literales:** toda cifra va con marcadores `{{m.<metrica>.<cohorte>.<mob>|<formato>}}`; si escribes un número, el texto se rechaza.
- No compares cosechas con distinto MOB máximo sin decirlo.

## Cambios propuestos en 1.0.0

Quiero saber si por cohorte cuales seran las que mas me generaran ganancias y cuales me generaran menos
