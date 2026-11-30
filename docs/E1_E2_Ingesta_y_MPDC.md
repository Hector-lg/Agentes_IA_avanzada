# E1 Ingesta y E2 MPDC — Núcleo de analítica (Integrante 1)

Guía de lo implementado para la ingesta del corte (E1) y el Modelo de Pronóstico de Desempeño por
Cohorte (MPDC, E2). Complementa a [PRD_agentes.md](PRD_agentes.md) §5–§6 y al
[Manual técnico](Manual_Tecnico_Plataforma_BaseCards.md) §2.6 y §5. Cada issue agrega su sección.

## 1. Cómo se corre

```powershell
# Entorno (una vez): Python 3.13 + dependencias
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt; pip install -e .

# E1 — CSV del corte → Parquet tipado (+ validación del Agente de Soporte)
python -m basecards.ingesta --csv "ruta\base_cards_sintetica.csv" --corte 202609 --validar

# E2 — Backtest del MPDC con origen móvil (--rapido: 20% de las cohortes)
python -m basecards.modelo.backtest --corte 202609 --rapido --salida backtest_202609.json

# E2 — Entrenamiento completo: backtest + CQR + modelos finales + bundle + MLflow
python -m basecards.modelo.entrenar --corte 202609

# E2 — Scoring del corte con el champion: salidas para E3, E5, E6 y dashboards
python -m basecards.modelo.puntuar --corte 202609

# E2 — API del MPDC (documentación interactiva en http://127.0.0.1:8000/docs)
uvicorn basecards.api.app:app --host 127.0.0.1 --port 8000

# E2 — Tableros: curvas de vintage; riesgo × rentabilidad y calidad del modelo
streamlit run dashboard/paginas/mpdc_vintage.py
streamlit run dashboard/paginas/mpdc_rentabilidad.py

# E1 → E2 → E3 de una vez (en Docker: make demo, con Postgres y Redis)
python -m basecards.modelo.demo --corte 202609
```

En Linux es igual (`source .venv/bin/activate`). `data/` no se versiona: el CSV y el Parquet
viven solo en cada máquina.

| Paso | Tiempo medido (laptop, 16 hilos) |
|---|---|
| Ingesta (sin validación) | 7–11 s para 1,089,833 filas (193.5 MB CSV → 37.3 MB Parquet zstd) |
| Validación E1 del Agente de Soporte (`--validar`) | ~90 s, dictamen `apto`; ~35 s son de P-07, que corre desde que `acumulado: true` (issue #5) |
| Backtest `--rapido` (20% de cohortes, 600 árboles, 4 orígenes × 9 modelos) | ~4 min |
| Entrenamiento completo (`entrenar`): backtest ~26 min + modelos finales ~16 min + MLflow | ~42 min |
| Scoring del corte (`puntuar`): 9 modelos sobre 1,089,833 filas + drivers + 4 Parquet | ~1.5 min |
| Arranque de la API (verifica el bundle y precalcula 64,245 cohortes) | ~6.6 s |
| `POST /score-cohorte` por HTTP (mediana de 30 solicitudes; máximo 81 ms) | ~70 ms |
| Carga de un tablero con el corte, sin caché (la primera vista suma ~6 s de importaciones) | 1.4–3 s |

## 2. E1 — Ingesta (`src/basecards/ingesta/`, issue #4)

`ingerir_csv(ruta, corte)` hace, en orden:

1. **Lee el CSV** con el cargador del Agente de Soporte (`basecards.soporte.carga`), que acepta
   encabezados con nombre de variable o con códigos `dummiN` (S-06). Así el Parquet y la validación
   ven exactamente los mismos datos.
2. **Exige las 22 columnas (R-01).** Si falta alguna lanza `IngestaError`: sin ellas no se puede
   armar un Parquet tipado. Las columnas extra se descartan y se listan en el manifiesto.
3. **N-01:** recorta los espacios finales de los catálogos (194,376 filas en el corte 202609, por
   ejemplo `"Brands-NonPayroll-OffUs&LE "`).
4. **Tipos explícitos:** catálogos `category`, conteos `int`, montos `float64`. Los valores que no se
   pueden convertir a número se cuentan en el manifiesto (`valores_no_numericos`).
5. **Escribe** `data/cortes/{corte}/base_cards.parquet` con compresión zstd.
6. **Escribe** `data/cortes/{corte}/manifest.json` con:
   - SHA-256 del CSV y del Parquet: el hash del corte que usa la ficha del modelo (Manual §5.9);
   - filas, cohortes, rangos de VINTAGE y MOB, último PERF_MONTH y tipos por columna;
   - **detección de series acumuladas (S-01):** para cada métrica de riesgo, la fracción de
     diferencias por MOB que son negativas. Si las series se ven acumuladas pero
     `config/indicadores.yaml` dice `acumulado: false` (o al revés), el manifiesto lo avisa en `avisos`.
7. **Con `--validar`** corre `validar_dataframe` del Agente de Soporte y guarda el dictamen
   (`apto` / `no apto`) en el manifiesto y los hallazgos en `hallazgos_e1.json`. Si una regla del
   Agente de Soporte lanza un error, la ingesta no se cae: deja el error en el manifiesto.

Funciones para el resto del equipo:

| Función | Para qué |
|---|---|
| `leer_corte(corte)` | DataFrame tipado del Parquet del corte |
| `leer_manifiesto(corte)` | metadatos, hashes, avisos y dictamen |
| `corte_anterior_derivado(df, corte)` | S-07: el mismo corte sin las filas con PERF_MONTH = corte (vectorizado) |
| `perf_month(vintage, mob)` | PERF_MONTH = VINTAGE + MOB meses (vectorizado) |

Para que `metricas_calcular` (presentaciones, issue #31) lea este Parquet basta con
`BASECARDS_DATOS=data/cortes/202609/base_cards.parquet`.

### Lo que encontró la ingesta en el corte 202609

| Dato | Valor |
|---|---|
| Filas / cohortes | 1,089,833 / 64,245 |
| VINTAGE / MOB | 202401–202609 / 0–32 |
| Nulos, llaves duplicadas, violaciones de R-14/R-15/R-16 | 0 |
| Filas normalizadas por N-01 | 194,376 |
| Series que nunca decrecen con el MOB | GCL, NCL, recuperaciones, Over30 (cuentas y saldo) y REVENUE |

Las series de riesgo se comportan como **acumuladas**. Por eso `config/indicadores.yaml` fija
`acumulado: true` (issue #5), lo que activa la regla P-07 del Agente de Soporte; en este corte P-07
no encuentra ninguna serie que baje. Si un corte futuro deja de comportarse así, el manifiesto lo
avisa en `avisos`.

### Ajustes del issue #5

- **`config/mapeo_columnas.yaml` (S-06):** los códigos `dummiN` ahora son los del diccionario de
  Banamex, que no son consecutivos (`dummi12` = STRATEGY, `dummi2` = AGE_TAG, `dummi44` = REVENUE…).
- **C-01 (`soporte/reglas/c_reglas.py`):** convierte a `float64` antes de `clip(lower=1e-9)`. Con
  columnas `Int64` que traen ceros (por ejemplo OVER30ACCTS), pandas lanzaba `TypeError` y
  `--validar` no daba dictamen.

## 3. E2 — Indicadores objetivo y features (`src/basecards/modelo/`, issue #6)

`construir_tabla(df)` recibe el corte tipado (`leer_corte(corte)`) y devuelve una fila por
cohorte × MOB con los indicadores objetivo, las features y `PERF_MONTH`.

### 3.1 Indicadores objetivo (`indicadores.py`)

| Indicador | Fórmula | Peso (exposición) |
|---|---|---|
| `tasa_ncl` | NCLAMTS / ENRAMTS | ENRAMTS |
| `tasa_over30` | OVER30ACCTS / ENRACCTS | ENRACCTS |
| `margen_por_cuenta` | MARGEN / ACCOUNTS | ACCOUNTS |

Si el denominador es 0, la tasa queda en NaN (no en `inf`). MARGEN depende de S-01: con
`acumulado: true`, REVENUE y NCLAMTS ya vienen acumulados al MOB pero los gastos son del mes, así
que se restan los gastos acumulados de la cohorte: `REVENUE − NCLAMTS − Σ EXPENSES_TOTAL(m ≤ MOB)`.
Las fórmulas y los pesos están en `config/modelo.yaml` (`modelo.objetivos`).

### 3.2 Features (`features.py`)

| Feature | De dónde sale |
|---|---|
| `MOB` | la fila |
| `SCORE_ORD` | posición del SCORE_TAG dentro de su familia (`<130` = 1 … `190+` = 8; `a.<=154` = 1 … `i.205+` = 9) |
| `VINTAGE_MES` | mes del año de VINTAGE |
| `LOG_ACCOUNTS`, `LINEA_PROM` | ACCOUNTS y CREDITLINESAMTS del MOB 0 de la cohorte (originación) |
| `UTIL_INICIAL` | ENRAMTS / CREDITLINESAMTS del MOB 0; NaN en las filas de MOB 0 |
| `STRATEGY, FAMILIA, STRATEGY_SEGMENT, PRODUCT, CHANNEL, AGE_TAG` | categóricas; `matriz()` fija sus categorías a las del entrenamiento |

- **Sin fuga de información:** ninguna feature usa métricas del MOB que se predice ni de MOB
  posteriores. `test_sin_fuga_de_informacion` altera las 14 métricas de todos los MOB ≥ 1 y verifica
  que ninguna feature cambie.
- **VINTAGE no entra como categoría**, para que el modelo pueda pronosticar cosechas que no vio.
  SCORE_TAG entra como `SCORE_ORD` + `FAMILIA` (`modelo.score_orden` y `modelo.familias`).
- **Para M4:** `agregar_rezagos_over30` agrega la tasa Over30 en t, t−1 y t−2, su pendiente y el
  objetivo en t+3. Solo usa MOB contiguos: si a una cohorte le falta un MOB, esas filas quedan en NaN.
- **Para proyectar:** `filas_a_mob(tabla, mob)` pone cada cohorte en un MOB dado (por ejemplo, el 12),
  aunque todavía no haya llegado ahí.

### 3.3 Lo que se ve en el corte 202609

| Dato | Valor |
|---|---|
| `construir_tabla` sobre 1,089,833 filas | 2.7 s (rezagos de M4: 0.5 s) |
| `SCORE_ORD` sin valor | 0 filas (Recalibration: 1,050,121 filas; DARIA: 39,712) |
| `UTIL_INICIAL` en NaN | 64,245 filas, una por cohorte: justo las de MOB 0 |
| ACCOUNTS dentro de una cohorte | constante en todos los MOB, así que funciona como atributo de originación |
| `tasa_ncl` (mediana / p99) | 0.048 / 0.413 (puede pasar de 1 porque la NCL es acumulada y ENRAMTS es del mes) |
| `tasa_over30` (mediana / p99) | 0.125 / 0.500 |
| `margen_por_cuenta` | negativo en todas las filas: a MOB 24 la NCL acumulada por cuenta (mediana ~1,135) supera al REVENUE acumulado (mediana ~452) |

Las cifras de MOB 24 son **medianas entre cohortes** (llave de siete columnas). Como razón de sumas,
que es como agregan las skills, quedan en NCL ~1,664 y REVENUE ~612 por cuenta. Se asume que la
falta de rentabilidad se debe a que el cubo es sintético (S-08 del PRD).

## 4. E2 — Entrenamiento

### 4.1 Datos de entrenamiento

`cargar_corte(corte)` lee el Parquet y **se niega a usar un corte con dictamen `no apto`** en la
validación E1, salvo con `forzar=True` (`--forzar` en la CLI). Si el corte no tiene dictamen, avisa.

`preparar_datos` usa el **corte anterior derivado** (PERF_MONTH ≤ 202608) y excluye las filas que
fallan R-14/R-15 (con la tolerancia de `config/reglas/base_cards.yaml`), las que tienen nulos y las
que no tienen exposición. El reporte `filas_excluidas` dice cuántas salen por cada motivo. La
exposición mínima es `ENRACCTS ≥ 1` (`modelo.exposicion_minima`): el PRD propone 200, pero eso deja
solo 740 filas; queda pendiente decidirlo en equipo. Con `--rapido` se usa el 20% de las cohortes
completas, estratificado por VINTAGE × STRATEGY.

### 4.2 Modelos y baselines

- **9 modelos** `LGBMRegressor(objective="quantile")`: 3 indicadores × q05/q50/q95, ponderados por
  ENRAMTS, ENRACCTS y ACCOUNTS. Hiperparámetros en `modelo.lgbm` (600 árboles, `learning_rate`
  0.03, 31 hojas). Si los cuantiles predichos se cruzan, se ordenan por fila.
- **Baselines** (`baselines.py`): curva promedio por MOB × familia (cuantiles ponderados, con
  respaldo al MOB y a la curva global) y árbol de regresión de profundidad 6 sobre MOB, FAMILIA y
  SCORE_ORD.
- **Métricas** (`metricas.py`): pinball por cuantil, MAE y RMSE ponderados, cobertura de la banda
  5–95, Spearman del ranking estrategia × segmento y MAPE agregado (razón de sumas).

### 4.3 Backtest con origen móvil

Cuatro orígenes, cada 3 meses hacia atrás: 202602, 202511, 202508 y 202505. En cada uno se entrena
con PERF_MONTH ≤ origen y se evalúa en los 6 meses siguientes, que el modelo no vio.

Resultado con el corte 202609 en modo `--rapido` (12,492 cohortes, 205,101 filas, 600 árboles):

| Indicador | Mejora pinball q50 vs curva | vs árbol | MAE MPDC / curva / árbol | Cobertura cruda 5–95 |
|---|---|---|---|---|
| `tasa_ncl` | +70.9% | +28.7% | 0.0131 / 0.0451 / 0.0184 | 83.5% |
| `tasa_over30` | +67.5% | +31.9% | 0.0224 / 0.0687 / 0.0328 | 85.6% |
| `margen_por_cuenta` | +68.8% | +48.4% | 165 / 529 / 320 | 83.2% |

- El MPDC supera a los dos baselines en los 3 indicadores y en los 4 orígenes.
- El ranking estrategia × segmento por margen predicho coincide con el observado: Spearman 0.991.
- La banda cruda cubre ~84%, por debajo del 90% que pide el PRD. La calibración CQR del issue #8
  usa los residuos de este backtest para corregirla.

## 5. E2 — Calibración, modelo versionado y registro (issue #8)

### 5.1 Calibración CQR y modelo M4

- **CQR** (`calibracion.py`, Romano et al., 2019): con los residuos fuera de tiempo del backtest
  calcula un desplazamiento Q por tramo de MOB (`0–3`, `4–12`, `13+`), y por familia × tramo
  cuando hay al menos 500 residuos. La banda final es [q05 − Q, q95 + Q] y nunca excluye a q50.
  La cobertura se mide **calibrando sin el origen que se evalúa**, así que no es optimista.
- **M4**: tasa Over30 3 MOB adelante a partir de sus valores en t, t−1 y t−2 y su pendiente
  (LightGBM con pérdida L1). Su intervalo sale de los cuantiles 5 y 95 de sus errores en el
  backtest, por tramo de MOB.

### 5.2 Bundle versionado, ficha del modelo y champion

`python -m basecards.modelo.entrenar --corte 202609` deja en `artefactos/modelos/mpdc/`:

| Archivo | Contenido |
|---|---|
| `v{N}/modelos/*.txt` | 9 modelos cuantílicos y M4 en formato texto de LightGBM |
| `v{N}/bundle.json` | categorías, Q de CQR, umbrales de riesgo, métricas, datos del corte y SHA-256 de cada modelo |
| `v{N}/backtest.json` | detalle del backtest por origen |
| `v{N}/model_card.md` | ficha del modelo con estructura SR 11-7 |
| `champion.json` | la versión vigente y por qué se promovió |

La clase `MPDC` (`bundle.py`) carga una versión y predice la banda calibrada, acotada a rangos
válidos (NCL ≥ 0, Over30 entre 0 y 1). También da los 3 drivers de cada predicción (TreeSHAP), el
pronóstico M4 y el nivel de riesgo. `verificar_bundle` revisa los SHA-256 sin cargar los modelos.

**Promoción (Manual §5.3).** Una versión nueva pasa a `champion` solo si su cobertura CQR queda en
85–95% en los 3 indicadores **y** mejora la pinball q50 del champion actual. Si no, se queda el
anterior y la ficha dice por qué.

### 5.3 Registro en MLflow

Cada entrenamiento crea un run en el experimento `mpdc` con el hash del corte, el dictamen E1, los
parámetros, las métricas del backtest y la ficha. El modelo pyfunc `mpdc` queda en el Model
Registry y, si se promovió, con alias `champion`:

```python
import mlflow
modelo = mlflow.pyfunc.load_model("models:/mpdc@champion")
modelo.predict(cohortes)  # llave de cohorte + MOB + ACCOUNTS_0, CREDITLINESAMTS_0, ENRAMTS_0
```

Tracking local: `mlflow.db` y `mlartifacts/` en la raíz del repo, sin versionar en git. Para ver la
UI: `mlflow ui --backend-store-uri sqlite:///mlflow.db`. Con `--sin-mlflow` no se registra.

### 5.4 Entrenamiento completo del corte 202609

Corte apto en la validación E1; entrenado con PERF_MONTH ≤ 202608: 1,025,588 filas y 62,471
cohortes. Se excluyen las 64,245 filas del mes del corte y ninguna por R-14, R-15, nulos o
exposición. Duración: ~42 min. Resultado: **v1, promovido a `champion`**.

| Indicador | Mejora pinball q50 vs curva | vs árbol | Cobertura 5–95 cruda | Cobertura CQR | CQR DARIA / Reca |
|---|---|---|---|---|---|
| `tasa_ncl` | +70.6% | +26.2% | 85.6% | **89.7%** | 88.8% / 89.8% |
| `tasa_over30` | +66.5% | +29.5% | 87.2% | **89.9%** | 90.7% / 90.0% |
| `margen_por_cuenta` | +69.4% | +50.9% | 85.8% | **89.9%** | 90.9% / 89.9% |

- La CQR deja la cobertura en ~90% en los 3 indicadores y en las dos familias, dentro del 85–95%
  que exige la promoción.
- Ranking estrategia × segmento por margen: Spearman **0.992**.
- **M4** (Over30 a 3 MOB): MAPE agregado por estrategia × cosecha × MOB de **1.7%** (el KPI pide
  ≤ 15%), WAPE por celda de 7.3%.
- Umbrales del nivel de riesgo, como tasa NCL esperada a MOB 12: medio ≥ 0.075, alto ≥ 0.128,
  crítico ≥ 0.231.
- `mlflow.pyfunc.load_model("models:/mpdc@champion")` carga y predice. Por ejemplo, en tres
  cohortes de Recalibration 1.0 a MOB 12, la tasa NCL esperada es 0.177 (score 141–150), 0.119
  (151–160) y 0.085 (161–170).

## 6. E2 — Scoring del corte y contrato de salidas (`puntuar.py`, issue #9)

`python -m basecards.modelo.puntuar --corte 202609` puntúa el corte con el `champion` (`--version N`
para otra versión). Antes de cargar el modelo revisa el SHA-256 de cada archivo del bundle: si
alguno falta o cambió, no puntúa ni escribe nada. Tampoco puntúa un corte con dictamen `no apto` en
E1 (PRD §4), salvo con `--forzar`. Escribe en `data/predicciones/{corte}/`, la carpeta de
`ruta_parquet` en `config/predicciones.yaml`:

| Archivo | Una fila por | Lo usa |
|---|---|---|
| `predicciones.parquet` | cohorte × MOB × indicador | E3 (K-01), E5, E6 y dashboards |
| `cohortes_horizonte.parquet` | cohorte, al MOB 12: banda de los 3 indicadores, observado y nivel de riesgo | E5, dashboards |
| `ranking_estrategias.parquet` | estrategia × segmento, por margen esperado al MOB 12 | E5, E6, dashboards |
| `pronostico_over30_3mob.parquet` | cohorte: M4 desde su último MOB observado, con su banda | dashboards |
| `evento_predicciones_listas.json` | — | E3: `predicciones_listas(corte_id, version_modelo)` |

### 6.1 Contrato de `predicciones.parquet` (E2 → E3)

Es la tabla `predicciones_cohorte` en el formato largo que fija el Integrante 2 en
`config/predicciones.yaml` y valida `soporte/predicciones/esquema.py`. Trae los indicadores de la
lista `indicadores` del contrato: `tasa_ncl` y `tasa_over30`, que son los que revisa K-01 (Manual
§2.6.3). El margen esperado está en `cohortes_horizonte` y en el ranking.

| Columna | Contenido |
|---|---|
| `VINTAGE` … `SCORE_TAG`, `MOB` | llave de la fila; los catálogos van como texto |
| `indicador` | `tasa_ncl` o `tasa_over30` |
| `q05`, `q50`, `q95` | banda calibrada con CQR y acotada al rango de la tasa; siempre q05 ≤ q50 ≤ q95 |
| `observado` | tasa del corte; NaN si el denominador es 0 |
| `desviacion` | PRD §6.6: (obs − q50)/(q95 − q50) hacia arriba y (q50 − obs)/(q50 − q05) hacia abajo. Nunca es negativa y pasa de 1 si y solo si la fila está fuera de intervalo |
| `fuera_de_intervalo` | observado < q05 u observado > q95 |
| `enraccts`, `nclamts` | exposición y monto NCL de la fila (K-01 filtra ENRACCTS ≥ 200 y estima el monto en exceso) |
| `driver_1..3`, `contribucion_1..3` | TreeSHAP del modelo q50: la feature (con su valor si es categórica, p. ej. `CHANNEL=Internet`) y su contribución |
| `modelo_nombre`, `modelo_version` | `mpdc` y la versión del bundle |
| `PERF_MONTH`, `fuera_de_tiempo` | mes de desempeño y si es posterior a lo que vio el modelo: las filas nuevas del corte |

Llevan drivers las filas nuevas del corte y las que K-01 va a revisar (fuera de intervalo con
ENRACCTS ≥ `enraccts_min`); en el resto van vacíos. Antes de escribir, el scoring pasa la tabla por
`validar_esquema_predicciones`. Para que el Agente de Soporte la lea en lugar del mock basta con
`fuente: parquet` en `config/predicciones.yaml`.

**Ranking.** Cada columna es el promedio de las cohortes del grupo ponderado por sus cuentas
originadas (ACCOUNTS_0), o sea, una razón de sumas. El margen ya descuenta la NCL, así que el orden
está ajustado por riesgo.

**Evento.** Se borra al empezar y se escribe al final con el dictamen E1, las filas y el SHA-256
de cada archivo, así que solo anuncia salidas completas.

### 6.2 Scoring del corte 202609

Con el champion v1 (entrenado hasta 202608): ~1.5 min.

| Dato | Valor |
|---|---|
| Predicciones cohorte × MOB | 1,089,833 (2,179,666 filas en formato largo: 2 indicadores) |
| Filas nuevas del corte (PERF_MONTH = 202609) | 64,245, todas con sus 3 drivers |
| q05 ≤ q50 ≤ q95 | en todas las filas, sin NaN |
| Filas nuevas fuera de intervalo | NCL **5.4%** (3.3% arriba, 2.2% abajo); Over30 **7.3%** (4.3% / 3.0%) |
| Todas las filas fuera de intervalo | NCL 6.5%, Over30 6.8% |
| Candidatas a K-01 (fuera de intervalo, ENRACCTS ≥ 200) | 19 en NCL y 14 en Over30 |
| Hallazgos K-01 del Agente de Soporte (`comparar_curva_esperada`, `fuente="parquet"`) | 24: 21 de severidad media, 2 alta y 1 crítica |
| `cohortes_horizonte` | 64,245 cohortes al MOB 12: 32,143 de riesgo bajo, 19,205 medio, 9,657 alto y 3,240 crítico |
| `ranking_estrategias` | 44 estrategias × segmento; arriba r.Reca champ × Costco (margen esperado −1,187 por cuenta) y abajo DARIA 2.0 × Priority Qualified (−2,454) |
| `pronostico_over30_3mob` | 60,678 cohortes, de 202609 a 202612; quedan fuera 3,567 sin 3 MOB contiguos al final |

En las filas nuevas, la banda cubre 94.6% en NCL y 92.7% en Over30: más que el 90% nominal, pero
dentro del 85–95% que exige la promoción. En DARIA casi no hay filas fuera (1.1% y 2.4%), porque
su desplazamiento CQR es mucho mayor que el de Recalibration. Una explicación probable es el
horizonte: la CQR se calibró con errores de 1 a 6 meses después de cada origen, y las filas nuevas
están a 1 mes de lo que vio el modelo. El backtest no guarda la cobertura por horizonte, así que
esto no está medido.

## 7. E2 — API del MPDC (`src/basecards/api/rutas_mpdc.py`, issue #10)

Rutas de solo lectura sobre el champion y el corte. Es para el Copiloto (E5, herramientas
`modelo_curva_esperada` y `modelo_comparar_estrategias`); también la pueden usar los dashboards y el
Agente de Soporte, que hoy lee `predicciones.parquet`. Viven en la app de la plataforma
(`basecards.api.app`, junto a `/health` y `/copiloto/preguntar`): `montar_score_cohorte` las monta.

```powershell
uvicorn basecards.api.app:app --host 127.0.0.1 --port 8000
```

| Variable | Por defecto | Para qué |
|---|---|---|
| `FECHA_CORTE` | el corte con que se entrenó el modelo | corte que se carga |
| `MPDC_VERSION` | `champion` | versión del bundle (`champion` o un número) |
| `MPDC_DIR_MODELOS` | `modelo.dir_modelos` (`artefactos/modelos/mpdc`) | raíz de los bundles |
| `DIR_CORTES` | `ingesta.dir_cortes` (`data/cortes`) | raíz de los cortes |

Al arrancar, el `app` que levanta uvicorn verifica el SHA-256 de cada archivo del bundle y
precalcula la originación y los observados de cada cohorte, su banda al MOB 12 y el pronóstico M4.
Si el bundle no pasa la verificación o falta algo, la API arranca igual: `/salud` responde 503 con
el motivo y los endpoints del modelo responden 503. `crear_app()` no carga el MPDC salvo con
`cargar_mpdc=True` (o con `mpdc=` en las pruebas), así las pruebas de la plataforma no leen el
corte. Salvo `/salud`, exigen el JWT de Keycloak con un rol de la plataforma (issue #12):
sin token responden 401 y sin rol, 403. La identidad se valida antes que el modelo.

| Método | Ruta | Devuelve |
|---|---|---|
| GET | `/salud` | `estado`, modelo, corte, dictamen E1, número de cohortes, `integridad_ok` y segundos de carga |
| GET | `/modelo` | metadatos, datos del corte, métricas del backtest, umbrales de riesgo y ruta de la ficha |
| POST | `/score-cohorte` | curva esperada de NCL, Over30 y margen, nivel de riesgo, desviaciones, drivers y M4 |
| GET | `/ranking-estrategias` | ranking por margen esperado; filtros `vintage_desde`, `vintage_hasta`, `strategy` (varias), `familia`, `por_segmento` y `top` |
| GET | `/cohortes` | llaves de cohortes del corte, de más a menos cuentas; filtros `strategy`, `segmento`, `vintage` y `limite` |

### 7.1 Contrato de `POST /score-cohorte`

Sigue el Manual §5.8. La solicitud trae la `cohorte` (7 dimensiones; los espacios sobrantes se
recortan como en N-01) y, opcionalmente, `mobs`, `observado`, `originacion` e `incluir_drivers`:

```json
{
  "cohorte": {"VINTAGE": 202409, "STRATEGY": "15.Recalibration 2.0",
              "STRATEGY_SEGMENT": "Brands-NonPayroll-OnUs", "PRODUCT": "Explora",
              "CHANNEL": "Turismo", "AGE_TAG": "03| Mature >30", "SCORE_TAG": "161-170"},
  "mobs": [3, 9, 12],
  "observado": {"MOB": 9, "NCLAMTS": 152000.0, "ENRAMTS": 6100000.0}
}
```

| Campo de la respuesta | Contenido |
|---|---|
| `modelo` | `nombre` (`mpdc`), `version`, `alias`, `corte` y `entrenado_hasta` |
| `cohorte_en_corte`, `originacion` | si la cohorte está en el corte y de dónde salió su originación: `corte`, `solicitud` o `imputada` |
| `curva`, `curva_over30`, `margen_esperado` | q05/q50/q95 calibrados por MOB, con el `observado` del corte si existe |
| `nivel_riesgo`, `ncl_esperada_horizonte` | bajo / medio / alto / crítico según la NCL esperada al MOB 12 y sus umbrales |
| `fuente_observado`, `desviacion`, `desviaciones` | desviación normalizada (PRD §6.6) de NCL y de los demás indicadores que se puedan calcular |
| `drivers`, `drivers_por_indicador` | 3 drivers TreeSHAP del modelo q50, en el MOB observado o en el último pedido |
| `pronostico_over30_3mob` | M4 desde el último MOB observado de la cohorte, con su banda |
| `advertencias` | originación imputada, categorías que el modelo no vio, SCORE_TAG fuera de catálogo, corte `no apto` |

Con la solicitud de arriba y el champion v1, la NCL observada a MOB 9 (0.0249) queda por debajo de
la banda [0.0387, 0.0609]: `desviacion` 1.68 y `fuera_de_intervalo: true`. Como está del lado
bueno, el nivel de riesgo se queda en `medio`. Los drivers de NCL son `SCORE_ORD`, `LOG_ACCOUNTS`
y `MOB`, y M4 pronostica Over30 de 0.237 [0.219, 0.287] para MOB 27 (202612).

**Reglas:**

- **Por defecto** `mobs` va de 0 al MOB 12, o hasta el MOB observado si es mayor.
- **Sin `observado`**, si la cohorte está en el corte, la desviación se calcula en su último MOB
  observado. Da lo mismo que `predicciones.parquet` para esa fila.
- **Cada indicador** necesita su par numerador/denominador en `observado`: NCLAMTS/ENRAMTS,
  OVER30ACCTS/ENRACCTS o MARGEN/ACCOUNTS (los de `modelo.objetivos`).
- **Nivel de riesgo:** si el observado sale de la banda del lado malo (arriba en las tasas, abajo en
  el margen), sube a `alto`, o a `critico` si la desviación pasa de 2.5, como la severidad de K-01.
- **Cohorte que no está en el corte:** si la solicitud no trae `originacion`, se imputa con la
  mediana de las cohortes de la misma estrategia × segmento × producto. Si no hay, de la misma
  estrategia y, si tampoco, de todas.
- **Solicitudes inválidas** responden 422: VINTAGE que no es AAAAMM (202613), MOB negativos o
  mayores a 60, `mobs` vacío o una dimensión faltante.

### 7.2 Con el corte 202609

Por HTTP con uvicorn y el champion v1:

- **Arranque:** 6.6 s.
- **`/score-cohorte`:** 70 ms de mediana en 30 solicitudes (máximo 81 ms), contra los 300 ms que
  pide el issue.
- **`/ranking-estrategias`:** 40–50 ms. Con `familia=DARIA&por_segmento=false`, DARIA 1.6 queda
  arriba de DARIA 2.0: margen esperado de −1,587 contra −1,657 por cuenta.
- **`/cohortes`:** 11 ms.

Las pruebas (`tests/modelo/test_modelo_api.py`) comprueban que la API y el scoring de E2 coinciden:
misma banda, desviación y drivers que `predicciones.parquet`, y mismo ranking que
`ranking_estrategias.parquet`.

## 8. E2 — Tableros del MPDC (`dashboard/paginas/`, issue #11)

Dos páginas de Streamlit que leen las salidas de E2 con DuckDB, en solo lectura. Las cifras se
calculan en `src/basecards/modelo/consultas.py`; las páginas solo filtran y dibujan. Las dos
están en el portal de la plataforma (`streamlit run dashboard/app.py`, ver `docs/Portal.md`), y
cada una sigue corriendo sola con `streamlit run`.

Usan las mismas variables que la API (`FECHA_CORTE`, `DIR_PREDICCIONES`, `DIR_CORTES` y
`MPDC_DIR_MODELOS`) y el bundle que puntuó el corte, es decir, la versión del evento
`predicciones_listas`. Si falta el scoring o `predicciones.parquet` tiene el formato anterior, la
página dice qué comando correr.

| Página | Muestra | Funciones de `consultas` |
|---|---|---|
| `mpdc_vintage.py` | % de filas del corte fuera de la banda; una gráfica por cosecha con banda 5–95, q50 y observado; tabla de cohortes fuera de intervalo, con filtros de mes del corte y candidatas a K-01 | `resumen_corte`, `curvas_vintage`, `fuera_de_intervalo` |
| `mpdc_rentabilidad.py` | mapa NCL esperada contra margen esperado a MOB 12, con los umbrales del nivel de riesgo; ranking de estrategias; cobertura por familia; mejora de la pinball por origen; Spearman y MAPE de M4 | `riesgo_rentabilidad`, `calidad_modelo` |

**Cómo se agregan las cohortes:**

- **Curvas de vintage:** el observado de un grupo es razón de sumas del corte (Σ NCLAMTS /
  Σ ENRAMTS y Σ OVER30ACCTS / Σ ENRACCTS). q05, q50 y q95 son el promedio de las cohortes
  ponderado por esa misma exposición. La q50 es la tasa esperada del grupo; la banda es
  conservadora, porque la del grupo real sería más angosta.
- **Mapa y ranking:** se pondera por cuentas originadas, así que sin filtros dan lo mismo que
  `ranking_estrategias.parquet`.

**Con el corte 202609 y el champion v1:**

- **Filas del corte fuera de la banda:** 5.4% en NCL y 7.3% en Over30 (8,191 filas en total).
  Hay 33 candidatas a K-01 en todos los MOB.
- **Cobertura de la banda:** 89–91% en el backtest con CQR. En las filas del corte, 94.6% en NCL y
  92.7% en Over30; en DARIA, 98.9% y 97.6%.
- **Mapa:** los 44 grupos estrategia × segmento tienen una NCL esperada a MOB 12 entre 6.8% y
  12.3%. Tres quedan debajo del umbral de riesgo medio y ninguno llega al alto (12.8%). El margen
  esperado va de −2,454 a −1,187 por cuenta.
- **Tiempos:** cada consulta tarda de 0.1 a 1 s, y cada página carga el corte en 1.4–3 s sin caché.

`tests/modelo/test_consultas.py` compara las agregaciones contra pandas, el resumen contra el evento
del scoring y el ranking contra `ranking_estrategias.parquet`. También carga las dos páginas con
`streamlit.testing`.

## 9. E2 — Integración con la plataforma, despliegue y KPIs (issue #12)

### 9.1 Transporte a Postgres y Redis (`persistencia.py`)

Los Parquet y `evento_predicciones_listas.json` siguen siendo el contrato; esto agrega el transporte
de la plataforma. `python -m basecards.modelo.puntuar` lo activa solo si las variables están en el
entorno, como en Docker Compose (`--sin-transporte` lo apaga). Si algo falla, el scoring sigue y la
salida lo reporta sin el texto del error, que va al log.

| Variable | Qué hace |
|---|---|
| `APP_DB_URL` (rol `bc_app`) | Copia las predicciones a la tabla `predicciones_cohorte` y la banda al MOB 12 a `cohortes_horizonte`, ambas con columna `corte`, y recrea la vista `ranking_estrategias`. Reescribir un corte no duplica filas: borra y copia en una sola transacción. |
| `REDIS_URL` | Publica `predicciones_listas(corte_id, version_modelo)` en el stream `basecards:eventos` (XADD, últimos 1,000 eventos). E3 lo consume con `persistencia.leer_eventos`. |

- **Nombres de columna:** son los del contrato, así que en SQL van entre comillas
  (`SELECT "STRATEGY", q50 FROM predicciones_cohorte WHERE corte = 202609`).
- **Fuente del Agente de Soporte:** con `fuente: postgres` en `config/predicciones.yaml`, lee la tabla
  con `APP_DB_URL`.
- **Tiempos con el corte 202609** (PostgreSQL 16 local): la copia de 2,179,666 predicciones y 64,245
  cohortes tarda ~64 s, y la vista devuelve los 44 grupos en 0.09 s.

### 9.2 Identidad en la API

Las rutas del MPDC, salvo `/salud`, exigen el JWT de Keycloak con un rol de la plataforma
(`analista`, `dueno_datos`, `lider_riesgo`, `admin` o `auditor`), con la misma validación que el
Copiloto (`basecards.api.auth.obtener_contexto`). Sin token o con un token vencido responden 401, y
sin rol, 403.

### 9.3 Despliegue con Docker Compose

```powershell
Copy-Item .env.example .env      # y cambiar los secretos
make up                          # o: docker compose -f docker-compose.yml -f compose.gpu.yaml up -d
# El corte y el champion viven en la máquina; los contenedores montan data/ y artefactos/
python -m basecards.ingesta --csv <ruta>\base_cards_sintetica.csv --corte 202609 --validar
python -m basecards.modelo.entrenar --corte 202609
make demo                        # o: docker compose -f docker-compose.yml --profile e2 run --rm mpdc
```

- **Servicio `api`:** monta `config/`, `data/` y `artefactos/` en solo lectura, así que al arrancar
  carga el MPDC y expone sus rutas junto a `/health` y `/copiloto/preguntar`.
- **Servicio `mpdc` (perfil `e2`):** corre `basecards.modelo.demo` en la red interna, donde están
  Postgres y Redis. Recorre E1 (dictamen del corte), E2 (scoring con transporte) y E3 (toma el
  evento de Redis y corre K-01 sobre las predicciones de Postgres).
- **Sin Docker:** `python -m basecards.modelo.demo` hace lo mismo con Parquet y JSON.

Con el corte 202609, `docker compose --profile e2 run --rm mpdc` da:

- **E1:** dictamen apto.
- **E2:** 2,179,666 predicciones copiadas al Postgres del compose y el evento publicado en su Redis.
- **E3:** toma el evento de Redis y lee las predicciones de Postgres. Encuentra 24 hallazgos K-01 (21
  de severidad media, 2 alta y 1 crítica), los mismos que con el Parquet.

Tarda ~3.5 min, más la construcción de la imagen la primera vez (~3 min). La imagen necesita
`libgomp1`: sin el runtime de OpenMP, LightGBM no se importa y la API tampoco arranca.

### 9.4 KPIs del MPDC para la demo

Champion v1, entrenado con PERF_MONTH ≤ 202608 (1,025,588 filas y 62,471 cohortes). Son los KPIs
del PRD §12.1, medidos en el backtest fuera de tiempo (4 orígenes: 202505, 202508, 202511 y 202602)
y registrados en MLflow. Las metas son las del Manual §5.3.

| KPI | Tasa NCL | Tasa Over30 | Margen por cuenta | Meta |
|---|---|---|---|---|
| Pérdida pinball q05 / q50 / q95 | 0.0017 / 0.0068 / 0.0024 | 0.0027 / 0.0116 / 0.0033 | 25.9 / 84.1 / 21.8 | — |
| Pinball q50 de la curva promedio / del árbol | 0.0230 / 0.0092 | 0.0345 / 0.0164 | 274.5 / 171.2 | superarlos |
| Mejora de la pinball q50 contra curva / árbol | **70.6% / 26.2%** | **66.5% / 29.5%** | **69.4% / 50.9%** | > 0 |
| MAE / RMSE ponderados | 0.0135 / 0.0275 | 0.0231 / 0.0354 | 168.2 / 476.3 | — |
| MAE de la curva / del árbol | 0.0460 / 0.0183 | 0.0690 / 0.0328 | 549.0 / 342.3 | superarlos |
| Cobertura 5–95 cruda → con CQR | 85.6% → **89.7%** | 87.2% → **89.9%** | 85.8% → **89.9%** | 90% ± 5 pp |
| Cobertura CQR DARIA / Recalibration | 88.8% / 89.8% | 90.7% / 90.0% | 90.9% / 89.9% | 90% ± 5 pp |
| Cobertura en las filas del corte (fuera de tiempo real) | 94.6% | 92.7% | — | 90% ± 5 pp |
| Spearman del ranking estrategia × segmento | — | — | **0.992** | — |

| KPI de M4 (Over30 a 3 MOB) | Resultado | Meta |
|---|---|---|
| MAPE agregado por estrategia × cosecha × MOB | **1.7%** | ≤ 15% |
| MAPE por celda / WAPE | 9.5% / 7.3% | — |

- **Cobertura y baselines:** el MPDC supera a los dos baselines en los 3 indicadores y en los 4
  orígenes. La cobertura con CQR queda dentro de la meta en las dos familias.
- **Filas del corte:** la banda cubre algo más que el 90% nominal, pero sigue dentro de la meta.
- **Operación:** el scoring del corte tarda ~1.5 min (~2 min con Postgres), `POST /score-cohorte`
  responde en ~70 ms y los tableros cargan el corte en 1.4–3 s.
