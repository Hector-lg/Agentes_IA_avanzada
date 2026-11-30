# Ficha del modelo — MPDC v1

Estructura SR 11-7: propósito, datos, metodología, desempeño, limitaciones y monitoreo.

## Propósito
Modelo de Pronóstico de Desempeño por Cohorte (MPDC). Para cada cohorte (7 dimensiones) y MOB
predice la tasa de pérdida neta (`NCLAMTS / ENRAMTS`), la tasa Over30 (`OVER30ACCTS / ENRACCTS`)
y el margen por cuenta, con intervalo 5–95. Alimenta la regla K-01 (E3), el Copiloto (E5), las
presentaciones (E6) y los dashboards.

## Datos
- Corte: **202609** · SHA-256 del CSV fuente: `7f52a02f2a0b81debf40d0af1c69125fae7075acff68257f1e0a6b85e30ab20b`
- Dictamen de la validación E1: apto
- Entrenado con el corte anterior derivado: PERF_MONTH ≤ **202608**
- Filas del corte: 1,089,833 · de entrenamiento: 1,025,588 · cohortes: 62,471
- Filas excluidas:
  - perf_month_del_corte_actual: 64,245
  - regla_critica_R14: 0
  - regla_critica_R15: 0
  - nulos: 0
  - exposicion_ENRACCTS_menor_a_1: 0
- Series acumuladas (S-01): `acumulado=true`
- Modo rápido (muestra de cohortes): no

## Metodología
- LightGBM cuantílico (pérdida pinball) en q05, q50 y q95: un modelo por indicador y cuantil (9).
- Pesos: ENRAMTS (NCL), ENRACCTS (Over30) y ACCOUNTS (margen).
- Features: MOB, SCORE_ORD, VINTAGE_MES, LOG_ACCOUNTS, LINEA_PROM, UTIL_INICIAL, STRATEGY, FAMILIA, STRATEGY_SEGMENT, PRODUCT, CHANNEL, AGE_TAG.
- Sin fuga de información: ninguna feature usa métricas del MOB predicho ni de MOB posteriores.
- Calibración CQR por familia × tramo de MOB [[0, 3], [4, 12], [13, 99]] con residuos fuera de tiempo.
- M4: Over30 a 3 MOB con rezagos t, t−1, t−2 y pendiente (LightGBM L1); intervalo empírico.
- Baselines: curva promedio por MOB y familia; árbol de regresión de profundidad 6.

## Desempeño (backtest con origen móvil, orígenes [202602, 202511, 202508, 202505], horizonte 6 meses)

| Indicador | Pinball q05 | Pinball q50 | Pinball q95 | MAE | RMSE | Cobertura cruda | Cobertura CQR | Mejora vs curva | Mejora vs árbol |
|---|---|---|---|---|---|---|---|---|---|
| tasa_ncl | 0.0016725 | 0.006757 | 0.002396 | 0.013514 | 0.027545 | 85.6% | 89.7% | +70.6% | +26.2% |
| tasa_over30 | 0.0027048 | 0.011553 | 0.0032672 | 0.023105 | 0.035426 | 87.2% | 89.9% | +66.5% | +29.5% |
| margen_por_cuenta | 25.922 | 84.111 | 21.824 | 168.22 | 476.29 | 85.8% | 89.9% | +69.4% | +50.9% |

La cobertura CQR se mide con validación cruzada por origen (se calibra sin el origen evaluado).
Spearman del ranking estrategia × segmento por margen: **0.992**.

Cobertura CQR por familia de estrategia:

| Indicador | Familia | Cobertura |
|---|---|---|
| tasa_ncl | DARIA | 88.8% |
| tasa_ncl | Recalibration | 89.8% |
| tasa_over30 | DARIA | 90.7% |
| tasa_over30 | Recalibration | 90.0% |
| margen_por_cuenta | DARIA | 90.9% |
| margen_por_cuenta | Recalibration | 89.9% |

M4 — Over30 a 3 MOB:
- MAPE agregado (estrategia × cosecha × MOB): 1.7%
- WAPE por celda: 7.3%
- MAPE por celda (observado > 0): 9.5%

## Promoción
Promovido a `champion`: primer modelo; cobertura CQR en 85%–95%.

## Limitaciones
- Datos sintéticos (S-08): las métricas validan el método, no la cartera real de Banamex.
- Cohortes muy granulares (mediana de 8 cuentas con saldo): el ruido por celda es alto y la banda
  5–95 a nivel celda es ancha; las agregaciones (razón de sumas) son mucho más estables.
- Cosechas jóvenes (DARIA 2.0 solo tiene MOB 0–1): la curva se apoya en lo aprendido de otras
  estrategias, y CQR amplía la banda en el tramo de MOB temprano.
- VINTAGE no es feature categórica para poder pronosticar cosechas nuevas; un cambio de nivel de
  una cosecha completa aparece como desviación (K-01), que es lo que se busca detectar.

## Monitoreo
- Cobertura del intervalo por corte (objetivo 90% ± 5 pp) y deriva de features (PSI por dimensión).
- Reentrenar con cada corte apto; promoción a `champion` solo si mejora la pinball q50 y la
  cobertura queda en 85%–95%.

## Responsable
Integrante 1 — Núcleo de analítica. Generado automáticamente el 2026-11-28T00:51:22+00:00.
