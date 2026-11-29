# Arquitectura del sistema Base Cards

Este documento describe la arquitectura de extremo a extremo de la plataforma de IA para Data Science sobre el cubo Base Cards. Se organiza en cuatro bloques: visión general y acotamiento; núcleo analítico y modelos de ML; orquestación multiagente; y mapa de ejecución. Cada bloque abre con una síntesis conceptual y continúa con el detalle de contratos, estado, datos y componentes. Las referencias de archivo que completan el contrato arquitectónico se identifican con la etiqueta literal `(pendiente / archivo)`.

## 1. Visión general, stack tecnológico y acotamiento del sistema

### 1.1 Síntesis

Base Cards es una plataforma local para validar cortes agregados de cartera, pronosticar el desempeño esperado por cohorte, detectar desviaciones, diagnosticarlas, convertirlas en tickets y producir artefactos ejecutivos verificados. Opera sobre el cubo agregado de tarjetas de crédito, sin datos por cuenta, sin acceso a la base principal del banco y sin APIs externas de LLM.

El flujo global se organiza en ocho etapas de orden fijo:

- **E0, plataforma común:** identidad, contexto de ejecución, orquestación, LLM local, memoria, política, API y observabilidad.
- **E1, ingesta y validación determinista:** carga del corte, normalización, tipado, reglas y dictamen.
- **E2, modelo de ML:** entrenamiento, calibración, backtest, registro y scoring del MPDC (Modelo de Pronóstico de Desempeño por Cohorte).
- **E3, detección de desviaciones y diagnóstico:** comparación contra la curva esperada, hallazgos K-01 y diagnóstico asistido.
- **E4, tickets y escalamiento:** prioridad, confianza, política de acciones, bandeja local y dictamen final.
- **E5, Copiloto de análisis:** consulta y análisis de solo lectura con salida estructurada y memo.
- **E6, generación de archivos:** skills, métricas, gráficas, narrativa, ensamblaje, verificación y conversión.
- **E7, revisión, publicación y auditoría:** aprobación humana, versión publicada y registro inmutable.

La arquitectura separa tres responsabilidades. El código determinista valida, calcula, renderiza y aplica permisos; los nodos generativos interpretan evidencia y redactan; la política y la revisión humana controlan las acciones irreversibles. El LLM interviene en E3, E5 y E6, y en la clasificación de mensajes de texto libre del supervisor E0. No calcula cifras, no decide prioridades, no autoriza herramientas y no publica archivos.

### 1.2 Stack tecnológico global

**Runtime y empaquetado.** Python 3.13 con el paquete `basecards` en layout `src/`. `pyproject.toml` concentra las versiones exactas de ejecución y desarrollo. Pydantic 2.14.3 modela contratos y Pydantic Settings 2.16.3 resuelve los perfiles S, M y L; structlog 26.1.0 produce logs estructurados.

**Orquestación y modelos.** LangGraph 1.2.21 aporta `StateGraph`, `Send`, `interrupt()` y `Command(resume=...)`; LangChain Core 1.8.0 y LangChain Ollama 1.1.0 conectan el modelo; `langgraph-checkpoint-postgres` 3.2.0 persiste checkpoints. El MVP usa `ChatOllama` en los perfiles S y M y vLLM en el perfil L. Los modelos de referencia son `qwen3.5:9b`, `qwen3.8:27b` y `gpt-oss:120b`; los embeddings son `qwen3-embedding:0.6b` y `qwen3-embedding:8b`. Cada llamada envía `num_ctx` de forma explícita con valores de 16 384, 32 768 o 65 536 tokens, y la fábrica rechaza destinos fuera de loopback o de red privada.

**API, identidad y persistencia.** FastAPI 0.162.7 y Uvicorn 0.54.0 exponen la API; PyJWT 2.15.1 valida JWT RS256 contra JWKS; Keycloak 26.8.2 emite identidad OIDC; `sse-starlette` 3.7.0 cubre el streaming. PostgreSQL 17 con pgvector 0.8.7 conserva datos, checkpoints, memoria, vectores, tickets y auditoría; Redis 8.10.3 gestiona cola y caché; psycopg 3.3.9 conecta la base.

**Datos y validación.** pandas 3.1.1 y PyArrow 26.0.1 preparan y serializan el cubo; DuckDB 2.0.0 consulta Parquet en solo lectura; Pandera 0.36.0, JSON Schema 4.26.0 y PyYAML 6.0.3 validan paquetes, predicciones y skills; NumPy 2.5.4 sostiene los cálculos numéricos.

**Núcleo analítico y ML.** scikit-learn 1.7.2 implementa los modelos auxiliares de anomalías, prioridad y baselines. El MPDC se contrata con gradient boosting cuantílico de LightGBM, calibración CQR (regresión cuantílica conformalizada), atribuciones SHAP y registro en MLflow. El entrenamiento, el scoring, el backtest y el registro se referencian en `src/basecards/ml/entrenar.py (pendiente / archivo)`, `src/basecards/ml/scoring.py (pendiente / archivo)` y `src/basecards/ml/registro.py (pendiente / archivo)`; las dependencias de entrenamiento se incorporan con ese módulo.

**Documentos y gráficas.** python-pptx 1.0.2, python-docx 1.2.0, openpyxl 3.1.5, xlsxwriter 3.3.1, ReportLab 5.1.0, pypdf 7.1.0, matplotlib 3.11.2, markdown 3.11.3, Jinja2 3.1.6 y lxml 6.1.3 cubren ensamblaje, lectura, conversión y verificación de artefactos.

**Aislamiento, conversión y despliegue.** `SandboxRunner` ejecuta LibreOffice sin interfaz y Poppler dentro de un contenedor sin red, con límites de CPU, memoria y tiempo. Docker Compose declara PostgreSQL, Redis, Ollama, Keycloak y la API; los perfiles S, M y L ajustan modelo, ventana y concurrencia. Kubernetes, Helm, vLLM replicado, S3 interno, Vault y SIEM pertenecen al despliegue de producción y se referencian como `infra/helm/basecards/ (pendiente / archivo)`.

**Calidad.** pytest 9.2.0 y Ruff 0.17.5 sostienen pruebas unitarias, pruebas de integración con PostgreSQL opcional y análisis estático con línea de 100 caracteres.

### 1.3 Acotamiento y decisiones de diseño

El sistema trabaja con el cubo agregado Base Cards. La unidad analítica es una fila de cohorte × MOB (meses desde la apertura); la cohorte se identifica por `VINTAGE`, `STRATEGY`, `STRATEGY_SEGMENT`, `PRODUCT`, `CHANNEL`, `AGE_TAG` y `SCORE_TAG`. No recibe datos por cuenta, no modifica el cubo y no expone una terminal de texto libre al LLM.

| Dimensión | Incluido en el MVP | Fuera de alcance |
|---|---|---|
| Datos | Cubo sintético de cerca de 1 millón de filas, 22 variables y siete dimensiones de originación; CSV de entrada y Parquet tipado de trabajo. | Otros cubos y áreas del banco; datos por cuenta; acceso o escritura sobre la base principal; modificación del cubo. |
| Núcleo analítico | MPDC de nueve modelos, modelo auxiliar M4, backtest con origen móvil, registro de modelos, tabla de predicciones y API de scoring. | Modelos para carteras distintas del cubo Base Cards; operación con datos reales dentro del MVP. |
| Agentes | Supervisor de intención, Soporte de Datos, Copiloto, Presentaciones y Documentos, y Grafo de Tarea. | Terminal libre, instalación de paquetes, acceso a internet, cierre o borrado de tickets, publicación sin aprobación. |
| Artefactos | `.pptx`, `.docx`, `.xlsx`, `.pdf`, `.md`, `.html`, `.csv`, `.parquet`, `.json`, `.png` y `.svg`, con verificación de cifras. | Formatos propietarios `.pbix`, `.twbx` y `.vsdx`; salidas sin reporte de verificación. |
| Operación | Docker Compose en una máquina Linux o Windows con Ollama o vLLM local, Keycloak local y PostgreSQL con pgvector. | Kubernetes, Helm, S3 interno, Vault, SIEM y federación con el directorio corporativo dentro del MVP. |

Las decisiones de diseño que sostienen el acotamiento son:

- **Determinismo primero.** Esquema, reglas, ratios, permisos, rutas y formato de salida pertenecen al código.
- **LLM local.** Ollama en el MVP y vLLM en producción; no se envían datos a APIs externas.
- **Orden fijo.** El grafo define la secuencia; el LLM no decide qué etapa saltar.
- **Handoff estructurado.** Entre etapas viajan métricas, hallazgos, evidencia, predicciones o contenido, no conversaciones completas.
- **Marcadores en lugar de cifras.** La narrativa usa `{{m.<metrica>.<cohorte>.<MOBn>|<formato>}}`; el código inserta el valor formateado.
- **Humano en el ciclo.** Toda acción irreversible requiere `interrupt()` y una decisión autenticada.
- **Aislamiento.** Los agentes leen fuentes autorizadas; el código generado y las conversiones usan un sandbox sin red.
- **Estado centralizado.** PostgreSQL conserva checkpoints, preferencias, evidencia, tickets y auditoría; los servicios no guardan estado local.
- **Datos sintéticos.** El MVP demuestra método y pipeline; sus métricas no describen el desempeño real de la cartera.

El MVP cubre el cubo Base Cards, las skills de negocio, los formatos estándar, la validación de corte, el MPDC, el diagnóstico, el Copiloto, la generación de archivos y la revisión humana. Quedan fuera del acotamiento los cubos de otras áreas, los formatos propietarios de herramientas específicas y el acceso a la base principal del banco. La etiqueta `(pendiente / archivo)` identifica las referencias que completan el contrato arquitectónico.

### 1.4 Diagrama Mermaid — Nivel 1: arquitectura macro

```mermaid
flowchart LR
    U[Analista, dueño de datos o líder de riesgo] --> ID[Keycloak OIDC y JWT]
    ID --> API[FastAPI]
    API --> Q[Redis: cola de trabajos]
    Q --> W[Workers LangGraph]

    D[(CSV o Parquet del cubo)] --> E1[E1 Ingesta y validación]
    E1 --> E2[E2 MPDC: entrenamiento y scoring]
    E2 --> P[(predicciones_cohorte)]
    P --> E3[E3 K-01 y diagnóstico]
    E3 --> E4[E4 Política y tickets]
    P --> E5[E5 Copiloto]
    P --> E6[E6 Archivos]
    E5 --> E6

    W --> E1
    W --> E3
    W --> E5
    W --> E6
    W --> LLM[Ollama o vLLM local]
    W --> DB[(PostgreSQL y pgvector)]
    W --> FS[(Workspaces, artefactos y skills)]
    W --> SB[SandboxRunner sin red]
    E6 --> V[Verificación RB-06]
    V --> H[Revisión humana E7]
    H --> O[.pptx, .docx, .xlsx, .pdf o datos]
    W --> AUD[(Auditoría y observabilidad)]
    E4 --> AUD
    H --> AUD
```

## 2. Arquitectura de modelos de ML y núcleo analítico

### 2.1 Síntesis

El núcleo analítico transforma un corte validado en indicadores observados, curvas esperadas y evidencia de desviación. La unidad de trabajo es la cohorte × MOB. El diseño evita fuga temporal y separa el entrenamiento del consumo: E2 produce un contrato de predicciones que E3, E5, E6 y los dashboards consumen sin acceder al modelo interno.

### 2.2 Contrato de datos y preparación

La entrada primaria es un CSV de cerca de 1 millón de filas con las 22 variables del diccionario. Los datos son sintéticos y conservan la estructura del cubo real. La llave de cohorte combina `VINTAGE`, `STRATEGY`, `STRATEGY_SEGMENT`, `PRODUCT`, `CHANNEL`, `AGE_TAG` y `SCORE_TAG`; la llave de fila agrega `MOB`. El mes de desempeño se deriva como `PERF_MONTH = VINTAGE + MOB` meses.

La preparación ejecuta cuatro pasos deterministas:

1. **Carga y normalización.** `cargar_csv` acepta encabezados de negocio o códigos `dummiN`; `normalizar_catalogos` aplica N-01 y recorta espacios finales; `castear_tipos` fija enteros, reales y textos.
2. **Tipado y serialización.** El DataFrame se convierte una vez a Parquet con tipos explícitos; DuckDB lo consulta en solo lectura.
3. **Validación por familias.** `evaluar_esquema` cubre R-01, R-02, R-13 y R-18; `evaluar_r` cubre R-03 a R-12 y R-14 a R-17; `evaluar_p` cubre P-01 a P-07; `evaluar_c` cubre C-01 a C-03.
4. **Dictamen.** `validar_corte` devuelve `ResultadoE1` con fecha de corte, dictamen `apto` o `no apto`, filas, filas normalizadas, hallazgos y detalle. Las filas con fallas críticas no alimentan el entrenamiento.

Las reglas operativas viven en `config/reglas/base_cards.yaml`. `config/indicadores.yaml` fija los denominadores: `ENRAMTS` para NCL por saldo, `ENRACCTS` para Over30 por cuentas y `ACCOUNTS` para margen por cuenta. `config/predicciones.yaml` fija el contrato de `predicciones_cohorte`, la exposición mínima de 200 cuentas y el umbral de monto crítico. La línea base de calidad se mide antes de cualquier prueba: los errores sembrados se aplican sobre una copia y se comparan contra las reglas que ya fallan en el CSV original.

### 2.3 Features, objetivos y prevención de fuga

El MPDC predice tres indicadores por cohorte y MOB:

- tasa NCL del mes = `NCLAMTS / ENRAMTS`;
- tasa Over30 = `OVER30ACCTS / ENRACCTS`;
- margen por cuenta = `(REVENUE - NCLAMTS - EXPENSES_TOTAL) / ACCOUNTS`.

Las features son `MOB`; las siete dimensiones como categóricas; `FAMILIA` de estrategia, Recalibration o DARIA; `SCORE_ORD`, la posición del rango de score dentro de su familia; el mes del año de `VINTAGE`; y las variables de originación tomadas del MOB 0 de la misma cohorte: logaritmo de `ACCOUNTS`, línea promedio `CREDITLINESAMTS / ACCOUNTS` y utilización inicial `ENRAMTS / CREDITLINESAMTS`.

La prevención de fuga es estructural: ninguna feature usa métricas del mismo MOB que se predice ni de MOB posteriores. Se excluyen las filas que fallan reglas críticas y las celdas con `ENRACCTS < 200`; el reporte de entrenamiento indica cuántas filas se excluyen por cada motivo. Los pesos de entrenamiento son `ENRAMTS` para NCL, `ENRACCTS` para Over30 y `ACCOUNTS` para margen.

### 2.4 Modelo MPDC, calibración y validación

El MPDC usa regresión cuantílica con gradient boosting de LightGBM, cuantiles 0.05, 0.50 y 0.95 y pérdida pinball. Se entrena un modelo por indicador y por cuantil: nueve modelos. Los hiperparámetros iniciales son `n_estimators=600`, `learning_rate=0.03`, `num_leaves=31`, `min_child_samples=50`, `subsample=0.8`, `colsample_bytree=0.8` y `random_state=42`; se ajustan con validación temporal.

La calibración CQR se aplica sobre una ventana separada para que la banda 5–95 conserve la cobertura declarada en cohortes jóvenes. Si `q05 > q50` o `q50 > q95` en alguna fila, los tres valores se ordenan. Para DARIA 2.0, con solo MOB 0–1, el intervalo se amplía con un factor calibrado en el backtest.

El modelo auxiliar M4 pronostica la tasa Over30 a tres MOB con `LGBMRegressor(objective="regression_l1")`, rezagos de la tasa observada en t, t−1 y t−2, y su pendiente. Los baselines interpretables son la curva promedio por MOB y familia de estrategia y un `DecisionTreeRegressor(max_depth=6)`.

La validación es fuera de tiempo con origen móvil: se entrena con `PERF_MONTH <= T-6`, se evalúa en `T-5 ... T` y se repiten cuatro orígenes. Se registran pérdida pinball por cuantil, MAE y RMSE ponderados, cobertura del intervalo 5–95, MAPE de Over30 a tres MOB y correlación de Spearman del ranking de estrategias. La cobertura objetivo es 90 % ± 5 puntos porcentuales y el MAPE de Over30 a tres MOB tiene KPI ≤ 15 %.

Un modelo nuevo recibe el alias `champion` en MLflow solo si mejora la pérdida pinball del cuantil 0.50 en el backtest y su cobertura queda entre 85 % y 95 %. En la entrega, el champion se entrena con el corte anterior derivado, hasta 202608, y puntúa el corte 202609; así la detección de E3 es una prueba fuera de tiempo real. La ficha del modelo sigue la estructura de la guía SR 11-7: propósito, datos, metodología, desempeño, limitaciones y monitoreo. TreeSHAP sobre el modelo del cuantil 0.50 entrega los drivers de cada predicción.

### 2.5 Salidas, gobierno y modelos auxiliares

El registro de MLflow conserva los nueve modelos MPDC, el modelo M4, la ficha del modelo y el alias `champion`. La tabla `predicciones_cohorte` conserva, por cohorte y `MOB`, `q05`, `q50` y `q95` de cada indicador, el valor observado, la desviación normalizada, la bandera `fuera_de_intervalo`, los tres drivers principales y la versión del modelo; cada corte deja además un export Parquet con el mismo contrato para consumo analítico.

La API `POST /score-cohorte` recibe una cohorte, una lista de MOB y, opcionalmente, un valor observado; devuelve el modelo y su versión, la curva esperada, el margen esperado, el nivel de riesgo, la desviación y los drivers. La vista `ranking_estrategias` ordena estrategia y segmento por margen esperado ajustado por riesgo. Al terminar el scoring, E2 publica el evento `predicciones_listas(corte_id, version_modelo)`.

Los modelos auxiliares completan la evidencia:

- **Anomalías de carga.** C-02 usa mediana y MAD (desviación absoluta mediana) sobre la variación de totales por cosecha y alerta si `|z| > 3.5`; C-03 usa `IsolationForest(n_estimators=200, contamination=0.01, random_state=42)` sobre las variaciones relativas por celda y entrega las 50 celdas de mayor puntaje como evidencia.
- **Prioridad.** La fase 1 combina severidad, filas afectadas, monto y antigüedad de la cosecha; la fase 2 reemplaza el puntaje por `LogisticRegression(class_weight="balanced")` multiclase cuando existen al menos 200 tickets con feedback.
- **Similitud de incidentes.** Embeddings `qwen3-embedding` en pgvector con índice HNSW, BM25 sobre el mismo texto y Reciprocal Rank Fusion con `k=60` devuelven los cinco incidentes más parecidos.
- **Confianza.** `confianza = 0.4 × evidencia_cuantitativa + 0.3 × similitud_max_incidente + 0.3 × consistencia`, con umbral de revisión manual de 0.6.
- **Revisión humana.** `requiere_revision_humana` es verdadero si el LLM lo pide, si la confianza es menor que el umbral, si se agotaron los pasos, si la salida no pasó el esquema tras los reintentos o si una referencia de evidencia no corresponde a una llamada real.

### 2.6 Interacción del stack en esta capa

1. E1 entrega un Parquet tipado y un dictamen; las filas con fallas críticas quedan fuera del entrenamiento.
2. El entrenamiento produce modelos versionados, ficha de modelo y predicciones; MLflow conserva parámetros, métricas, hash del corte y alias.
3. La validación de predicciones comprueba llave de cohorte, `MOB`, cuantiles, observado, desviación, exposición, drivers y versión del modelo.
4. E3 consume el DataFrame de predicciones y crea K-01 con `evaluar_k01`; no accede al objeto del modelo.
5. E5 y E6 consumen el contrato de predicciones, no el modelo interno.
6. Las métricas de las skills siguen otro camino determinista: `metrics.yaml` y `schema.json` se validan, se traducen a SQL cerrado de DuckDB y devuelven un diccionario de marcadores.
7. scikit-learn cubre los modelos auxiliares; pandas, PyArrow, Pandera y DuckDB cubren preparación, validación y consulta.

### 2.7 Diagrama Mermaid — Nivel 2: pipeline de datos e inferencia ML

```mermaid
flowchart TD
    C[CSV del corte] --> LOAD[cargar_csv]
    LOAD --> N[normalizar_catalogos N-01]
    N --> T[castear_tipos y esquema]
    T --> R[Reglas R, P, N y C]
    R -->|dictamen apto| PARQ[(Parquet tipado)]
    R -->|fallas críticas| H1[Dictamen no apto]

    PARQ --> FE[Features cohorte x MOB]
    FE --> SPLIT[Rolling origin temporal]
    SPLIT --> MPDC[MPDC: nueve modelos cuantílicos]
    MPDC --> CAL[CQR y backtest]
    CAL --> REG[MLflow: champion y ficha]
    REG --> SCORE[Scoring del corte]
    SCORE --> PRED[(predicciones_cohorte)]

    PRED --> K[K-01: observado fuera de q05 y q95]
    PRED --> COP[E5 Copiloto]
    PRED --> DOC[E6 skills y gráficas]
    PRED --> DASH[Dashboards]

    SK[metrics.yaml y schema.json] --> DSL[Parser DSL cerrado]
    PARQ --> DSL
    DSL --> SQL[SQL DuckDB de solo lectura]
    SQL --> M[Diccionario de marcadores]
    M --> DOC
```

## 3. Arquitectura multiagente y orquestación no lineal

### 3.1 Síntesis

El sistema no es un agente lineal porque cada etapa tiene una autoridad y una salida distinta. Los nodos deterministas validan y calculan; los subagentes LLM interpretan o redactan; la política limita herramientas; el estado permite reanudar y auditar; `Send` expresa trabajo independiente; `interrupt()` separa la propuesta de la acción irreversible. El orden de negocio se conoce de antemano y lo fija el grafo, no un LLM que decida a quién llamar.

El único enrutamiento con LLM es la clasificación de un mensaje de texto libre en E0. Los eventos del sistema, como la carga de un corte o la revalidación, se enrutan por tipo en código. Un mensaje fuera de alcance recibe una respuesta fija y no ejecuta herramientas.

### 3.2 E0: plataforma común

La API valida el JWT y crea un `RunContext` con `run_id`, `user_id`, `roles`, `area`, `session_id`, `agente` y `actuando_por`. El `thread_id` adopta el formato `{user_id}:{session_id}:{agente}`. La identidad viaja en `config["configurable"]`; las herramientas la leen con `contexto_desde_config` y la identidad no pertenece a los argumentos que genera el LLM. Los roles humanos son `analista`, `dueno_datos`, `lider_riesgo`, `admin` y `auditor`; cada agente usa una cuenta de servicio con permisos mínimos.

`crear_chat_model` construye `ChatOllama` con modelo, temperatura, semilla y contexto. `verificar_contexto` carga el modelo, consulta la ventana asignada y bloquea las rutas de agentes si es menor que `LLM_NUM_CTX`; `leer_tokens` registra los tokens leídos en cada respuesta. El loop ReAct común usa `EstadoReAct` con mensajes, llamadas, contexto precargado, pasos, tokens, salida, bandera de revisión y contadores de cierre sin evidencia, reintentos, resumen y motivo de cierre.

`policy.check` verifica catálogo de herramientas, rol, efecto, límites, SQL de solo lectura, confianza y prioridad. El envoltorio `herramienta_segura` registra el resultado y acota la salida; `herramientas_de` entrega a cada agente solo su lista permitida; `registrar_regla` y `suscribir_bitacora` son los puntos de extensión para reglas de tickets y auditoría. `PostgresSaver` guarda checkpoints; `PostgresStore` guarda preferencias; `archivar_checkpoints` aplica la retención de 30 días; `ensamblar_contexto` ordena y acota el contexto del prompt.

La API expone `GET /health`, `POST /copiloto/preguntar` y `POST /aprobaciones/{id}`. El supervisor de intención se referencia en `src/basecards/agentes/supervisor.py (pendiente / archivo)` y clasifica mensajes de texto libre con salida estructurada; los eventos se enrutan por código.

### 3.3 E1–E4: Agente de Soporte de Datos

E1 encadena carga, normalización, esquema, reglas y anomalías mediante `validar_corte` y `validar_dataframe`. El resultado incluye dictamen, hallazgos y detalle. E3 lee las predicciones con `cargar_predicciones`, aplica K-01 con `evaluar_k01` y crea desviaciones mediante `comparar_curva_esperada`; `validar_corte_e1_e3` consolida y enriquece los hallazgos de E1 y K-01.

La consolidación agrupa un ticket por regla y corte, con conteo, porcentaje de filas afectadas, monto y una muestra de 20 filas; para K-01 agrupa por cohorte. El enriquecimiento calcula prioridad, confianza y el diagnóstico determinista de respaldo. Cada hallazgo recibe contexto precargado de regla, incidentes similares y documentación; el subagente `diagnosticar` ejecuta un loop ReAct con máximo de ocho pasos y devuelve un JSON que cita `llamada_id`. El cierre recalcula confianza y `requiere_revision_humana` en código. Si el LLM no está disponible, el corte se dictamina igual y cada ticket sale con la plantilla determinista de su regla.

E4 aplica la tabla de decisión de `config/politica.yaml`: severidad, prioridad y confianza se convierten en acciones reversibles, notificación o dictamen. La bandeja local de tickets y su conector MCP o REST comparten el contrato `TicketBackend` con `crear`, `comentar`, `actualizar_campos`, `consultar` y `buscar`; el conector replica los tickets de forma idempotente y nunca mapea cierre o borrado.

### 3.4 E5: Copiloto de análisis

El Copiloto es un grafo de orden fijo: Triage → Análisis → Reporte → Cierre. Triage clasifica la pregunta en riesgo, rentabilidad, comparación de estrategias o fuera de alcance y extrae cohortes y filtros a un JSON. Análisis ejecuta un loop ReAct con herramientas de solo lectura y máximo de ocho iteraciones. Reporte redacta el JSON final y el borrador de memo con marcadores. Cierre valida el esquema, comprueba que la evidencia cite llamadas reales, calcula confianza y decide `requiere_revision_humana`.

Las herramientas del Copiloto son las de lectura de Soporte más `modelo_comparar_estrategias`; `draft_risk_memo` y `recommend_action` solo producen texto y JSON; `datos_exportar` y `docx_ensamblar` permiten exportar el memo. El Copiloto no tiene herramientas de escritura. La salida contiene nivel de riesgo, rentabilidad esperada, evidencia, drivers, acción sugerida, memo y bandera de revisión. Si el analista pide el memo como archivo, E6 recibe el JSON completo con su evidencia y las métricas usadas, no la conversación.

La ruta `POST /copiloto/preguntar` arma el `RunContext`, el `thread_id` y la configuración de ejecución. El grafo se referencia en `src/basecards/agentes/copiloto/grafo.py (pendiente / archivo)` con los nodos `triage`, `analisis`, `reporte` y `cierre`.

### 3.5 E6: Agente Creador de Presentaciones y Documentos

El grafo implementado en `src/basecards/agentes/presentaciones/grafo.py` usa `GraphState`, dependencias inyectables y reducers serializables. `GraphState` conserva skill, cohorte, rango MOB, fuente de datos, rutas de borrador y salida, métricas, gráficas, tablas, secciones, secciones de reintento, secciones redactadas, verificación, aprobaciones, auditoría, miniaturas, intentos de redacción, `llm_num_ctx` y error. `PresentacionesDependencies` inyecta `skill_validar`, `metricas_calcular`, `graficas_generar`, `pptx_ensamblar`, `documento_verificar_cifras`, `documento_convertir`, `documento_miniaturas`, `publicar`, el LLM y el `SandboxRunner`.

El flujo se compone de diez pasos:

1. `validar_skill` llama `skill_validar` y detecta borradores o diferencias de baseline.
2. `interrupt_skill` solicita al rol `lider_riesgo` la aprobación de una skill nueva o modificada; el nodo solo construye el payload y llama `interrupt()`, sin mover archivos ni escribir en base de datos.
3. `calcular_metricas` llama `metricas_calcular` con cohorte, MOB y fuente.
4. `planificar_graficas` distribuye con `Send` las gráficas `volumen_cosecha`, `curvas_over30`, `curvas_ncl` y `fuera_intervalo`; cada worker invoca `graficas_generar`.
5. `preparar_secciones` lee la sección `## Secciones` de `SKILL.md` y produce un objetivo por diapositiva.
6. `planificar_redaccion` lanza un `Send` por sección; `redactar_seccion` usa el LLM local con `options={"num_ctx": ...}` y reintenta una vez si detecta cifras literales.
7. `ensamblar_pptx` llama al ensamblador determinista con métricas, contenido, gráficas y tablas.
8. `verificar_cifras` llama `documento_verificar_cifras`; una discrepancia de texto vuelve a las secciones afectadas hasta dos intentos, y una discrepancia de tabla, celda o gráfica termina en error.
9. `preparar_revision` genera miniaturas mediante el `SandboxRunner` y `interrupt_publicacion` solicita la aprobación autenticada del rol `analista`.
10. `publicar` mueve el borrador solo después de cero discrepancias y aprobación; `convertir_pdf` delega en `documento_convertir` y el sandbox.

Las skills son carpetas con `SKILL.md`, `schema.json`, `metrics.yaml`, `charts.yaml` y `metadata.json`, con plantilla opcional. La skill aprobada `seguimiento-cosechas` declara siete secciones y las gráficas de volumen, Over30, NCL y cohortes fuera de intervalo. `metrics.yaml` usa un DSL cerrado con `sum`, `count`, `+ - * /`, constantes y filtros; `metricas_calcular` lo traduce a SQL de DuckDB y nunca usa `eval()`. `charts.yaml` declara tipo, título, ejes, series, bandas y topes de filas. El branding vive en `config/branding/banamex.yaml` y en las plantillas `template_banamex.pptx` y `template_banamex.docx`; el código aplica paleta, tipografía, márgenes y layouts sin consumir contexto del LLM.

### 3.6 E7: revisión, publicación y auditoría

E7 recibe borradores y decisiones de los agentes. El analista aprueba o rechaza el artefacto; el líder de riesgo aprueba skills nuevas o modificadas. La respuesta humana se conserva con actor, comentarios, timestamp y decisión. La auditoría registra entrada, salida, usuario, agente, modelo, skill, versión, hashes, decisión y fecha en una estructura append-only con cadena de hashes, y se exporta al SIEM del banco. La observabilidad registra trazas de agente en MLflow, métricas con OpenTelemetry y logs JSON.

La ruta `POST /aprobaciones/{id}` resuelve la aprobación y reanuda el grafo con `Command(resume=...)` y el mismo `thread_id`. El registro de auditoría se referencia en `src/basecards/seguridad/auditoria.py (pendiente / archivo)`.

### 3.7 Grafo de Tarea genérico

Una tarea nueva se define como skill + herramientas permitidas + entradas + salida + nivel de aprobación. El `SKILL.md` declara `allowed-tools`; el cargador intersecta esa lista con las herramientas que el rol del usuario tiene permitidas, de modo que una skill no puede otorgar más permisos de los que el usuario ya posee.

El grafo genérico planifica con LLM, distribuye pasos independientes con `Send`, integra resultados, verifica las reglas de la skill y, si corresponde, pausa con `interrupt()` antes de entregar el artefacto. Se referencia en `src/basecards/agentes/tarea/grafo.py (pendiente / archivo)`. Ejemplos de aplicación son el reporte semanal de KPIs, el lote de presentaciones, la conciliación de extractos, la calidad de datos de otro cubo, la ficha de modelo y el resumen del historial de incidentes.

### 3.8 Mecánica de no linealidad y contratos de LangGraph

LangGraph guarda el estado después de cada nodo mediante checkpoint. Una pausa se reanuda con `Command(resume=...)` usando el mismo `thread_id`; el nodo que contiene `interrupt()` no tiene efectos secundarios y la acción irreversible vive en el nodo siguiente. Las ramas de `Send` se reúnen mediante reducers como `operator.add`. Los ciclos de redacción son acotados por contadores del estado; los ciclos ReAct por pasos, llamadas repetidas y presupuesto de contexto. `config_loop` fija `max_concurrency` y `recursion_limit`; el perfil limita las peticiones simultáneas al LLM.

Los guardrails viven en código:

- **Tope de pasos.** `excede_tope` cierra el loop al alcanzar `MAX_PASOS_REACT`, ocho por subagente.
- **Antirrepetición.** `clave_llamada` bloquea una herramienta con los mismos argumentos normalizados y devuelve el aviso al modelo.
- **Presupuesto de contexto.** `excede_presupuesto` resume el historial al superar el 80 % de `LLM_NUM_CTX`; si aun así no cabe, cierra.
- **Salida válida.** El cierre valida el esquema con máximo dos reintentos que incluyen el error de validación.
- **Evidencia.** Cada elemento de evidencia cita `llamada_id`; una referencia inexistente se rechaza.
- **Revisión humana.** La bandera se calcula con la fórmula de confianza, los pasos agotados, el esquema y las referencias de evidencia.
- **Permisos.** `policy.check` se evalúa en el envoltorio de cada herramienta con el `RunContext`, no con el texto que produce el modelo.

### 3.9 Interacción del stack en esta capa

LangGraph 1.2.21 aporta el grafo explícito, los checkpoints en PostgreSQL, `interrupt()` y `Send`. `PostgresSaver` y `PostgresStore` conservan el estado de trabajo y las preferencias; Redis gestiona la cola y el semáforo global. La validación de skills usa Pydantic, JSON Schema y YAML; `metadata.json` conserva versión, autor, aprobador, fecha, hash y salidas. Las plantillas de branding y los ensambladores aplican formato de forma determinista. El sandbox ejecuta conversiones y código generado sin red. `policy.check` y `herramienta_segura` conectan permisos, identidad y bitácora con cada llamada.

### 3.10 Diagrama Mermaid — Nivel 3A: topología multiagente

```mermaid
flowchart TB
    EVT[Evento del sistema o mensaje] --> SUP[Supervisor E0]

    subgraph SUB_SOPORTE[Agente de Soporte de Datos]
        E1[E1 validar corte] --> E3[E3 K-01 y diagnóstico]
        E3 --> E4[E4 política y tickets]
    end

    subgraph SUB_COPILOTO[Copiloto de análisis]
        T[Triage] --> AN[Análisis ReAct]
        AN --> RP[Reporte]
        RP --> CI[Cierre en código]
    end

    subgraph SUB_PRES[Agente de Presentaciones y Documentos]
        VS[Validar skill] --> ME[Métricas DSL]
        ME --> GR[Gráficas Send]
        GR --> SE[Secciones]
        SE --> RE[Redacción Send]
        RE --> EN[Ensamblaje]
        EN --> VF[Verificación de cifras]
        VF --> AP[Aprobación humana]
    end

    TG[Grafo de Tarea]
    SUP -->|corte o revalidación| E1
    SUP -->|pregunta| T
    SUP -->|solicitud de archivo| VS
    SUP -->|tarea con skill| TG

    E2[(Predicciones MPDC)] --> E3
    E2 --> AN
    E2 --> ME
    E4 --> AUD[(Auditoría)]
    CI --> AUD
    AP --> AUD
    TG --> AUD
```

### 3.11 Diagrama Mermaid — Nivel 3B: ciclos y puntos de control

```mermaid
sequenceDiagram
    autonumber
    participant API
    participant G as Grafo LangGraph
    participant L as LLM local
    participant V as Verificador
    participant H as Humano
    participant SB as SandboxRunner

    API->>G: invoke(entrada, config[configurable])
    G->>G: validar_skill y comparar baseline
    Note over G,API: checkpoint PostgresSaver con thread_id user_id:session_id:agente
    alt skill nueva o modificada
        G->>H: interrupt_skill(diff, versión, deck de ejemplo)
        H-->>G: Command(resume=decisión)
        alt rechazo
            G-->>API: fin sin métricas ni ensamblaje
        end
    end
    G->>G: calcular_metricas y generar_grafica en paralelo
    par por sección
        G->>L: redactar_seccion(objetivo, resumen, num_ctx)
        L-->>G: texto con marcadores
    end
    alt cifra literal o marcador inválido
        G->>L: reintento con feedback
        L-->>G: segunda respuesta
    end
    G->>G: ensamblar_pptx
    G->>V: documento_verificar_cifras
    alt discrepancia solo de texto y quedan intentos
        G->>G: preparar_reintento y volver a redactar
    else discrepancia de tabla, celda o gráfica
        G-->>API: error terminal sin publicación
    else cero discrepancias
        G->>H: interrupt_publicacion(artefacto, miniaturas)
        H-->>G: Command(resume=aprobación)
        alt aprobado
            G->>G: publicar
            G->>SB: documento_convertir
            SB-->>G: PDF verificado
        else rechazado
            G-->>API: conservar borrador y terminar
        end
    end
```

## 4. Mapa de ejecución: archivos, funciones y disparadores

### 4.1 Síntesis

La ejecución inicia en la API o en un evento de corte, pasa por un worker y termina en un resultado estructurado o un artefacto auditado. El mapa organiza los módulos del árbol y los contratos arquitectónicos; las referencias que completan el contrato se marcan con `(pendiente / archivo)`. Las funciones listadas son las que activan cada capacidad; en los módulos de contrato, los nombres describen la interfaz esperada.

### 4.2 Tabla de ejecución

| Etapa / capacidad | Archivo(s) | Función(es) activada(s) | Evento / condición disparadora |
|---|---|---|---|
| E0 configuración | `src/basecards/plataforma/config.py` | `Perfil`, `PerfilHardware`, `Settings`, `obtener_settings` | Arranque del proceso o lectura de entorno. |
| E0 LLM | `src/basecards/plataforma/llm.py` | `crear_chat_model`, `crear_embeddings`, `verificar_contexto`, `leer_tokens` | Arranque de API o worker; cada llamada exige ventana válida. |
| E0 identidad | `src/basecards/api/auth.py`; `src/basecards/plataforma/contexto.py` | `decodificar_jwt`, `contexto_desde_claims`, `obtener_contexto`, `contexto_desde_config`, `thread_id` | Petición con JWT autenticada. |
| E0 ReAct | `src/basecards/plataforma/loop_react.py`; `src/basecards/plataforma/estado.py`; `src/basecards/plataforma/guardrails.py` | `construir_loop_react`, `config_loop`, `estado_inicial`, `excede_tope`, `excede_presupuesto`, `clave_llamada` | Subagente de diagnóstico, análisis o redacción. |
| E0 seguridad | `src/basecards/plataforma/policy.py`; `src/basecards/plataforma/herramientas.py` | `check`, `herramienta_segura`, `herramientas_de`, `registrar_regla`, `suscribir_bitacora` | Cada llamada de herramienta. |
| E0 memoria | `src/basecards/plataforma/memoria.py`; `src/basecards/plataforma/contexto_prompt.py` | `crear_checkpointer`, `crear_store`, `olvidar_preferencias`, `archivar_checkpoints`, `ensamblar_contexto` | Compilación de grafo, reanudación o gestión de preferencias. |
| E0 supervisor | `src/basecards/agentes/supervisor.py (pendiente / archivo)` | `clasificar_intencion`, `enrutar_evento` | Mensaje de texto libre o evento del sistema. |
| E1 ingesta y validación | `src/basecards/soporte/carga.py`; `src/basecards/soporte/pipeline_e1.py`; `src/basecards/soporte/reglas/r_reglas.py`; `src/basecards/soporte/reglas/p_reglas.py`; `src/basecards/soporte/reglas/c_reglas.py` | `cargar_csv`, `normalizar_catalogos`, `castear_tipos`, `perf_month`, `mob_max`, `corte_anterior_derivado`, `validar_corte`, `validar_dataframe`, `evaluar_esquema`, `evaluar_r`, `evaluar_p`, `evaluar_c` | Corte cargado, revalidación o programación. |
| E2 MPDC | `src/basecards/ml/entrenar.py (pendiente / archivo)`; `src/basecards/ml/scoring.py (pendiente / archivo)`; `src/basecards/ml/registro.py (pendiente / archivo)` | `entrenar_mpdc`, `backtest_rolling_origin`, `calibrar_cqr`, `puntuar_corte`, `registrar_champion`, `generar_model_card` | Corte apto y ventana de entrenamiento. |
| E2 predicciones | `src/basecards/soporte/predicciones/loader.py`; `src/basecards/soporte/predicciones/esquema.py`; `src/basecards/soporte/predicciones/mock.py`; `config/predicciones.yaml` | `cargar_predicciones`, `validar_esquema_predicciones`, `generar_predicciones_mock` | Evento `predicciones_listas` o consumo de K-01. |
| E2 API de scoring | `src/basecards/api/rutas_score.py (pendiente / archivo)`; `src/basecards/api/app.py` | `montar_score_cohorte`, `puntuar_cohorte` | `POST /score-cohorte`. |
| E3 desviación | `src/basecards/soporte/pipeline_e3.py`; `src/basecards/soporte/reglas/k_reglas.py` | `comparar_curva_esperada`, `validar_corte_e1_e3`, `evaluar_k01` | Predicciones y observados disponibles. |
| E3 enriquecimiento | `src/basecards/soporte/consolidar.py`; `src/basecards/soporte/enriquecer.py`; `src/basecards/soporte/prioridad.py`; `src/basecards/soporte/confianza.py`; `src/basecards/soporte/diagnostico_determinista.py` | `consolidar_hallazgos`, `enriquecer_hallazgos`, `calcular_prioridad`, `calcular_confianza`, `diagnosticar_determinista` | Hallazgos E1 y K-01 consolidados. |
| E4 política | `src/basecards/soporte/politica.py`; `src/basecards/plataforma/policy.py`; `config/politica.yaml` | `aplicar_politica`, `check` | Hallazgo con prioridad y confianza. |
| E4 tickets | `src/basecards/tickets/ (pendiente / archivo)` | `crear`, `comentar`, `actualizar_campos`, `consultar`, `buscar` | Política autoriza una acción reversible. |
| E5 HTTP | `src/basecards/api/rutas_copiloto.py` | `preguntar`, `invocar_copiloto` | `POST /copiloto/preguntar`. |
| E5 grafo | `src/basecards/agentes/copiloto/grafo.py (pendiente / archivo)` | `triage`, `analisis`, `reporte`, `cierre` | Pregunta clasificada. |
| E6 skills | `src/basecards/herramientas/skills.py`; `skills/aprobadas/seguimiento-cosechas/` | `skill_validar`, `skills_listar`, `skills_leer`, `skill_hash_contenido` | Paquete curado y skill seleccionada. |
| E6 métricas | `src/basecards/herramientas/metricas.py` | `metricas_calcular`, `compilar_metrica`, `compilar_expresion` | Skill validada. |
| E6 gráficas | `src/basecards/herramientas/graficas.py (pendiente / archivo)` | `graficas_generar` | Métricas y `charts.yaml`. |
| E6 narrativa | `src/basecards/presentaciones/nodos/redactar.py`; `src/basecards/presentaciones/marcadores.py` | `redactar_seccion`, `parsear`, `render`, `contiene_cifras_literales` | Objetivo de sección y resumen de métricas. |
| E6 ensamblaje y conversión | `src/basecards/herramientas/pptx_ensamblar.py`; `src/basecards/herramientas/docx_ensamblar.py`; `src/basecards/herramientas/xlsx_ensamblar.py`; `src/basecards/herramientas/conversion.py` | `pptx_ensamblar`, `docx_ensamblar`, `xlsx_ensamblar`, `documento_convertir`, `documento_miniaturas` | Narrativa, métricas y visuales listas; aprobación o miniaturas. |
| E6 verificación | `src/basecards/herramientas/verificacion.py` | `documento_verificar_cifras` | Artefacto ensamblado. |
| E6 grafo | `src/basecards/agentes/presentaciones/grafo.py`; `src/basecards/presentaciones/estado.py` | `construir_grafo`, `validar_skill`, `interrupt_skill`, `calcular_metricas`, `generar_grafica`, `preparar_secciones`, `redactar_seccion`, `ensamblar_pptx`, `verificar_cifras`, `interrupt_publicacion`, `publicar`, `convertir_pdf` | Job de presentación. |
| E7 aprobación | `src/basecards/api/rutas_aprobaciones.py`; `src/basecards/agentes/presentaciones/grafo.py` | `resolver_aprobacion`, `interrupt_skill`, `interrupt_publicacion` | Skill nueva, artefacto verificado o decisión humana. |
| E7 auditoría y observabilidad | `src/basecards/seguridad/auditoria.py (pendiente / archivo)`; `src/basecards/plataforma/policy.py`; `src/basecards/api/rutas_salud.py`; `infra/mlflow/ (pendiente / archivo)` | `registrar_evento`, `verificar_cadena`, `exportar_siem`, `suscribir_bitacora`, `salud`, `registrar_traza` | Aprobación, publicación, evento de política, sonda de salud o ejecución de agente. |

### 4.3 Diagrama Mermaid — Nivel 4: secuencia de ejecución runtime

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuario o evento
    participant K as Keycloak
    participant A as FastAPI
    participant Q as Cola y worker
    participant G as Grafo LangGraph
    participant C as Código determinista
    participant L as LLM local
    participant DB as PostgreSQL y DuckDB
    participant SB as SandboxRunner
    participant H as Aprobador

    U->>K: autenticación OIDC
    K-->>U: JWT
    U->>A: petición, carga de corte o solicitud de archivo
    A->>A: validar JWT y crear RunContext
    A->>Q: encolar job con thread_id
    Q->>G: invoke(entrada, config[configurable])
    G->>C: E1 validar, E3 comparar o E6 validar skill
    C->>DB: leer Parquet, catálogo, predicciones o metadata
    DB-->>C: resultado estructurado
    C->>G: métricas, hallazgos o decisión de ruta
    G->>L: diagnóstico, triage o narrativa con contexto acotado
    L-->>G: JSON o texto validable
    G->>C: validar esquema, evidencia, marcadores y política
    C->>DB: checkpoint, artefactos y auditoría
    alt presentación
        G->>SB: gráficas, conversión o miniaturas
        SB-->>G: rutas y resultados
        G->>H: interrupt de skill o publicación
        H-->>G: Command(resume=decisión)
    else soporte
        G->>DB: ticket local, hallazgo y confianza
    end
    G-->>A: salida estructurada, job o artefacto
    A-->>U: respuesta, reporte, ticket o enlace
```

### 4.4 Referencias normativas

- `docs/PRD_agentes.md`: requisitos, etapas E0–E7, reglas de negocio, modelo MPDC, agentes, seguridad y alcance.
- `docs/Manual_Tecnico_Plataforma_BaseCards.md`: decisiones de arquitectura, contratos técnicos, despliegue, skills, sandbox, LangGraph y formatos.
