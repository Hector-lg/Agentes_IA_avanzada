# Arquitectura del sistema Base Cards

**Versión documental:** 0.4 (01/12/2026), alineada con el PRD v1.3 y el Manual técnico 0.4.

**Estado de lectura.** Este documento separa el diseño objetivo de la implementación local ejecutable. E4 usa SQLite local; E6 conserva su ruta y bitácora propias, con `PostgresSaver` opcional y fallback a memoria; la auditoría común ya existe. PostgreSQL/RLS (control de acceso por fila) para tickets, conectores externos, jobs/SSE (eventos enviados por el servidor), upload multiformato y SIEM siguen siendo capacidades de evolución.

Este documento describe la arquitectura de extremo a extremo de la plataforma de IA (inteligencia artificial) para Data Science (ciencia de datos) sobre el cubo Base Cards. Se organiza en cuatro bloques: visión general y acotamiento; núcleo analítico y modelos de aprendizaje automático (ML, *machine learning*); orquestación multiagente; y mapa de ejecución. Cada bloque abre con una síntesis conceptual y continúa con el detalle de contratos, estado, datos y componentes. Los términos técnicos y las siglas se definen en el glosario final. Las referencias de archivo que completan el contrato arquitectónico se marcan con la etiqueta literal `(pendiente / archivo)`.

## 1. Visión general, stack tecnológico y acotamiento del sistema

### 1.1 Propósito y etapas

Base Cards es una plataforma local para validar cortes agregados de cartera, pronosticar el desempeño esperado por cohorte, detectar desviaciones, diagnosticarlas, convertirlas en tickets y producir archivos ejecutivos verificados. Opera sobre el cubo agregado de tarjetas de crédito, sin datos por cuenta, sin acceso a la base principal del banco y sin APIs externas de LLM (modelo de lenguaje).

El flujo se organiza en ocho etapas de orden fijo:

1. **Plataforma común.** Identidad, contexto de ejecución, orquestación, LLM local, memoria, política de permisos, API y observabilidad.
2. **Ingesta y validación del corte.** Carga del archivo mensual, normalización de catálogos, tipado, aplicación de reglas y dictamen de aptitud.
3. **Pronóstico de desempeño por cohorte.** Entrenamiento, calibración, backtest (prueba retrospectiva), registro y puntuación del modelo que produce las curvas esperadas.
4. **Detección de desviaciones y diagnóstico.** Comparación del valor observado contra la curva esperada, generación de hallazgos y diagnóstico asistido.
5. **Tickets y escalamiento.** Prioridad, confianza, política de acciones, bandeja local de incidentes y dictamen final.
6. **Copiloto de análisis.** Consulta y análisis de solo lectura con salida estructurada y memo (memorándum).
7. **Generación de archivos.** Skills (habilidades empaquetadas), métricas, gráficas, narrativa, ensamblaje, verificación y conversión.
8. **Revisión, publicación y auditoría.** Aprobación humana, versión publicada y registro inmutable.

La arquitectura separa tres responsabilidades. El código determinista valida, calcula, renderiza y aplica permisos; los nodos generativos interpretan evidencia y redactan; la política y la revisión humana controlan las acciones irreversibles. El LLM interviene en la detección de desviaciones, el copiloto y la generación de archivos, y en la clasificación de mensajes de texto libre del supervisor de intención. No calcula cifras, no decide prioridades, no autoriza herramientas y no publica archivos.

### 1.2 Stack tecnológico global

**Ejecución y empaquetado.** Python 3.13 con el paquete `basecards` en la estructura `src/`. `pyproject.toml` concentra las versiones exactas de ejecución y desarrollo. Pydantic 2.14.3 modela contratos y Pydantic Settings 2.16.3 resuelve los perfiles de hardware S, M y L (equipo mínimo de 16 GB de RAM, máquina con GPU de 24 GB y servidor con GPU de 80 GB); structlog 26.1.0 produce registros estructurados.

**Orquestación y modelos.** LangGraph 1.2.21 aporta el grafo explícito, la primitiva `Send` para trabajo en paralelo, la pausa `interrupt()` y la reanudación `Command(resume=...)`; LangChain Core 1.8.0 y LangChain Ollama 1.1.0 conectan el modelo; `langgraph-checkpoint-postgres` 3.2.0 persiste los checkpoints (puntos de control). El producto mínimo viable (MVP) usa `ChatOllama` en los perfiles S y M y el servidor de inferencia vLLM en el perfil L. Los modelos de referencia son `qwen3.5:9b`, `qwen3.8:27b` y `gpt-oss:120b`; los modelos de embeddings son `qwen3-embedding:0.6b` y `qwen3-embedding:8b`. Cada llamada envía de forma explícita la ventana de contexto `num_ctx`, es decir, la cantidad máxima de texto medida en tokens que el modelo recibe, con valores de 16 384, 32 768 o 65 536 tokens, y la fábrica rechaza destinos fuera de la interfaz local o de la red privada.

**API, identidad y persistencia.** FastAPI 0.162.7 y Uvicorn 0.54.0 exponen la API; PyJWT 2.15.1 valida los tokens JWT (JSON Web Token, credencial firmada de identidad) con el algoritmo RS256 (RSA con SHA-256) contra el JWKS (conjunto de claves públicas del emisor); Keycloak 26.8.2 emite la identidad con OpenID Connect; `sse-starlette` 3.7.0 cubre SSE (eventos enviados por el servidor). PostgreSQL 17 con la extensión pgvector 0.8.7 conserva datos, checkpoints, memoria, vectores, tickets y auditoría; Redis 8.10.3 gestiona la cola de trabajos y la caché; psycopg 3.3.9 conecta la base.

**Datos y validación.** pandas 3.1.1 y PyArrow 26.0.1 preparan y serializan el cubo; DuckDB 2.0.0 consulta archivos Parquet en solo lectura; Pandera 0.36.0, JSON Schema 4.26.0 y PyYAML 6.0.3 validan paquetes, predicciones y skills; NumPy 2.5.4 sostiene los cálculos numéricos.

**Núcleo analítico y ML.** scikit-learn 1.7.2 implementa los modelos auxiliares de anomalías, prioridad y baselines (referencias base). El MPDC (Modelo de Pronóstico de Desempeño por Cohorte) se contrata con gradient boosting cuantílico de LightGBM, CQR (calibración conformalizada de regresión cuantílica), atribuciones SHAP y registro en MLflow. El entrenamiento, el backtest, la calibración, la puntuación y el registro viven en `src/basecards/modelo/` (`entrenar.py`, `backtest.py`, `calibracion.py`, `puntuar.py` y `registro.py`); LightGBM 4.7.0 y MLflow 3.18.0 ya están fijados en `pyproject.toml`.

**Documentos y gráficas.** python-pptx 1.0.2, python-docx 1.2.0, openpyxl 3.1.5, xlsxwriter 3.3.1, ReportLab 5.1.0, pypdf 7.1.0, matplotlib 3.11.2, markdown 3.11.3, Jinja2 3.1.6 y lxml 6.1.3 cubren el ensamblaje, la lectura, la conversión y la verificación de archivos.

**Aislamiento, conversión y despliegue.** El `SandboxRunner` (entorno aislado) ejecuta LibreOffice sin interfaz y Poppler dentro de un contenedor sin red, con límites de CPU, memoria y tiempo. Docker Compose declara PostgreSQL, Redis, Ollama, Keycloak y la API; los perfiles S, M y L ajustan modelo, ventana y concurrencia. Kubernetes, Helm, vLLM replicado, almacenamiento S3 interno, Vault y el SIEM (sistema de gestión de eventos e información de seguridad) pertenecen al despliegue de producción y se referencian como `infra/helm/basecards/ (pendiente / archivo)`.

**Calidad.** pytest 9.2.0 y Ruff 0.17.5 sostienen pruebas unitarias, pruebas de integración con PostgreSQL opcional y análisis estático con un ancho máximo de línea de código de 100 caracteres.

### 1.3 Acotamiento y decisiones de diseño

El sistema trabaja con el cubo agregado Base Cards. La unidad analítica es una fila de cohorte × MOB (mes en libro); la cohorte se identifica por `VINTAGE` (cosecha), `STRATEGY` (estrategia), `STRATEGY_SEGMENT` (segmento de estrategia), `PRODUCT` (producto), `CHANNEL` (canal), `AGE_TAG` (etiqueta de antigüedad) y `SCORE_TAG` (etiqueta de puntaje). No recibe datos por cuenta, no modifica el cubo y no expone una terminal de texto libre al LLM.

| Dimensión | Incluido en el MVP | Fuera de alcance |
|---|---|---|
| Datos | Cubo sintético de cerca de 1 millón de filas, 22 variables y siete dimensiones de originación; CSV de entrada y Parquet tipado de trabajo. | Otros cubos y áreas del banco; datos por cuenta; acceso o escritura sobre la base principal; modificación del cubo. |
| Núcleo analítico | MPDC de nueve modelos cuantílicos, modelo auxiliar de Over30 a tres meses, backtest con origen móvil, registro de modelos, tabla de predicciones y API de puntuación. | Modelos para carteras distintas del cubo Base Cards; operación con datos reales dentro del MVP. |
| Agentes | Supervisor de intención, Soporte de Datos, Copiloto, Presentaciones y Documentos, y grafo de tarea genérico. | Terminal libre, instalación de paquetes, acceso a internet, cierre o borrado de tickets, publicación sin aprobación. |
| Archivos | `.pptx`, `.docx`, `.xlsx`, `.pdf`, `.md`, `.html`, `.csv`, `.parquet`, `.json`, `.png` y `.svg`, con verificación de cifras. | Formatos propietarios `.pbix`, `.twbx` y `.vsdx`; salidas sin reporte de verificación. |
| Operación | Docker Compose en una máquina Linux o Windows con Ollama o vLLM local, Keycloak local y PostgreSQL con pgvector. | Kubernetes, Helm, S3 interno, Vault, SIEM y federación con el directorio corporativo dentro del MVP. |

Las decisiones de diseño que sostienen el acotamiento son:

- **Determinismo primero.** Esquema, reglas, ratios, permisos, rutas y formato de salida pertenecen al código.
- **LLM local.** Ollama en el MVP y vLLM en producción; no se envían datos a APIs externas.
- **Orden fijo.** El grafo define la secuencia; el LLM no decide qué etapa saltar.
- **Handoff (traspaso) estructurado.** Entre etapas viajan métricas, hallazgos, evidencia, predicciones o contenido, no conversaciones completas.
- **Marcadores en lugar de cifras.** La narrativa usa expresiones como `{{m.<metrica>.<cohorte>.<MOBn>|<formato>}}`; el código sustituye cada marcador por el valor ya calculado y formateado.
- **Humano en el ciclo.** Toda acción irreversible requiere una pausa `interrupt()` y una decisión autenticada.
- **Aislamiento.** Los agentes leen fuentes autorizadas; el código generado y las conversiones se ejecutan en un sandbox sin red.
- **Estado centralizado.** En la arquitectura objetivo PostgreSQL conserva checkpoints, preferencias, evidencia, tickets y auditoría. En la implementación local E6 usa `PostgresSaver` solo cuando `AGENT_DB_URL` está disponible; si no, usa `InMemorySaver` y conserva metadatos/artefactos en el filesystem.
- **Datos sintéticos.** El MVP demuestra método y flujo; sus métricas no describen el desempeño real de la cartera.

El MVP cubre el cubo Base Cards, las skills de negocio, los formatos estándar, la validación del corte, el MPDC, el diagnóstico, el copiloto, la generación de archivos y la revisión humana. Quedan fuera del acotamiento los cubos de otras áreas, los formatos propietarios de herramientas específicas y el acceso a la base principal del banco. La etiqueta `(pendiente / archivo)` identifica las referencias que completan el contrato arquitectónico.

### 1.4 Diagrama Mermaid — Nivel 1: arquitectura macro

```mermaid
flowchart LR
    U[Analista, dueño de datos o líder de riesgo] --> ID[Keycloak: identidad OIDC y JWT]
    ID --> API[FastAPI]
    API --> Q[Redis: cola de trabajos]
    Q --> W[Workers de LangGraph]

    D[(CSV o Parquet del cubo)] --> ING[Ingesta y validación]
    ING --> PRO[Pronóstico por cohorte]
    PRO --> P[(predicciones_cohorte)]
    P --> DES[Detección de desviaciones]
    DES --> TIC[Tickets y escalamiento]
    P --> COP[Copiloto de análisis]
    P --> GEN[Generación de archivos]
    COP --> GEN

    W --> ING
    W --> DES
    W --> COP
    W --> GEN
    W --> LLM[Ollama o vLLM local]
    W --> DB[(PostgreSQL con pgvector)]
    W --> FS[(Espacios de trabajo, archivos y skills)]
    W --> SB[SandboxRunner sin red]
    GEN --> VER[Verificación de cifras]
    VER --> REV[Revisión humana]
    REV --> OUT[Salidas verificadas]
    W --> AUD[(Auditoría y observabilidad)]
    TIC --> AUD
    REV --> AUD
```

### 1.5 Flujos de datos y contratos

Esta sección describe, a grandes rasgos y luego en detalle, qué datos viajan entre los componentes, cómo se reciben, con qué tecnología y bajo qué contrato. La propuesta de despliegue en AWS que conserva estos mismos contratos está en `docs/ARQUITECTURA_AWS.md`.

#### Diagrama Mermaid — Nivel 1B: flujos de datos y contratos

Es el mismo sistema del nivel 1, completo, con lo que viaja en cada flecha y en qué formato. El nivel 1 se conserva sin cambios porque refleja lo implementado; este diagrama solo agrega el detalle de datos.

```mermaid
flowchart LR
    U[Analista, dueño de datos o líder de riesgo] -->|login OIDC por HTTPS| ID[Keycloak: identidad OIDC y JWT]
    ID -->|JWT RS256| U
    U -->|HTTPS JSON + Bearer JWT, vía portal Streamlit| API[FastAPI]
    API -->|trabajo con thread_id| Q[Redis: cola, semáforo y stream de eventos]
    Q -->|trabajo + turno de LLM| W[Workers de LangGraph]

    D[(CSV del cubo, ~1M filas, 22 columnas)] -->|CSV con encabezados de negocio o dummiN| ING[Ingesta y validación]
    ING -->|base_cards.parquet + manifest.json| PRO[Pronóstico por cohorte]
    PRO -->|predicciones.parquet y tabla Postgres| P[(predicciones_cohorte)]
    PRO -->|evento predicciones_listas| Q
    P -->|filas con q05, q50, q95 y observado| DES[Detección de desviaciones]
    DES -->|hallazgos K-01 con evidencia| TIC[Tickets y escalamiento]
    P -->|consulta DuckDB de solo lectura| COP[Copiloto de análisis]
    P -->|diccionario de marcadores| GEN[Generación de archivos]
    COP -->|JSON del memo con evidencia| GEN

    W --> ING
    W --> DES
    W --> COP
    W --> GEN
    W -->|prompt acotado y num_ctx / respuesta JSON o texto| LLM[Ollama o vLLM local]
    W -->|checkpoints, aprobaciones, vectores| DB[(PostgreSQL con pgvector)]
    W -->|borradores, trabajo.json, skills| FS[(Espacios de trabajo, archivos y skills)]
    W -->|PPTX o DOCX / PDF y miniaturas PNG| SB[SandboxRunner sin red]
    GEN -->|archivo ensamblado| VER[Verificación de cifras]
    VER -->|reporte con cero discrepancias| REV[Revisión humana]
    REV -->|Command resume con decisión| OUT[Salidas verificadas]
    W -->|eventos con hash encadenado| AUD[(Auditoría y observabilidad)]
    TIC --> AUD
    REV --> AUD
```

**A grandes rasgos.** Hay cuatro tipos de flujo:

1. **Peticiones de usuario:** navegador → Keycloak (login) → portal Streamlit → API FastAPI. Viajan JSON sobre HTTPS con un JWT; la API convierte los claims en `RunContext` y nunca deja que el LLM edite la identidad.
2. **Datos del cubo:** CSV → Parquet tipado → predicciones. Viajan archivos en disco con manifiesto y hash; DuckDB los lee en solo lectura. El LLM nunca recibe el cubo completo.
3. **Estado de los agentes:** workers ↔ PostgreSQL y Redis. Viajan checkpoints de LangGraph, aprobaciones, auditoría, vectores, trabajos y eventos.
4. **Inferencia:** workers → LLM. Viajan prompts acotados por `ensamblar_contexto` (métricas, hallazgos, marcadores, objetivos de sección) y vuelven JSON validable o texto con marcadores.

**En detalle.**

| Flujo | Origen → destino | Datos | Cómo se recibe | Tecnología | Contrato o archivo |
|---|---|---|---|---|---|
| Login | navegador → Keycloak → navegador | credenciales; JWT firmado | redirección OIDC al realm `basecards`; el portal obtiene el token con `st.login` | Keycloak 26.8.2, OIDC | `infra/keycloak/realm-basecards.json`; roles `analista`, `dueno_datos`, `lider_riesgo`, `admin`, `auditor` |
| Validación de identidad | API → Keycloak | claves públicas | `GET` al JWKS (`OIDC_JWKS_URL`); `decodificar_jwt` verifica RS256, emisor y vigencia | PyJWT 2.15.1 | `src/basecards/api/auth.py`; `RunContext` en `src/basecards/plataforma/contexto.py` |
| Pregunta al copiloto | portal → API | `pregunta` (1 a 2,000 caracteres), `session_id`, `thread_id` | `POST /copiloto/preguntar` responde 202 y el portal consulta la sesión | FastAPI, Pydantic | `Pregunta` en `src/basecards/api/rutas_copiloto.py`; salida con nivel de riesgo, evidencia que cita `llamada_id`, memo y `requiere_revision_humana` |
| Solicitud de archivo | portal → API | `skill`, `cohorte` (`AAAAMM` o `todas`), `corte`, `mob_min`, `mob_max`, `redaccion` (`llm` o `plantilla`) | `POST /presentaciones` responde 202 con `trabajo_id`; el estado se lee en `GET /presentaciones/{id}` | FastAPI, LangGraph | `SolicitudPresentacion` en `src/basecards/api/rutas_presentaciones.py`; `trabajo.json` en `artefactos/presentaciones/{user_id}/{trabajo_id}/` |
| Puntuación puntual | portal o cliente → API | cohorte, lista de MOB, valor observado opcional, originación | `POST /score-cohorte` | FastAPI, LightGBM | `SolicitudScore` → `RespuestaScore` (`src/basecards/api/esquemas.py`): modelo y versión, curva `q05/q50/q95` por MOB, desviación, drivers, pronóstico M4 |
| Decisión humana | portal → API → grafo | `aprobar`, `rechazar` o `solicitar_cambios`, comentario | `POST /presentaciones/{id}/decision` o `POST /aprobaciones/{id}`; el grafo se reanuda con `Command(resume=...)` y el mismo `thread_id` | LangGraph `interrupt()` | tabla `aprobaciones_pendientes` (`infra/postgres/init.sql`); bitácora E6 en JSONL replicada a `auditoria` |
| Carga del corte | archivo → ingesta | CSV de ~1 M filas y 22 variables | `python -m basecards.ingesta` lee con `cargar_csv` (separador y codificación de `.env`) | pandas, PyArrow | `config/mapeo_columnas.yaml`, `config/reglas/base_cards.yaml` |
| Parquet tipado | ingesta → disco | Parquet zstd y manifiesto | se escribe una vez por corte; los consumidores verifican el SHA-256 del manifiesto | PyArrow, DuckDB | `data/cortes/{corte}/base_cards.parquet`, `manifest.json` (`corte`, `parquet.sha256`, `filas`, `columnas`, `tipos`, `cohortes`, `vintage`, `mob`, `validacion`), `hallazgos_e1.json` |
| Predicciones | MPDC → disco, Postgres y Redis | una fila por cohorte × MOB × indicador | Parquet en disco; copia a la tabla `predicciones_cohorte`; evento `predicciones_listas` en el stream `basecards:eventos` | LightGBM, MLflow, psycopg, Redis `XADD` | `config/predicciones.yaml` (`columnas_requeridas`, `enraccts_min: 200`), `data/predicciones/{corte}/predicciones.parquet`, `ranking_estrategias.parquet`, `evento_predicciones_listas.json` |
| Bundle del modelo | entrenamiento → disco y MLflow | nueve modelos cuantílicos, M4, ficha y alias `champion` | `puntuar` verifica el SHA-256 de cada archivo antes de usarlo | MLflow 3.18.0 | `artefactos/modelos/mpdc/v{N}/`, `MLFLOW_TRACKING_URI` |
| Métricas de una skill | workers → DuckDB | consulta cerrada | `metricas_calcular` traduce `metrics.yaml` a SQL de DuckDB sin `eval()` y devuelve un diccionario de marcadores | DuckDB 2.0.0 | `skills/aprobadas/<skill>/metrics.yaml`, `schema.json` |
| Checkpoints | grafo ↔ PostgreSQL | estado del grafo después de cada nodo | `PostgresSaver` con `AGENT_DB_URL`; si no hay base, `InMemorySaver` | `langgraph-checkpoint-postgres` 3.2.0 | esquema `agente` (usuario `bc_agente`); retención de 30 días con `archivar_checkpoints` |
| Memoria documental | workers ↔ PostgreSQL | fragmentos de texto y embeddings de 1,024 dimensiones | búsqueda híbrida: HNSW coseno + BM25 + RRF (`k=60`) | pgvector 0.8.7 | tabla `documentos_chunks` (`vector(1024)` = `EMBED_DIM`) |
| Inferencia | workers → LLM | prompt acotado; respuesta | `crear_chat_model` envía modelo, temperatura, semilla, `num_ctx` y, si aplica, el JSON Schema en `format`; la salida se valida en código | LangChain Ollama 1.1.0 (MVP); vLLM con API de OpenAI en producción | `src/basecards/plataforma/llm.py`; el destino debe ser loopback o red privada (RNF-03) |
| Conversión | workers → SandboxRunner | PPTX o DOCX; PDF y PNG de miniaturas | contenedor efímero `--network none` con el workspace montado | LibreOffice, Poppler | `src/basecards/herramientas/conversion.py`, `infra/sandbox/Dockerfile` |
| Auditoría | todos → PostgreSQL | evento con actor, herramienta, resúmenes y hashes de entrada y salida | `registrar` encadena el hash del evento anterior; un trigger impide `UPDATE` y `DELETE` | PostgreSQL | tabla `auditoria` (`infra/postgres/init.sql`), `GET /auditoria/verificar`, `GET /auditoria/exportar` (JSONL) |
| Tickets | soporte → bandeja | ticket por regla y corte con muestra de 20 filas | `BandejaTickets` sobre SQLite local | sqlite3 | `data/tickets/bandeja.sqlite3`, contrato `TicketBackend` (`crear`, `comentar`, `actualizar_campos`, `consultar`, `buscar`) |

## 2. Arquitectura de modelos de ML y núcleo analítico

### 2.1 Síntesis

El núcleo analítico transforma un corte validado en indicadores observados, curvas esperadas y evidencia de desviación. La unidad de trabajo es la cohorte × MOB. El diseño evita la fuga temporal y separa el entrenamiento del consumo: el pronóstico produce un contrato de predicciones que la detección de desviaciones, el copiloto, la generación de archivos y los tableros consumen sin acceder al modelo interno.

### 2.2 Contrato de datos y preparación

La entrada primaria es un CSV de cerca de 1 millón de filas con las 22 variables del diccionario. Los datos son sintéticos y conservan la estructura del cubo real. La llave de cohorte combina `VINTAGE` (cosecha), `STRATEGY` (estrategia), `STRATEGY_SEGMENT` (segmento de estrategia), `PRODUCT` (producto), `CHANNEL` (canal), `AGE_TAG` (etiqueta de antigüedad) y `SCORE_TAG` (etiqueta de puntaje); la llave de fila agrega `MOB` (mes en libro). El mes de desempeño se deriva como `PERF_MONTH = VINTAGE + MOB`.

Las variables que intervienen en las fórmulas son: `ACCOUNTS` (número de cuentas), `ENRACCTS` (cuentas expuestas), `ENRAMTS` (saldo dispuesto expuesto), `CREDITLINESAMTS` (línea de crédito), `NCLAMTS` (monto de pérdida por incumplimiento), `OVER30ACCTS` (cuentas con atraso mayor a 30 días), `REVENUE` (ingresos) y `EXPENSES_TOTAL` (gastos totales).

La preparación ejecuta cuatro pasos deterministas:

1. **Carga y normalización.** `cargar_csv` acepta encabezados de negocio o los códigos heredados `dummiN` del archivo fuente; `normalizar_catalogos` aplica la regla N-01 (normalización de catálogos) y recorta espacios finales; `castear_tipos` fija enteros, reales y textos.
2. **Tipado y serialización.** `ingerir_csv` (`src/basecards/ingesta/corte.py`, CLI `python -m basecards.ingesta`) convierte el DataFrame una vez a `data/cortes/{corte}/base_cards.parquet` con tipos explícitos y deja un manifiesto con hashes y dictamen; DuckDB lo consulta en solo lectura.
3. **Validación por familias.** El catálogo se agrupa en cuatro familias: reglas de esquema y tipos (R), reglas de plausibilidad (P), reglas de continuidad entre cortes (C) y reglas de normalización de catálogos (N). Cada regla tiene un identificador estable que aparece en los hallazgos y en los tickets. Las funciones `evaluar_esquema`, `evaluar_r`, `evaluar_p` y `evaluar_c` cubren esas familias.
4. **Dictamen.** `validar_corte` devuelve un resultado con fecha de corte, dictamen `apto` o `no apto`, filas, filas normalizadas, hallazgos y detalle. Las filas con fallas críticas no alimentan el entrenamiento, y un corte `no apto` no se entrena ni se puntúa.

Las reglas operativas viven en `config/reglas/base_cards.yaml`. `config/indicadores.yaml` fija los denominadores: `ENRAMTS` para la tasa de pérdida sobre saldo, `ENRACCTS` para la tasa Over30 y `ACCOUNTS` para el margen por cuenta. `config/predicciones.yaml` fija el contrato de la tabla de predicciones, la exposición mínima de 200 cuentas y el umbral de monto crítico. La línea base de calidad se mide antes de cualquier prueba: los errores sembrados se aplican sobre una copia y se comparan contra las reglas que ya fallan en el CSV original.

### 2.3 Features, indicadores y prevención de fuga

El MPDC predice tres indicadores por cohorte y MOB:

- tasa de pérdida = `NCLAMTS / ENRAMTS`;
- tasa Over30 = `OVER30ACCTS / ENRACCTS`;
- margen por cuenta = `MARGEN / ACCOUNTS`, con `MARGEN = REVENUE - NCLAMTS - Σ EXPENSES_TOTAL(m ≤ MOB)`.

El cubo trae `NCLAMTS` y `REVENUE` acumulados al MOB y los gastos del mes (`acumulado: true` en `config/indicadores.yaml`): por eso el margen resta los gastos acumulados y la tasa de pérdida puede pasar de 1. `src/basecards/modelo/indicadores.py` arma los tres indicadores.

Las features (variables de entrada) son `MOB`; `STRATEGY`, `STRATEGY_SEGMENT`, `PRODUCT`, `CHANNEL` y `AGE_TAG` como categorías; `FAMILIA` (familia de estrategia, Recalibration o DARIA); `SCORE_ORD` (posición del rango de puntaje dentro de su familia, en lugar de `SCORE_TAG`); el mes del año de `VINTAGE`, que no entra como categoría para poder pronosticar cosechas que el modelo no vio; y tres variables de originación tomadas del MOB 0 de la misma cohorte: el logaritmo de `ACCOUNTS`, la línea promedio por cuenta (`CREDITLINESAMTS / ACCOUNTS`) y la utilización inicial (`ENRAMTS / CREDITLINESAMTS`). `construir_tabla` (`src/basecards/modelo/features.py`) arma la tabla de una fila por cohorte × MOB.

La prevención de fuga es estructural: ninguna feature usa métricas del mismo MOB que se predice ni de MOB posteriores. Se excluyen las filas del mes del corte, las que fallan reglas críticas, las que tienen nulos y las que no tienen exposición (`ENRACCTS < 1`, `modelo.exposicion_minima` en `config/modelo.yaml`; con 200, como propone el PRD, en el cubo sintético quedarían 740 filas). La exposición mínima de 200 cuentas aplica a K-01. El reporte de entrenamiento indica cuántas filas se excluyen por cada motivo. Los pesos de entrenamiento son `ENRAMTS` para la tasa de pérdida, `ENRACCTS` para Over30 y `ACCOUNTS` para el margen.

### 2.4 Modelo MPDC, calibración y validación

El MPDC usa regresión cuantílica con gradient boosting de LightGBM, cuantiles 5 %, 50 % y 95 % (columnas `q05`, `q50` y `q95`) y pérdida pinball, que penaliza de forma asimétrica los errores por encima y por debajo del cuantil. Se entrena un modelo por indicador y por cuantil: nueve modelos. Los hiperparámetros iniciales son `n_estimators=600`, `learning_rate=0.03`, `num_leaves=31`, `min_child_samples=50`, `subsample=0.8`, `colsample_bytree=0.8` y `random_state=42`, en `config/modelo.yaml`.

La calibración CQR usa los residuos fuera de tiempo del backtest: calcula un desplazamiento `Q` por tramo de MOB (0–3, 4–12 y 13+) y, cuando hay al menos 500 residuos, por familia × tramo; la banda calibrada es `[q05 − Q, q95 + Q]`. Así se amplía la banda de las cohortes jóvenes y de DARIA, que tiene menos historia, sin un factor aparte. Si `q05 > q50` o `q50 > q95` en alguna fila, los tres valores se ordenan.

El modelo auxiliar M4 pronostica la tasa Over30 a tres MOB con `LGBMRegressor(objective="regression_l1")`, rezagos de la tasa observada en t, t−1 y t−2, y su pendiente. Los baselines interpretables son la curva promedio por MOB y familia de estrategia y un `DecisionTreeRegressor(max_depth=6)`.

El backtest es fuera de tiempo con origen móvil: se entrena con los datos disponibles hasta seis meses antes de una fecha de corte, se evalúa en los seis meses posteriores y el ejercicio se repite en cuatro fechas de corte sucesivas. Se registran la pérdida pinball por cuantil, MAE y RMSE ponderados (error absoluto medio y error cuadrático medio), la cobertura del intervalo 5–95, MAPE de Over30 a tres MOB (error porcentual absoluto medio) y la correlación de Spearman del ranking de estrategias. La cobertura objetivo es 90 % ± 5 puntos porcentuales y el MAPE de Over30 a tres MOB tiene una meta de 15 % o menos.

Un modelo nuevo recibe el alias `champion` (modelo vigente) en MLflow solo si mejora la pérdida pinball del cuantil 50 % en el backtest y su cobertura queda entre 85 % y 95 %. El champion se entrena con el corte anterior derivado, que excluye el último mes de desempeño, y puntúa el corte completo; así la detección de desviaciones es una prueba fuera de tiempo real. La ficha del modelo (model card) sigue la estructura de la guía SR 11-7 de la Reserva Federal y la Oficina del Contralor de la Moneda (OCC) sobre gestión de riesgo de modelos (2011): propósito, datos, metodología, desempeño, limitaciones y monitoreo. TreeSHAP sobre el modelo del cuantil 50 % entrega los drivers (factores que explican) de cada predicción.

### 2.5 Salidas, gobierno y modelos auxiliares

El bundle versionado (`artefactos/modelos/mpdc/v{N}/`, con el SHA-256 de cada archivo) y el registro de MLflow conservan los nueve modelos MPDC, el modelo M4, la ficha del modelo y el alias `champion`. `puntuar` (`src/basecards/modelo/puntuar.py`) escribe `data/predicciones/{corte}/predicciones.parquet` con el contrato `predicciones_cohorte` de `config/predicciones.yaml`: una fila por cohorte × `MOB` × indicador (`tasa_ncl` y `tasa_over30`, los que revisa K-01) con los cuantiles 5 %, 50 % y 95 % (`q05`, `q50` y `q95`), el valor observado, la desviación normalizada, la bandera `fuera_de_intervalo`, la exposición, los tres drivers principales y la versión del modelo. Los drivers se calculan en las filas nuevas del corte y en las candidatas a K-01. La misma tabla en PostgreSQL se referencia en `src/basecards/modelo/persistencia.py (pendiente / archivo)`.

La ruta `POST /score-cohorte` recibe una cohorte, una lista de MOB y, opcionalmente, un valor observado; devuelve el modelo y su versión, la curva esperada, el margen esperado, el nivel de riesgo, la desviación y los drivers, además de la desviación de cada indicador y el pronóstico M4. Junto a ella, `GET /salud`, `GET /modelo`, `GET /ranking-estrategias` y `GET /cohortes` exponen el estado del champion, sus métricas, el ranking y las llaves del corte. `ranking_estrategias.parquet` ordena estrategia y segmento por margen esperado al MOB 12, que ya descuenta la pérdida; la vista `ranking_estrategias` en PostgreSQL llega con la persistencia. Al terminar la puntuación, el MPDC escribe el evento `predicciones_listas` con el corte y la versión del modelo en `evento_predicciones_listas.json`; su publicación en Redis también llega con la persistencia.

Los modelos auxiliares completan la evidencia:

- **Anomalías de carga.** La regla C-02 (continuidad de totales) usa la mediana y la MAD (desviación absoluta mediana) sobre la variación de totales por cosecha y alerta cuando el puntaje z robusto supera 3.5; la regla C-03 (continuidad por celda) usa `IsolationForest(n_estimators=200, contamination=0.01, random_state=42)` sobre las variaciones relativas por celda y entrega las 50 celdas de mayor puntaje como evidencia.
- **Prioridad.** La primera fase combina severidad, filas afectadas, monto y antigüedad de la cosecha; la segunda reemplaza el puntaje por una `LogisticRegression(class_weight="balanced")` multiclase cuando existen al menos 200 tickets con retroalimentación.
- **Similitud de incidentes.** Los embeddings se guardan en pgvector con un índice HNSW; la búsqueda combina similitud vectorial, ranking léxico BM25 sobre el mismo texto y RRF (fusión recíproca de rangos) con `k=60`, y devuelve los cinco incidentes más parecidos.
- **Confianza.** `confianza = 0.4 × evidencia_cuantitativa + 0.3 × similitud_max_incidente + 0.3 × consistencia`, con umbral de revisión manual de 0.6.
- **Revisión humana.** La bandera `requiere_revision_humana` es verdadera si el LLM lo pide, si la confianza es menor que el umbral, si se agotaron los pasos, si la salida no pasó el esquema tras los reintentos o si una referencia de evidencia no corresponde a una llamada real.

### 2.6 Interacción del stack en esta capa

1. La ingesta entrega un Parquet tipado y un dictamen; las filas con fallas críticas quedan fuera del entrenamiento.
2. El entrenamiento produce el bundle versionado y la model card; la puntuación produce las predicciones. MLflow conserva parámetros, métricas, hash del corte y alias.
3. La validación de predicciones comprueba llave de cohorte, `MOB`, cuantiles, valor observado, desviación, exposición, drivers y versión del modelo.
4. La detección de desviaciones consume la tabla de predicciones y crea sus hallazgos con `evaluar_k01`; no accede al objeto del modelo.
5. El copiloto y la generación de archivos consumen el contrato de predicciones, no el modelo interno.
6. Las métricas de las skills siguen otro camino determinista: `metrics.yaml` y `schema.json` se validan, se traducen a una consulta cerrada de DuckDB y devuelven un diccionario de marcadores.
7. scikit-learn cubre los modelos auxiliares; pandas, PyArrow, Pandera y DuckDB cubren preparación, validación y consulta.

### 2.7 Diagrama Mermaid — Nivel 2: flujo de datos e inferencia

```mermaid
flowchart TD
    CSV[CSV del corte] --> CARGA[cargar_csv]
    CARGA --> NORM[normalizar catálogos]
    NORM --> TIPOS[castear tipos y esquema]
    TIPOS --> REGLAS[Reglas R, P, C y N]
    REGLAS -->|dictamen apto| PARQ[(Parquet tipado)]
    REGLAS -->|fallas críticas| RECHAZO[Dictamen no apto]

    PARQ --> VAR[Features por cohorte y MOB]
    VAR --> ORIGEN[Backtest de origen móvil]
    ORIGEN --> MPDC[Nueve modelos cuantílicos]
    MPDC --> CAL[Calibración CQR y cobertura]
    CAL --> REG[MLflow: champion y model card]
    REG --> SCORE[Puntuación del corte]
    SCORE --> PRED[(predicciones_cohorte)]

    PRED --> DESV[Regla de desviación]
    PRED --> COP[Copiloto de análisis]
    PRED --> DOC[Generación de archivos]
    PRED --> TAB[Tableros]

    SKILL[metrics.yaml y schema.json] --> DSL[Intérprete del DSL]
    PARQ --> DSL
    DSL --> SQL[Consulta DuckDB de solo lectura]
    SQL --> MARCADORES[Diccionario de marcadores]
    MARCADORES --> DOC
```

## 3. Arquitectura multiagente y orquestación no lineal

### 3.1 Síntesis

El sistema no es un agente lineal porque cada etapa tiene una autoridad y una salida distinta. Los nodos deterministas validan y calculan; los subagentes LLM interpretan o redactan; la política limita herramientas; el estado permite reanudar y auditar; la primitiva `Send` expresa trabajo independiente; la pausa `interrupt()` separa la propuesta de la acción irreversible. El orden de negocio se conoce de antemano y lo fija el grafo, no un LLM que decida a quién llamar.

El único enrutamiento con LLM es la clasificación de un mensaje de texto libre en el supervisor de intención. Los eventos del sistema, como la carga de un corte o la revalidación, se enrutan por tipo en código. Un mensaje fuera de alcance recibe una respuesta fija y no ejecuta herramientas.

### 3.2 Plataforma común

La API valida el token JWT y crea un `RunContext` (contexto de ejecución) con `run_id`, `user_id`, `roles`, `area`, `session_id`, `agente` y `actuando_por`. El `thread_id` (identificador de hilo) adopta el formato `{user_id}:{session_id}:{agente}`. La identidad viaja en `config["configurable"]`; las herramientas la leen con `contexto_desde_config` y nunca forma parte de los argumentos que genera el LLM. Los roles humanos son `analista`, `dueno_datos`, `lider_riesgo`, `admin` y `auditor`; cada agente usa una cuenta de servicio con permisos mínimos.

`crear_chat_model` construye `ChatOllama` (cliente de Ollama) con modelo, temperatura, semilla y `num_ctx` (ventana de contexto). `verificar_contexto` carga el modelo, consulta la ventana asignada y bloquea las rutas de agentes si es menor que `LLM_NUM_CTX`; `leer_tokens` registra los tokens leídos en cada respuesta. El loop ReAct (ciclo de razonamiento y acción) compartido usa `EstadoReAct` (estado tipado) con mensajes, llamadas, contexto precargado, pasos, tokens, salida, bandera de revisión y contadores de cierre sin evidencia, reintentos, resumen y motivo de cierre.

`policy.check` (verificación de permisos) comprueba catálogo de herramientas, rol, efecto, límites, consultas de solo lectura, confianza y prioridad. `herramienta_segura` (envoltorio de cada herramienta) registra el resultado y acota la salida; `herramientas_de` entrega a cada agente solo su lista permitida; `registrar_regla` y `suscribir_bitacora` son los puntos de extensión para la política de tickets y la auditoría. `PostgresSaver` conserva checkpoints cuando `AGENT_DB_URL` está configurado y accesible; el servicio E6 usa `InMemorySaver` como fallback local. `PostgresStore` (almacén de preferencias) guarda las elecciones del usuario; `archivar_checkpoints` aplica la retención de 30 días; `ensamblar_contexto` ordena y acota el texto que recibe el LLM.

La API expone `GET /health`, `POST /copiloto/preguntar`, rutas MPDC sin prefijo (`/score-cohorte`, `/salud`, `/modelo`, `/ranking-estrategias`, `/cohortes`), rutas E6 bajo `/presentaciones` y la aprobación genérica bajo `/aprobaciones/{id}`. Todas las rutas protegidas exigen JWT. E6 usa su propia ruta de decisión y no consume la cola genérica. El supervisor de intención se referencia en `src/basecards/agentes/supervisor.py (pendiente / archivo)` y clasifica mensajes de texto libre con salida estructurada; los eventos se enrutan por código.

### 3.3 Soporte de datos: ingesta, desviaciones y tickets

La ingesta encadena carga, normalización, esquema, reglas y anomalías mediante `validar_corte` y `validar_dataframe`. El resultado incluye dictamen, hallazgos y detalle. La detección de desviaciones lee las predicciones con `cargar_predicciones`, aplica la regla de desviación (K-01) con `evaluar_k01` y crea hallazgos mediante `comparar_curva_esperada`; `validar_corte_e1_e3` consolida y enriquece los hallazgos de la ingesta y de la comparación.

La consolidación agrupa un ticket por regla y corte, con conteo, porcentaje de filas afectadas, monto y una muestra de 20 filas; para K-01 agrupa por cohorte. El enriquecimiento calcula prioridad, confianza y el diagnóstico determinista de respaldo. Cada hallazgo recibe contexto precargado de regla, incidentes similares y documentación; el subagente `diagnosticar` ejecuta un loop ReAct con máximo de ocho pasos y devuelve un JSON que cita `llamada_id`. El cierre recalcula confianza y `requiere_revision_humana` en código. Si el LLM no está disponible, el corte se dictamina igual y cada ticket sale con la plantilla determinista de su regla.

La política de acciones aplica la tabla de decisión de `config/politica.yaml`: severidad, prioridad y confianza se convierten en acciones reversibles, notificación o dictamen. La bandeja local de tickets y su conector mediante MCP o mediante una interfaz REST comparten el contrato `TicketBackend` con las operaciones `crear`, `comentar`, `actualizar_campos`, `consultar` y `buscar`; el conector replica los tickets de forma idempotente y nunca mapea cierre o borrado.

### 3.4 Copiloto de análisis

El copiloto es un grafo de orden fijo: Triage → Análisis → Reporte → Cierre. El triage clasifica la pregunta en riesgo, rentabilidad, comparación de estrategias o fuera de alcance y extrae cohortes y filtros a un JSON. El análisis ejecuta un loop ReAct con herramientas de solo lectura y máximo de ocho iteraciones. El reporte redacta el JSON final y el borrador de memo con marcadores. El cierre valida el esquema, comprueba que la evidencia cite `llamada_id` reales, calcula confianza y decide `requiere_revision_humana`.

Las herramientas del copiloto son las de lectura del soporte más `modelo_comparar_estrategias`; `draft_risk_memo` y `recommend_action` solo producen texto y JSON; `datos_exportar` y `docx_ensamblar` permiten exportar el memo. El copiloto no tiene herramientas de escritura. La salida contiene nivel de riesgo, rentabilidad esperada, evidencia, drivers, acción sugerida, memo y bandera de revisión. Si el analista pide el memo como archivo, la generación de archivos recibe el JSON completo con su evidencia y las métricas usadas, no la conversación.

La ruta `POST /copiloto/preguntar` arma el `RunContext`, el `thread_id` y la configuración de ejecución. El grafo implementado se encuentra en `src/basecards/copiloto/grafo.py`, con los nodos `triage`, `analisis`, `reporte` y `cierre`.

### 3.5 Generación de presentaciones y documentos

El grafo implementado en `src/basecards/agentes/presentaciones/grafo.py` usa `GraphState` (estado tipado), dependencias inyectables y reducers (funciones de combinación) serializables. `GraphState` conserva skill, cohorte, rango de MOB, fuente de datos, rutas de borrador y salida, métricas, gráficas, tablas, secciones, secciones de reintento, secciones redactadas, verificación, aprobaciones, auditoría, miniaturas, intentos de redacción, `llm_num_ctx` y error. `PresentacionesDependencies` (contenedor de dependencias) inyecta `skill_validar`, `metricas_calcular`, `graficas_generar`, `pptx_ensamblar`, `documento_verificar_cifras`, `documento_convertir`, `documento_miniaturas`, `publicar`, el LLM y el `SandboxRunner`.

El flujo se compone de diez pasos:

1. `validar_skill` llama `skill_validar` y detecta borradores o diferencias contra la línea base. `validar_paquete` compara el paquete con el `schema.json` (DuckDB); si trae campos o categorías nuevas, `proponer_skill` escribe un borrador en `skills/borradores/{user_id}/<nombre>-<versión>/` (RB-07).
2. `probar_skill` corre `skill_validar` y `skillctl test` (si fallan, no hay pausa); `preparar_aprobacion_skill` arma el diff, el deck de ejemplo verificado, las cifras clave y el vencimiento; `interrupt_skill` solicita al rol `lider_riesgo` la aprobación, sin mover archivos ni escribir en la base, y revisa al reanudar que decida alguien distinto de quien propuso (S-09). La decisión (aprobar, solicitar cambios, rechazar o vencida) queda en la bitácora; al aprobar, `promover_skill` mueve la skill a `aprobadas/`, sube SemVer, recalcula el hash y hace commit y etiqueta `skill/<nombre>@<versión>` (RB-08).
3. `calcular_metricas` llama `metricas_calcular` con cohorte, MOB y fuente.
4. `planificar_graficas` distribuye con `Send` las gráficas `volumen_cosecha`, `curvas_over30`, `curvas_ncl` y `fuera_intervalo`; cada worker invoca `graficas_generar`.
5. `preparar_secciones` lee el apartado de secciones de `SKILL.md` y produce un objetivo por diapositiva.
6. `planificar_redaccion` lanza un `Send` por sección; `redactar_seccion` usa el LLM local con `options={"num_ctx": ...}` y reintenta una vez si detecta cifras literales.
7. `ensamblar_pptx` llama al ensamblador determinista con métricas, contenido, gráficas y tablas.
8. `verificar_cifras` llama `documento_verificar_cifras`; una discrepancia de texto vuelve a las secciones afectadas hasta dos intentos, y una discrepancia de tabla, celda o gráfica termina en error.
9. `preparar_revision` genera miniaturas mediante el `SandboxRunner` e `interrupt_publicacion` solicita la aprobación autenticada del rol `analista`.
10. `publicar` mueve el borrador solo después de cero discrepancias y aprobación; `convertir_pdf` delega en `documento_convertir` y el sandbox.

Las skills son carpetas con `SKILL.md`, `schema.json`, `metrics.yaml`, `charts.yaml` y `metadata.json`, con plantilla opcional. La skill aprobada `seguimiento-cosechas` declara siete secciones y las gráficas de volumen, Over30, NCL y cohortes fuera de intervalo. `metrics.yaml` usa un DSL (lenguaje de dominio cerrado) con `sum`, `count`, `+ - * /`, constantes y filtros; `metricas_calcular` lo traduce a una consulta de DuckDB y nunca usa `eval()`. `charts.yaml` declara tipo, título, ejes, series, bandas y topes de filas. El branding (identidad visual) vive en `config/branding/banamex.yaml` y en las plantillas `template_banamex.pptx` y `template_banamex.docx`; el código aplica paleta, tipografía, márgenes y layouts (disposiciones) sin consumir contexto del LLM.

**Estado E6 de la implementación local.** `ServicioPresentaciones` crea trabajos con una skill aprobada y parámetros de corte/cohorte/MOB, guarda `trabajo.json` y ejecuta los grafos `llm` o `plantilla`. La API expone `/presentaciones/skills`, `/presentaciones`, consulta, archivo, miniaturas y decisión. `interrupt_skill` y `interrupt_publicacion` son pausas propias; la primera exige `lider_riesgo` distinto del autor y la segunda exige al analista propietario. El checkpointer Postgres es opcional; en local o ante un error se usa memoria. La carga de paquetes y la generación DOCX/XLSX/ODT/ODS no tienen todavía una ruta HTTP en esta implementación.

### 3.6 Revisión, publicación y auditoría

La revisión recibe borradores y decisiones de los agentes. El analista aprueba o rechaza el archivo; el líder de riesgo aprueba skills nuevas o modificadas. La respuesta humana se conserva con actor, comentarios, timestamp y decisión. La auditoría común vive en `src/basecards/plataforma/auditoria.py`: usa una cadena SHA-256 en memoria o Postgres según la disponibilidad de `APP_DB_URL`, y puede exportar JSONL. E6 conserva `BitacoraJSONL` para el comentario completo y la idempotencia por `id`, y `RegistroDecisionCompuesto` replica cada decisión nueva a la cadena común. El envío efectivo al SIEM todavía no está implementado. La observabilidad registra trazas de agente en MLflow, métricas con OpenTelemetry y logs JSON.

Hay dos mecanismos de aprobación separados. `POST /aprobaciones/{id}` resuelve filas de la cola común para grafos que usan `esperar_aprobacion` y solo acepta `aprobar`/`rechazar`. E6 usa `POST /presentaciones/{id}/decision`, que además admite `solicitar_cambios` y vencimiento de la aprobación de skill. El `thread_id` de E6 tiene el formato `{user_id}:{trabajo_id}:presentaciones`.

### 3.7 Grafo de tarea genérico

Una tarea nueva se define como skill + `allowed-tools` (herramientas permitidas) + entradas + salida + nivel de aprobación. El `SKILL.md` declara `allowed-tools`; el cargador intersecta esa lista con las herramientas que el rol del usuario tiene autorizadas, de modo que una skill no puede otorgar más permisos de los que el usuario ya posee.

El grafo genérico planifica con el LLM, distribuye pasos independientes con `Send`, integra resultados, verifica las reglas de la skill y, si corresponde, pausa con `interrupt()` antes de entregar el archivo. Se referencia en `src/basecards/agentes/tarea/grafo.py (pendiente / archivo)`. Ejemplos de aplicación son el reporte semanal de KPIs, el lote de presentaciones, la conciliación de extractos, la calidad de datos de otro cubo, la ficha de modelo y el resumen del historial de incidentes.

### 3.8 Mecánica de no linealidad y contratos de LangGraph

LangGraph guarda el estado después de cada nodo en un checkpoint. Una pausa se reanuda con `Command(resume=...)` usando el mismo `thread_id`; el nodo que contiene `interrupt()` no tiene efectos secundarios y la acción irreversible vive en el nodo siguiente. Las ramas de `Send` se reúnen mediante reducers como `operator.add`. Los ciclos de redacción son acotados por contadores del estado; los loops ReAct por pasos, llamadas repetidas y presupuesto de contexto. `config_loop` fija `max_concurrency` y `recursion_limit` (número máximo de pasos encadenados del grafo); el perfil limita las peticiones simultáneas al LLM.

Los guardrails (barreras de control) viven en código:

- **`excede_tope` (tope de pasos).** Cierra el loop al alcanzar `MAX_PASOS_REACT`, ocho por subagente.
- **`clave_llamada` (antirrepetición).** Bloquea una herramienta con los mismos argumentos normalizados y devuelve el aviso al LLM.
- **`excede_presupuesto` (presupuesto de contexto).** Resume el historial al superar el 80 % de `LLM_NUM_CTX`; si aun así no cabe, cierra.
- **Salida válida.** El cierre valida el esquema con máximo dos reintentos que incluyen el error de validación.
- **Evidencia.** Cada elemento de evidencia cita `llamada_id`; una referencia inexistente se rechaza.
- **Revisión humana.** La bandera se calcula con la fórmula de confianza, los pasos agotados, el esquema y las referencias de evidencia.
- **`policy.check` (permisos).** Se evalúa en el envoltorio de cada herramienta con el `RunContext`, no con el texto que produce el LLM.

### 3.9 Interacción del stack en esta capa

LangGraph 1.2.21 aporta el grafo explícito, `interrupt()` y `Send`. `PostgresSaver` y `PostgresStore` conservan estado y preferencias cuando la configuración de Postgres está disponible; E6 cae a `InMemorySaver` en local. Redis gestiona la cola y el límite global de concurrencia. La validación de skills usa Pydantic, JSON Schema y YAML; `metadata.json` conserva versión, autor, aprobador, fecha, hash y salidas. Las plantillas de branding y los ensambladores aplican formato de forma determinista. El sandbox ejecuta conversiones y código generado sin red. `policy.check` y `herramienta_segura` conectan identidad, autorización y bitácora con cada llamada.

### 3.10 Diagrama Mermaid — Nivel 3A: topología multiagente

```mermaid
flowchart TB
    EVT[Evento del sistema o mensaje] --> SUP[Supervisor de intención]

    subgraph SOPORTE[Agente de Soporte de Datos]
        VAL[Validar el corte] --> DESV[Detectar desviaciones]
        DESV --> POL[Aplicar política y abrir tickets]
    end

    subgraph COPILOTO[Copiloto de análisis]
        TRI[Triage] --> ANA[Análisis ReAct]
        ANA --> REP[Reporte]
        REP --> CIE[Cierre en código]
    end

    subgraph ARCHIVOS[Generación de presentaciones y documentos]
        HAB[Validar la skill] --> MET[Calcular métricas]
        MET --> GRA[Generar gráficas en paralelo]
        GRA --> SEC[Preparar secciones]
        SEC --> RED[Redactar secciones en paralelo]
        RED --> ENS[Ensamblar el archivo]
        ENS --> VER[Verificar cifras]
        VER --> APR[Aprobar la publicación]
    end

    TAR[Grafo de tarea]
    SUP -->|corte o revalidación| VAL
    SUP -->|pregunta| TRI
    SUP -->|solicitud de archivo| HAB
    SUP -->|tarea con skill| TAR

    PRON[(Predicciones del MPDC)] --> DESV
    PRON --> ANA
    PRON --> MET
    POL --> AUD[(Auditoría)]
    CIE --> AUD
    APR --> AUD
    TAR --> AUD
```

### 3.11 Diagrama Mermaid — Nivel 3B: ciclos y puntos de control

```mermaid
sequenceDiagram
    autonumber
    participant API
    participant G as Grafo LangGraph
    participant L as LLM local (Ollama)
    participant V as Verificador
    participant H as Humano
    participant SB as SandboxRunner

    API->>G: invoke(entrada, config[configurable])
    G->>G: validar skill y comparar línea base
    Note over G,API: PostgresSaver opcional con AGENT_DB_URL, E6 usa el thread_id user_id:trabajo_id:presentaciones
    alt skill nueva o modificada
        G->>H: interrupt_skill(diff, versión, deck de ejemplo)
        H-->>G: Command(resume=decisión)
        alt rechazo
            G-->>API: fin sin métricas ni ensamblaje
        end
    end
    G->>G: calcular métricas y generar gráficas en paralelo
    par por sección
        G->>L: redactar_seccion(objetivo, resumen, num_ctx)
        L-->>G: texto con marcadores
    end
    alt cifra literal o marcador inválido
        G->>L: reintento con retroalimentación
        L-->>G: segunda respuesta
    end
    G->>G: ensamblar la presentación
    G->>V: documento_verificar_cifras
    alt discrepancia solo de texto y quedan intentos
        G->>G: preparar reintento y volver a redactar
    else discrepancia de tabla, celda o gráfica
        G-->>API: error terminal sin publicación
    else cero discrepancias
        G->>H: interrupt_publicacion(archivo, miniaturas)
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

La ejecución inicia en la API o en un evento de corte, pasa por un worker y termina en un resultado estructurado o un archivo auditado. El mapa organiza los módulos del árbol y los contratos arquitectónicos; las referencias que completan el contrato se marcan con `(pendiente / archivo)`. Las funciones listadas son las que activan cada capacidad; en los módulos de contrato, los nombres describen la interfaz esperada.

### 4.2 Tabla de ejecución

| Etapa / capacidad | Archivo(s) | Función(es) activada(s) | Evento / condición disparadora |
|---|---|---|---|
| Plataforma común: configuración | `src/basecards/plataforma/config.py` | `Perfil`, `PerfilHardware`, `Settings`, `obtener_settings` | Arranque del proceso o lectura de entorno. |
| Plataforma común: LLM | `src/basecards/plataforma/llm.py` | `crear_chat_model`, `crear_embeddings`, `verificar_contexto`, `leer_tokens` | Arranque de API o worker; cada llamada exige ventana válida. |
| Plataforma común: identidad y contexto | `src/basecards/api/auth.py`; `src/basecards/plataforma/contexto.py` | `decodificar_jwt`, `contexto_desde_claims`, `obtener_contexto`, `contexto_desde_config`, `thread_id` | Petición con JWT autenticada. |
| Plataforma común: loop ReAct | `src/basecards/plataforma/loop_react.py`; `src/basecards/plataforma/estado.py`; `src/basecards/plataforma/guardrails.py` | `construir_loop_react`, `config_loop`, `estado_inicial`, `excede_tope`, `excede_presupuesto`, `clave_llamada` | Subagente de diagnóstico, análisis o redacción. |
| Plataforma común: permisos y bitácora | `src/basecards/plataforma/policy.py`; `src/basecards/plataforma/herramientas.py` | `check`, `herramienta_segura`, `herramientas_de`, `registrar_regla`, `suscribir_bitacora` | Cada llamada de herramienta. |
| Plataforma común: memoria y checkpoints | `src/basecards/plataforma/memoria.py`; `src/basecards/plataforma/contexto_prompt.py` | `crear_checkpointer`, `crear_store`, `olvidar_preferencias`, `archivar_checkpoints`, `ensamblar_contexto` | Compilación de grafo, reanudación o gestión de preferencias. |
| Plataforma común: supervisor de intención | `src/basecards/agentes/supervisor.py (pendiente / archivo)` | `clasificar_intencion`, `enrutar_evento` | Mensaje de texto libre o evento del sistema. |
| Ingesta y validación: carga y reglas | `src/basecards/soporte/carga.py`; `src/basecards/soporte/pipeline_e1.py`; `src/basecards/soporte/reglas/r_reglas.py`; `src/basecards/soporte/reglas/p_reglas.py`; `src/basecards/soporte/reglas/c_reglas.py` | `cargar_csv`, `normalizar_catalogos`, `castear_tipos`, `perf_month`, `mob_max`, `corte_anterior_derivado`, `validar_corte`, `validar_dataframe`, `evaluar_esquema`, `evaluar_r`, `evaluar_p`, `evaluar_c` | Corte cargado, revalidación o programación. |
| Ingesta: Parquet tipado | `src/basecards/ingesta/corte.py` | `ingerir_csv`, `leer_corte`, `leer_manifiesto` | CSV del corte (`python -m basecards.ingesta`). |
| Pronóstico: entrenamiento y registro | `src/basecards/modelo/entrenar.py`; `src/basecards/modelo/backtest.py`; `src/basecards/modelo/calibracion.py`; `src/basecards/modelo/bundle.py`; `src/basecards/modelo/ficha.py`; `src/basecards/modelo/registro.py` | `entrenar`, `preparar_datos`, `backtest`, `offsets_cqr`, `decidir_promocion`, `guardar_bundle`, `marcar_champion`, `ficha_modelo`, `registrar` | Corte apto y ventana de entrenamiento (`python -m basecards.modelo.entrenar`). |
| Pronóstico: puntuación del corte | `src/basecards/modelo/puntuar.py`; `src/basecards/modelo/features.py`; `src/basecards/modelo/indicadores.py` | `puntuar`, `construir_tabla`, `agregar_indicadores`, `tabla_predicciones`, `cohortes_horizonte`, `ranking_estrategias`, `pronostico_m4` | Champion verificado y corte apto (`python -m basecards.modelo.puntuar`); al terminar escribe `predicciones_listas`. |
| Pronóstico: contrato de predicciones | `src/basecards/soporte/predicciones/loader.py`; `src/basecards/soporte/predicciones/esquema.py`; `src/basecards/soporte/predicciones/mock.py`; `config/predicciones.yaml` | `cargar_predicciones`, `validar_esquema_predicciones`, `generar_predicciones_mock` | Evento `predicciones_listas` o consumo de K-01. |
| Pronóstico: API de puntuación | `src/basecards/api/rutas_mpdc.py`; `src/basecards/api/esquemas.py`; `src/basecards/api/app.py` | `montar_score_cohorte`, `cargar_estado`, `score_cohorte`, `ranking`, `cohortes` | `POST /score-cohorte`, `GET /ranking-estrategias`, `GET /cohortes`, `GET /salud` y `GET /modelo`. |
| Detección de desviaciones: comparación | `src/basecards/soporte/pipeline_e3.py`; `src/basecards/soporte/reglas/k_reglas.py` | `comparar_curva_esperada`, `validar_corte_e1_e3`, `evaluar_k01` | Predicciones y valores observados disponibles. |
| Detección de desviaciones: enriquecimiento | `src/basecards/soporte/consolidar.py`; `src/basecards/soporte/enriquecer.py`; `src/basecards/soporte/prioridad.py`; `src/basecards/soporte/confianza.py`; `src/basecards/soporte/diagnostico_determinista.py` | `consolidar_hallazgos`, `enriquecer_hallazgos`, `calcular_prioridad`, `calcular_confianza`, `diagnosticar_determinista` | Hallazgos de ingesta y comparación consolidados. |
| Tickets: política de acciones | `src/basecards/soporte/politica.py`; `src/basecards/plataforma/policy.py`; `config/politica.yaml` | `aplicar_politica`, `check` | Hallazgo con prioridad y confianza. |
| Tickets: bandeja y conector | `src/basecards/soporte/tickets.py`; `dashboard/paginas/tickets.py` | `BandejaTickets`, `ticket_actualizar_campos`, `registrar_feedback`, `corte_dictaminar` | Hallazgo K-01 y acción manual en la página E4; SQLite local en la implementación local, conectores externos pendientes. |
| Copiloto: ruta HTTP | `src/basecards/api/rutas_copiloto.py` | `preguntar`, `invocar_copiloto` | `POST /copiloto/preguntar`. |
| Copiloto: grafo | `src/basecards/copiloto/grafo.py` | `triage`, `analisis`, `reporte`, `cierre` | Pregunta clasificada. |
| Generación de archivos: skills | `src/basecards/herramientas/skills.py`; `skills/aprobadas/seguimiento-cosechas/` | `skill_validar`, `skills_listar`, `skills_leer`, `skill_hash_contenido` | Paquete curado y skill seleccionada. |
| Generación de archivos: métricas | `src/basecards/herramientas/metricas.py` | `metricas_calcular`, `compilar_metrica`, `compilar_expresion` | Skill validada. |
| Generación de archivos: gráficas | `src/basecards/herramientas/graficas.py` | `graficas_generar` | Métricas y `charts.yaml`. |
| Generación de archivos: narrativa | `src/basecards/presentaciones/nodos/redactar.py`; `src/basecards/presentaciones/marcadores.py` | `redactar_seccion`, `parsear`, `render`, `contiene_cifras_literales` | Objetivo de sección y resumen de métricas. |
| Generación de archivos: ensamblaje y conversión | `src/basecards/herramientas/pptx_ensamblar.py`; `src/basecards/herramientas/docx_ensamblar.py`; `src/basecards/herramientas/xlsx_ensamblar.py`; `src/basecards/herramientas/conversion.py` | `pptx_ensamblar`, `docx_ensamblar`, `xlsx_ensamblar`, `documento_convertir`, `documento_miniaturas` | Narrativa, métricas y visuales listas; aprobación o miniaturas. |
| Generación de archivos: verificación | `src/basecards/herramientas/verificacion.py` | `documento_verificar_cifras` | Archivo ensamblado. |
| Generación de archivos: grafo | `src/basecards/agentes/presentaciones/grafo.py`; `src/basecards/presentaciones/estado.py` | `construir_grafo`, `validar_skill`, `interrupt_skill`, `calcular_metricas`, `generar_grafica`, `preparar_secciones`, `redactar_seccion`, `ensamblar_pptx`, `verificar_cifras`, `interrupt_publicacion`, `publicar`, `convertir_pdf` | Trabajo de presentación. |
| Revisión y publicación: aprobaciones | `src/basecards/api/rutas_aprobaciones.py`; `src/basecards/agentes/presentaciones/grafo.py` | `resolver_aprobacion`, `interrupt_skill`, `interrupt_publicacion` | Skill nueva, archivo verificado o decisión humana. |
| Auditoría y observabilidad | `src/basecards/plataforma/auditoria.py`; `src/basecards/plataforma/policy.py`; `src/basecards/api/rutas_salud.py` | `registrar`, `verificar_cadena`, `exportar_jsonl`, `salud` | Decisión, evento de política o sonda; E6 replica desde `BitacoraJSONL`; SIEM/MLflow operativo quedan fuera de la implementación local. |

### 4.3 Diagrama Mermaid — Nivel 4: secuencia de ejecución en tiempo de ejecución

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuario o evento
    participant K as Keycloak
    participant A as FastAPI
    participant Q as Cola y worker
    participant G as Grafo LangGraph
    participant C as Código determinista
    participant L as LLM local (Ollama)
    participant DB as PostgreSQL y DuckDB
    participant SB as SandboxRunner
    participant H as Aprobador

    U->>K: autenticación OIDC
    K-->>U: JWT
    U->>A: petición, carga de corte o solicitud de archivo
    A->>A: validar JWT y crear RunContext
    A->>Q: encolar trabajo con thread_id
    Q->>G: invoke(entrada, config[configurable])
    G->>C: validar el corte, comparar la curva o validar la skill
    C->>DB: leer Parquet, catálogo, predicciones o metadatos
    DB-->>C: resultado estructurado
    C->>G: métricas, hallazgos o decisión de ruta
    G->>L: diagnóstico, triage o narrativa con contexto acotado
    L-->>G: JSON o texto validable
    G->>C: validar esquema, evidencia, marcadores y permisos
    C->>DB: checkpoint, archivos y auditoría
    alt presentación
        G->>SB: gráficas, conversión o miniaturas
        SB-->>G: rutas y resultados
        G->>H: interrupt de skill o publicación
        H-->>G: Command(resume=decisión)
    else soporte
        G->>DB: ticket local, hallazgo y confianza
    end
    G-->>A: salida estructurada, trabajo o archivo
    A-->>U: respuesta, reporte, ticket o enlace
```

### 4.4 Referencias normativas

- `docs/PRD_agentes.md`: requisitos, etapas del flujo, reglas de negocio, modelo de pronóstico, agentes, seguridad y alcance.
- `docs/Manual_Tecnico_Plataforma_BaseCards.md`: decisiones de arquitectura, contratos técnicos, despliegue, skills, sandbox, LangGraph y formatos.
- `docs/ARQUITECTURA_AWS.md`: despliegue propuesto en AWS con los mismos contratos, justificación de vLLM y estimación de costos.

## 5. Glosario

**Datos y negocio**

- **Cohorte.** Conjunto de cuentas que comparten cosecha y atributos de originación; se identifica por la combinación de `VINTAGE`, `STRATEGY`, `STRATEGY_SEGMENT`, `PRODUCT`, `CHANNEL`, `AGE_TAG` y `SCORE_TAG`.
- **Cosecha (vintage).** Mes de apertura de un grupo de cuentas, expresado como año y mes; columna `VINTAGE`.
- **MOB (mes en libro).** Número de meses transcurridos desde la apertura de la cuenta; el primer mes es `MOB 0`.
- **Corte.** Archivo mensual del cubo con una fecha de referencia; todas las reglas y métricas se evalúan contra ese corte.
- **Exposición.** Cuentas o saldo elegibles para medir un indicador; K-01 solo evalúa celdas con al menos 200 cuentas expuestas y el entrenamiento excluye las que no tienen exposición.
- **Reexpresión.** Cambio retroactivo de los valores de un corte anterior; se detecta comparando el corte actual contra el corte anterior derivado.
- **NCL (pérdida neta por incumplimiento).** Monto de pérdida por créditos que dejaron de pagarse, neto de recuperaciones.
- **Over30.** Cuentas con más de 30 días de atraso; su tasa se mide sobre `ENRACCTS`.
- **Margen por cuenta.** `MARGEN / ACCOUNTS`, con `MARGEN = REVENUE - NCLAMTS - Σ EXPENSES_TOTAL(m ≤ MOB)`, porque ingresos y pérdida vienen acumulados al MOB.
- **Recalibration y DARIA.** Familias de estrategia de originación presentes en el cubo; cada una tiene reglas de vigencia y mezcla esperada por cosecha.
- **Puntaje (score).** Valor ordinal que resume el riesgo de originación; el sistema usa `SCORE_ORD` dentro de la familia de estrategia.
- **KPI (indicador clave de desempeño).** Métrica con meta explícita; por ejemplo, el MAPE de Over30 a tres MOB.
- **Hallazgo.** Registro de una regla incumplida o de una desviación, con severidad, filas afectadas, monto y muestra de evidencia.
- **Dictamen.** Veredicto de aptitud de un corte: `apto` o `no apto`.
- **Ticket.** Incidente registrado en la bandeja local a partir de un hallazgo, con prioridad, confianza y acciones autorizadas.
- **Reglas R (esquema y tipos).** Verifican columnas, tipos, rangos y llaves del cubo.
- **Reglas P (plausibilidad).** Verifican coherencia interna entre montos, cuentas y fechas.
- **Reglas C (continuidad).** Comparan el corte actual contra el corte anterior derivado para detectar reexpresiones y saltos.
- **Reglas N (normalización).** Homologan catálogos y valores de texto antes de validar.
- **K-01 (regla de desviación).** Marca una cohorte cuando el valor observado queda fuera de la banda esperada entre `q05` y `q95`.
- **Verificación de cifras.** Comprobación, cifra por cifra, de que el archivo generado coincide con las métricas calculadas; exige cero discrepancias para publicar.
- **Marcador.** Expresión entre llaves dobles que la narrativa usa en lugar de una cifra; el código la sustituye por el valor calculado y formateado.
- **Skill (habilidad empaquetada).** Paquete versionado con instrucciones, esquema de datos, métricas, gráficas y metadatos que define un tipo de entregable.
- **Artefacto (archivo generado).** Documento, hoja de cálculo, presentación, PDF o export de datos producido por el sistema.

**Modelo de pronóstico**

- **MPDC (Modelo de Pronóstico de Desempeño por Cohorte).** Conjunto de nueve modelos cuantílicos que estiman la curva esperada de tres indicadores por cohorte y MOB.
- **Cuantil.** Valor que un indicador no supera con una probabilidad dada; el sistema usa `q05`, `q50` y `q95`.
- **Regresión cuantílica.** Técnica que estima un cuantil del indicador en lugar de su promedio.
- **Gradient boosting.** Técnica que combina muchos árboles de decisión pequeños, cada uno corregido por el error del anterior.
- **Pérdida pinball.** Función de pérdida de la regresión cuantílica; penaliza de forma asimétrica los errores por encima y por debajo del cuantil.
- **CQR (calibración conformalizada de regresión cuantílica).** Ajuste posterior que amplía o contrae la banda para que la cobertura observada coincida con la declarada.
- **Banda 5–95.** Intervalo entre `q05` y `q95`; su cobertura objetivo es 90 % ± 5 puntos porcentuales.
- **Backtest (prueba retrospectiva de origen móvil).** Entrenamiento con datos hasta una fecha y evaluación en los meses posteriores, repetido en varias fechas de corte.
- **Champion (modelo vigente).** Versión registrada que atiende las predicciones; se promueve solo si mejora la pérdida del cuantil 50 % y mantiene la cobertura.
- **Model card (ficha del modelo).** Documento con propósito, datos, metodología, desempeño, limitaciones y monitoreo, alineado con la guía SR 11-7 de la Reserva Federal y la Oficina del Contralor de la Moneda (OCC) sobre gestión de riesgo de modelos.
- **SHAP (atribuciones).** Valores que reparten la predicción entre las features y explican qué factores la empujan.
- **MAE (error absoluto medio) y RMSE (error cuadrático medio).** Medidas de error en las mismas unidades del indicador; se calculan ponderadas por exposición.
- **MAPE (error porcentual absoluto medio).** Error relativo promedio, expresado en porcentaje.
- **Correlación de Spearman.** Medida de coincidencia entre dos rankings; se usa para evaluar el orden de estrategias por margen.
- **MAD (desviación absoluta mediana).** Medida de dispersión robusta a valores extremos; se usa para detectar saltos de carga.
- **Puntaje z.** Número de desviaciones estándar que separa un valor de la media o mediana de referencia.
- **Isolation Forest.** Modelo que detecta anomalías aislando observaciones con particiones aleatorias.
- **Embedding.** Representación numérica de un texto que permite medir similitud entre documentos.
- **Features (variables de entrada).** Campos que el modelo usa para predecir; nunca incluyen el indicador del mismo MOB ni MOB posteriores.

**Agentes y orquestación**

- **Grafo.** Conjunto de nodos y aristas que define el orden y las rutas de una ejecución.
- **Nodo y arista.** Un nodo ejecuta un paso; una arista indica el siguiente paso y puede llevar una condición.
- **Estado (`GraphState`, `EstadoReAct`).** Estructura tipada que viaja entre nodos y se actualiza con resultados parciales.
- **Reducer (función de combinación).** Regla que fusiona los resultados de ramas paralelas, por ejemplo `operator.add`.
- **`Send`.** Primitiva de LangGraph que lanza una rama independiente por elemento, sin fijar el orden de llegada.
- **`interrupt()`.** Pausa que suspende el grafo y espera una decisión humana; el nodo que la contiene no ejecuta efectos secundarios.
- **`Command(resume=...)`.** Reanudación de un grafo pausado con la respuesta humana, usando el mismo `thread_id`.
- **Checkpoint (punto de control).** Copia persistida del estado después de cada nodo; permite reanudar y auditar.
- **`thread_id` (identificador de hilo).** Clave que agrupa los checkpoints de una conversación: usuario, sesión y agente.
- **Loop ReAct (ciclo de razonamiento y acción).** Bucle en el que el LLM alterna mensajes y llamadas a herramientas hasta cerrar con evidencia.
- **Guardrail (barrera de control).** Regla en código que limita pasos, repeticiones, contexto, esquema o permisos.
- **Humano en el ciclo.** Pausa obligatoria antes de una acción irreversible, con decisión autenticada y registrada.
- **Subagente.** Nodo con su propio loop ReAct, acotado por herramientas y pasos.
- **`allowed-tools` (herramientas permitidas).** Lista cerrada de funciones que un agente puede invocar; se intersecta con los permisos del rol.
- **Grafo de tarea.** Flujo genérico que ejecuta una skill nueva combinando planificación, pasos paralelos, verificación y aprobación.
- **Token.** Unidad mínima de texto que el LLM procesa; puede ser una palabra o un fragmento de palabra.
- **Ventana de contexto.** Cantidad máxima de tokens que el LLM puede recibir y recordar en una llamada.

**Documentos**

- **Ensamblador.** Componente determinista que arma un archivo aplicando plantilla, estilos y contenido ya calculado.
- **Branding (identidad visual).** Paleta, tipografía, márgenes y disposiciones de la plantilla corporativa.
- **Layout (disposición).** Plantilla de diapositiva o página que define dónde va cada bloque.
- **Miniatura.** Imagen de vista previa de una página o diapositiva, generada para la revisión humana.

**Infraestructura y seguridad**

- **OIDC (OpenID Connect), JWT y JWKS.** Protocolo de identidad, token firmado y conjunto de claves públicas con el que se valida la firma.
- **SSE (eventos enviados por el servidor).** Mecanismo de transmisión de resultados parciales al navegador.
- **MCP (Model Context Protocol).** Protocolo para conectar herramientas externas mediante un servidor con operaciones declaradas.
- **REST.** Estilo de interfaz HTTP que expone recursos con operaciones de consulta y actualización.
- **Sandbox (entorno aislado).** Contenedor sin red y con límites de recursos donde se ejecutan conversiones y código generado.
- **SIEM (sistema de gestión de eventos e información de seguridad).** Destino de los registros de auditoría del banco.
- **MLflow.** Registro de modelos, parámetros, métricas y versiones.
- **DuckDB y Parquet.** Motor analítico embebido y formato columnar comprimido; el cubo se consulta en solo lectura.
- **Pandera.** Validador de esquemas de tablas de datos.
- **pgvector y HNSW.** Extensión de PostgreSQL para vectores e índice de búsqueda aproximada de vecinos.
- **BM25 y RRF (fusión recíproca de rangos).** Ranking léxico por frecuencia de términos y regla que combina varios rankings en uno.
- **Hash.** Resumen digital de un contenido; cualquier cambio en el contenido cambia el hash.
- **Idempotente.** Operación que puede repetirse sin duplicar su efecto.
