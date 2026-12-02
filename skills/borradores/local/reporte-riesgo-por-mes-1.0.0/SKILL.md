---
name: reporte-riesgo-por-mes
description: Genera la presentación de rentabilidad de tarjetas (margen por cuenta por estrategia, riesgo
  contra rentabilidad y ranking de segmentos). Úsala cuando el analista pida margen, rentabilidad o qué
  estrategias y segmentos escalar o recortar.
allowed-tools: paquete_validar metricas_calcular graficas_generar docx_ensamblar documento_verificar_cifras
  documento_convertir documento_miniaturas
salidas:
- docx
- pdf
---
# Reporte riesgo por mes

## Fuentes de verdad
- Columnas, tipos, catálogos y reglas del paquete: `schema.json`.
- Fórmulas y formatos: `metrics.yaml`.
- Gráfica, tablas, orden y MOB de comparación: `charts.yaml`.
- Branding, layouts y estilos: `config/branding/banamex.yaml` y `template.pptx`.
- Si `paquete_validar` detecta campos o catálogos nuevos, propón un borrador con
  `skill_proponer_borrador`; no edites la skill aprobada.

## Secciones (en este orden)
1. Portada — título y fecha de corte, sin métricas.
2. Resumen — margen por cuenta de la cartera y la estrategia que más y menos aporta.
3. Margen por estrategia — gráfica `margen_estrategia`.
4. Riesgo×rentabilidad — tabla `riesgo_rentabilidad`.
5. Ranking de segmentos — tabla `ranking_segmentos`.
6. Drivers — qué explica el margen (ingreso, pérdida neta, gasto).
7. Conclusiones y consideraciones — 3 mensajes: qué concluye el corte con sus cifras clave, qué supuestos o limitaciones hay que considerar (por ejemplo, que los datos son sintéticos o que hay cosechas con pocos meses) y qué conviene vigilar en el siguiente corte.
8. Siguientes pasos — acciones concretas, sin cifras nuevas.

## Reglas de redacción
- **Action titles obligatorios:** cada título de una diapositiva de contenido es una oración completa que resume el hallazgo.
- **Densidad ejecutiva:** máximo 1 gráfica o 1 tabla por diapositiva y máximo 4 viñetas de 40 palabras o menos.
- **Cero números literales:** toda cifra va con marcadores `{{m.<metrica>.<cohorte>.<mob>|<formato>}}`.
- Las comparaciones se hacen en MOB 12 y solo con cosechas que ya llegaron a ese MOB.
- El margen ya descuenta la pérdida neta: no vuelvas a restar riesgo al interpretarlo.

## Cambios propuestos en 1.0.0

Mes a mes, obtener un analisis por cosecha
