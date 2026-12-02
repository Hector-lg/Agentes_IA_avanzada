# Arquitectura propuesta de Base Cards en AWS

**Versión documental:** 0.1 (01/12/2026). Complementa `docs/ARQUITECTURA_SISTEMA.md` (arquitectura lógica y contratos internos), el PRD v1.3 y el Manual técnico 0.4.

**Estado.** Propuesta de despliegue productivo. No hay infraestructura creada ni código modificado; los cambios de código que la propuesta necesita se enumeran en la sección 6 para implementarse después, en commits separados.

## 0. Resumen ejecutivo

La plataforma ya corre en contenedores (Docker Compose) con fronteras limpias: Keycloak para identidad, FastAPI y Streamlit como entradas, LangGraph en workers, PostgreSQL con pgvector, Redis, archivos Parquet que lee DuckDB y un LLM detrás de una sola fábrica (`crear_chat_model`). Eso permite llevarla a AWS cambiando el *dónde corre* casi sin tocar el *qué hace*.

Decisiones principales:

1. **Región de datos y aplicación: `mx-central-1` (México Central).** Toda la aplicación, la base de datos, los archivos y la auditoría quedan en México, en una VPC privada sin salida a Internet, con acceso desde la red del banco por Direct Connect.
2. **Cómputo: Amazon EKS** con los mismos contenedores. `docker-compose.yml` se traduce a un chart de Helm (ya previsto en el Manual como `infra/helm/basecards/`).
3. **Estado administrado:** RDS for PostgreSQL 17 Multi-AZ (soporta pgvector) en lugar del contenedor de Postgres y ElastiCache (Valkey, compatible con el protocolo Redis) en lugar del contenedor de Redis. El código no cambia: solo cambian `APP_DB_URL`, `AGENT_DB_URL` y `REDIS_URL`.
4. **Archivos:** Amazon EFS montado en las mismas rutas (`/app/data`, `/app/artefactos`, `/app/skills`) porque E6 y las skills usan `rename`/`os.replace` atómicos y DuckDB lee Parquet como archivo local; S3 queda para la zona de aterrizaje del CSV, artefactos de MLflow, respaldos y exportaciones de auditoría con Object Lock.
5. **LLM: vLLM en lugar de Ollama.** A la fecha, la lista de precios de AWS no ofrece **ninguna instancia GPU en `mx-central-1`**, así que la inferencia vive en una VPC privada en `us-east-1`, unida por Transit Gateway. vLLM expone la API de OpenAI (`/v1/chat/completions`, `/v1/embeddings`); Amazon Bedrock expone la misma API en `bedrock-mantle`. Con un solo cambio en `llm.py`, pasar de vLLM a Bedrock (o al revés) es configuración.
6. **Costos (On-Demand, precios del 01/12/2026):** la plataforma base cuesta cerca de **USD 2,018/mes**. El LLM cuesta **USD 2,991/mes** con vLLM en alta disponibilidad (2× GPU L40S 24/7) o **USD 84/mes** con Bedrock `gpt-oss-120b` en el escenario de 30 usuarios. Bedrock es más barato hasta unos 15.8 mil millones de tokens al mes, unas 18 veces el escenario de 150 usuarios. La elección entre ambos es de política (residencia, control del modelo), no de costo; ver sección 8.

## 1. Punto de partida y principios de la migración

### 1.1 Lo que ya existe

| Pieza local | Tecnología | Dónde se declara |
|---|---|---|
| Identidad | Keycloak 26.8.2, realm `basecards`, OIDC, JWT RS256 | `docker-compose.yml` (`keycloak`), `infra/keycloak/realm-basecards.json` |
| API | FastAPI + Uvicorn en `:8000` | `src/basecards/api/app.py`, servicio `api` |
| Portal | Streamlit en `:8501` con `st.login` | `src/basecards/portal/`, `dashboard/`, servicio `dashboard` |
| Orquestación | LangGraph 1.2.21 (grafos de copiloto, soporte y E6) | `src/basecards/copiloto/`, `src/basecards/agentes/` |
| LLM | Ollama 0.40.16, `qwen3.8:27b` y `qwen3-embedding:0.6b` | servicio `ollama`, `src/basecards/plataforma/llm.py` |
| Base de datos | PostgreSQL 17 + pgvector 0.8.7 (auditoría, aprobaciones, checkpoints, `documentos_chunks`, `predicciones_cohorte`) | servicio `postgres`, `infra/postgres/init.sql` |
| Cola y eventos | Redis 8.10.3 (semáforo del LLM, stream `basecards:eventos`) | servicio `redis`, `src/basecards/plataforma/semaforo.py`, `src/basecards/modelo/persistencia.py` |
| Datos | CSV → Parquet tipado + `manifest.json`; DuckDB en solo lectura | `src/basecards/ingesta/corte.py`, `data/cortes/{corte}/` |
| Modelo | LightGBM + MLflow, bundle con SHA-256 | `src/basecards/modelo/`, `artefactos/modelos/mpdc/v{N}/` |
| Archivos E6 | borradores, miniaturas, publicados, `trabajo.json` | `artefactos/presentaciones/{user_id}/{trabajo_id}/` |
| Sandbox | contenedor efímero `--network none` con LibreOffice y Poppler | `infra/sandbox/Dockerfile`, `src/basecards/herramientas/conversion.py` |
| Tickets E4 | SQLite local | `data/tickets/bandeja.sqlite3`, `src/basecards/soporte/tickets.py` |

### 1.2 Principios

- **Mismo contenedor, mismo código.** La imagen `bc/api:0.1.0` corre igual en Compose y en EKS. Lo que cambia son variables de entorno, volúmenes y la red.
- **Mismas rutas de archivo.** El código resuelve rutas relativas al repo (`data/`, `artefactos/`, `skills/`); en EKS se montan volúmenes en esas rutas, de modo que no hace falta un SDK de almacenamiento.
- **Servicio administrado solo donde el protocolo es idéntico.** RDS habla PostgreSQL, ElastiCache habla el protocolo de Redis, EFS es NFS/POSIX. Se evitan reemplazos que obliguen a reescribir (por ejemplo, DynamoDB en lugar de Postgres o Cognito en lugar de Keycloak).
- **Nada público.** Sin Internet Gateway ni NAT en la VPC de la aplicación; todo servicio de AWS se alcanza por VPC endpoints.
- **Cifrado con llaves del banco.** Cada almacén usa una CMK de AWS KMS administrada por el banco.

## 2. Restricciones verificadas (01/12/2026)

Se consultó la AWS Price List API pública (publicaciones del 01/12/2026) y la documentación de Bedrock:

1. **`mx-central-1` no tiene instancias GPU.** La lista de precios de EC2 para México Central no contiene ningún tipo `g4`, `g5`, `g6`, `g6e`, `g7e`, `p4`, `p5` ni `p6`; las familias de propósito general (`m7i`, `c7i`, `m7g`) sí están.
2. **Bedrock en `mx-central-1` solo vende inferencia "Global".** Los modelos de Anthropic y OpenAI que aparecen para México Central tienen usos `*_global_standard`, es decir, inferencia entre regiones que AWS enruta a cualquier región del mundo. Los modelos de pesos abiertos que usa el proyecto (`gpt-oss-120b`, Qwen3) no aparecen en México Central; sí están en `us-east-1` con inferencia en la propia región.
3. **Bedrock ofrece la API de OpenAI.** El endpoint `bedrock-mantle` atiende `https://bedrock-mantle.{región}.api.aws/v1/chat/completions` y desde el 12/02/2026 se puede usar por AWS PrivateLink en `us-east-1`, entre otras regiones ([documentación](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions-mantle.html), [anuncio](https://aws.amazon.com/about-aws/whats-new/2026/02/amazon-bedrock-expands-aws-privatelink-support-openai-api-endpoints)).

**Consecuencia.** Con cualquier opción de LLM (vLLM autoalojado o Bedrock), los prompts y las respuestas se procesan fuera de México. Lo que viaja es texto acotado por `ensamblar_contexto`: métricas agregadas del cubo, hallazgos, objetivos de sección y marcadores; no hay datos por cuenta ni datos personales (PRD, acotamiento §1.3). Aun así, **Cumplimiento y Jurídico deben validar** que esa transferencia cumple los requisitos que la CNBV y las políticas internas fijan para servicios de cómputo en la nube. Si la respuesta es no, la alternativa es GPU en el centro de datos del banco conectada por Direct Connect, o esperar GPU en `mx-central-1`; el diseño no cambia porque el LLM ya está detrás de una URL.

## 3. Arquitectura propuesta

### 3.1 Vista a grandes rasgos

La plataforma se divide en dos regiones de AWS. En México Central (`mx-central-1`) viven la aplicación, los datos y la auditoría. En N. Virginia (`us-east-1`) vive solo la inferencia del LLM, porque es donde hay GPU. Los usuarios del banco nunca pasan por Internet: entran por el enlace privado del banco (AWS Direct Connect) hasta un balanceador interno. Detrás del balanceador, un clúster de Kubernetes administrado (Amazon EKS) ejecuta los mismos contenedores que hoy corren en Docker Compose. Esos contenedores guardan el estado en servicios administrados que usan el mismo protocolo que hoy (PostgreSQL y Redis), leen y escriben archivos en un sistema de archivos compartido y consultan al LLM por una red privada entre regiones.

![Vista a grandes rasgos](diagramas/aws/arquitectura_aws_resumen.png)

### 3.2 Arquitectura completa

El diagrama completo muestra todos los servicios y por dónde pasa cada dato. Se lee de arriba hacia abajo:

- **Red corporativa del banco.** Ahí están los usuarios, el extractor que entrega el CSV mensual del cubo y el directorio corporativo (Active Directory o Entra ID) del que salen las identidades.
- **Entrada a AWS.** Direct Connect lleva el tráfico del banco a un AWS Transit Gateway, el enrutador central que une la red del banco, la VPC de la aplicación y la VPC de inferencia. Las peticiones de los usuarios pasan por AWS WAF (firewall de aplicaciones web) y llegan a un Application Load Balancer interno, que termina TLS con un certificado de AWS Certificate Manager.
- **VPC privada de la aplicación.** No tiene Internet Gateway ni NAT, así que ningún componente puede salir a Internet. Tiene dos tipos de subred: las de aplicación, donde corre EKS, y las de datos, donde viven Amazon RDS for PostgreSQL, Amazon ElastiCache y Amazon EFS.
- **Amazon EKS.** Ejecuta el portal en Streamlit, la API en FastAPI, Keycloak, los workers de LangGraph, los Jobs de ingesta (E1) y del modelo MPDC (E2), MLflow y el SandboxRunner, que convierte documentos sin acceso a red.
- **Servicios regionales.** Amazon S3 guarda el CSV de entrada, los artefactos de MLflow y las exportaciones de auditoría. AWS KMS cifra todos los almacenes con llaves del banco. AWS Secrets Manager entrega las credenciales a los pods. Amazon CloudWatch recibe logs y métricas.
- **Región de inferencia.** Una segunda VPC en `us-east-1`, unida a México por peering de Transit Gateway, con vLLM en nodos GPU y, como alternativa, un endpoint privado (AWS PrivateLink) hacia Amazon Bedrock.

Los números de las flechas coinciden con la tabla de contratos de la sección 5. Los colores indican el tipo de dato: azul para peticiones HTTPS, verde para archivos (CSV, Parquet, PPTX), café para estado, colas y eventos, morado para el LLM y rojo para secretos y logs.

![Arquitectura completa](diagramas/aws/arquitectura_aws.png)

### 3.3 Detalle por tipo de flujo

#### Acceso de usuarios e identidad

Un analista abre el portal desde la red del banco. La petición viaja por **AWS Direct Connect**, un enlace dedicado entre el centro de datos del banco y AWS que no pasa por Internet (con una VPN Site-to-Site de respaldo), y entra al **Transit Gateway**. De ahí pasa por **AWS WAF**, que filtra ataques comunes a aplicaciones web (inyección SQL, scripts entre sitios, exceso de peticiones) con reglas administradas por AWS. Luego llega al **Application Load Balancer interno**, que reparte por ruta: `/` va al portal y `/auth` va a Keycloak.

**Keycloak** sigue siendo el proveedor de identidad, como hoy. La diferencia es que, en lugar de usuarios locales, se federa con el directorio corporativo por SAML u OIDC, y los grupos del directorio se traducen a los roles del realm (`analista`, `dueno_datos`, `lider_riesgo`, `admin`, `auditor`). Se conserva Keycloak, en lugar de usar Amazon Cognito, porque el realm, los clientes y los mapeos ya existen y la API ya valida sus tokens. El portal en Streamlit recibe el JWT y llama a la API con `Authorization: Bearer`. La API valida la firma RS256 contra las claves públicas de Keycloak (JWKS). Las contraseñas de base de datos, el secreto del cliente OIDC y el secreto de la cookie dejan de vivir en un `.env`: **AWS Secrets Manager** los guarda cifrados, los rota y los monta en cada pod con el Secrets Store CSI driver. Cada servicio tiene su propia identidad IAM (EKS Pod Identity).

![Acceso de usuarios e identidad](diagramas/aws/aws_1_acceso.png)

#### Datos del corte y modelo MPDC

Cada mes, el extractor del banco deposita el CSV del cubo (alrededor de 1 millón de filas y 22 columnas) en el prefijo `landing/` de un bucket de **Amazon S3**. S3 es almacenamiento de objetos durable. Aquí se configura con cifrado SSE-KMS, versionado, bloqueo de acceso público y una política que solo acepta al rol del extractor y solo por conexión cifrada. Un **Job de Kubernetes** ejecuta `python -m basecards.ingesta`, el mismo comando de hoy: lee el CSV en solo lectura, lo normaliza, lo tipa, lo valida y escribe `base_cards.parquet` y `manifest.json` en **Amazon EFS**.

EFS es un sistema de archivos NFS administrado y compartido entre todos los pods y entre zonas de disponibilidad. Para los archivos de trabajo se usa EFS y no S3 por dos razones del código actual: DuckDB y PyArrow leen el Parquet como archivo local, y E6 y las skills renombran archivos de forma atómica (`os.replace`), algo que S3 no permite. Como EFS se monta en las mismas rutas (`/app/data`, `/app/artefactos`, `/app/skills`), el código no cambia.

El **CronJob del MPDC** lee el Parquet tipado, puntúa el corte con el modelo `champion` y deja `predicciones.parquet` en EFS. Después hace tres cosas:

- Copia las predicciones a la tabla `predicciones_cohorte` de **Amazon RDS for PostgreSQL**. Es PostgreSQL 17 administrado, en modo Multi-AZ (una réplica en espera en otra zona), con respaldos automáticos y la extensión pgvector.
- Publica el evento `predicciones_listas` en el stream `basecards:eventos` de **Amazon ElastiCache**. Usa el motor Valkey, compatible con el protocolo de Redis, con TLS y réplica.
- Registra métricas y el alias `champion` en **MLflow**, que guarda su base de datos en RDS y los artefactos del modelo en S3.

![Datos del corte y modelo](diagramas/aws/aws_2_datos.png)

#### Ejecución de agentes e inferencia

Cuando un analista hace una pregunta al copiloto o pide una presentación, la API encola el trabajo en **ElastiCache** con su `thread_id`. Un worker de **LangGraph** lo toma cuando le toca turno en el semáforo del LLM. Durante la ejecución, el worker:

- guarda checkpoints, aprobaciones, auditoría y vectores en **RDS PostgreSQL**;
- lee el Parquet con DuckDB y escribe borradores, gráficas, presentaciones y `trabajo.json` en **EFS**;
- manda las conversiones de PPTX o DOCX a PDF, y las miniaturas, a un **Pod efímero del SandboxRunner**, al que una NetworkPolicy de Kubernetes le niega toda conexión de red;
- envía sus logs JSON de structlog a **Amazon CloudWatch** por medio de Fluent Bit.

Para usar el LLM, el worker hace `POST /v1/chat/completions` con el prompt ya acotado. Cuando el nodo exige salida estructurada, manda también el JSON Schema en `response_format`. La petición viaja por el **peering de Transit Gateway** entre `mx-central-1` y `us-east-1`, que AWS cifra y que no sale a Internet, y llega a la VPC de inferencia. Ahí **vLLM** sirve el modelo principal en nodos GPU **Amazon EC2 G6e** (NVIDIA L40S de 48 GB) dentro de un clúster EKS. Un segundo proceso de vLLM sirve los embeddings (`/v1/embeddings`, de 1,024 dimensiones, igual que hoy).

La alternativa es **Amazon Bedrock**, el servicio de modelos administrado de AWS. Se llega a él por **AWS PrivateLink**, un endpoint con IP privada dentro de la VPC, en el endpoint `bedrock-mantle`, que habla la misma API de OpenAI que vLLM. Por eso pasar de vLLM a Bedrock solo cambia la URL y el nombre del modelo.

![Agentes e inferencia](diagramas/aws/aws_3_agentes_llm.png)

### 3.4 Cuentas, regiones y red

| Elemento | Decisión | Justificación |
|---|---|---|
| Cuentas | Una cuenta de carga de trabajo (`basecards-prod`) y una de inferencia (`basecards-inferencia`), bajo AWS Organizations y Control Tower del banco; CloudTrail de organización hacia la cuenta de logs. | Separa permisos de quien opera GPU de quien opera datos; es el patrón de landing zone que suelen exigir los bancos. |
| Región principal | `mx-central-1`, 3 zonas de disponibilidad. | Residencia de datos en México y latencia baja desde la red del banco. |
| Región de inferencia | `us-east-1`. | Tiene GPU (L40S, H100, GPU de 96 GB) y el catálogo más completo de Bedrock con inferencia en región. |
| Conectividad corporativa | Direct Connect existente del banco hacia un Transit Gateway en `mx-central-1`, con VPN Site-to-Site de respaldo. | Los usuarios nunca salen a Internet; el banco ya opera este tipo de enlace. |
| VPC de aplicación | Subredes privadas de aplicación y de datos en 3 AZ; sin Internet Gateway ni NAT Gateway. | Ningún componente puede llamar a Internet, lo que refuerza RNF-03 a nivel de red. |
| Salida a servicios de AWS | Gateway endpoint de S3 e interface endpoints de ECR (api y dkr), KMS, Secrets Manager, STS, CloudWatch Logs y EFS. | Sin NAT, los pods necesitan endpoints privados para descargar imágenes, leer secretos y escribir logs. |
| Enlace a inferencia | Peering inter-región de Transit Gateway, cifrado por AWS, con rutas solo hacia el CIDR de la VPC de inferencia. | Tráfico privado de extremo a extremo; el LLM sigue siendo un destino de red privada, como hoy. |
| DNS | Zona privada de Route 53 (`basecards.internal`) asociada a ambas VPC. | Nombres estables como `api.basecards.internal` y `llm.basecards.internal`. |

### 3.5 Componentes en EKS

| Carga | Tipo en Kubernetes | Réplicas | Origen local |
|---|---|---|---|
| `api` | Deployment + HPA | 2–6 | servicio `api` |
| `dashboard` | Deployment | 2 (sesión pegajosa en el ALB) | servicio `dashboard` |
| `keycloak` | StatefulSet (modo clúster, caché Infinispan) | 2 | servicio `keycloak` |
| `workers` | Deployment + KEDA sobre la longitud de la cola | 2–10 | los workers que el Compose anuncia ("llegan después") |
| `ingesta` | Job (manual o disparado por evento S3) | 1 | `python -m basecards.ingesta` |
| `mpdc` | CronJob mensual + Job manual | 1 | servicio `mpdc` del perfil `e2` |
| `mlflow` | Deployment, backend en RDS, artefactos en S3 | 1 | `mlflow.db` local |
| `sandbox` | Pod efímero por conversión, `NetworkPolicy` que niega todo egreso, `securityContext` sin privilegios, `readOnlyRootFilesystem` | 0–N | `infra/sandbox/Dockerfile` |

Los nodos de aplicación son 3× `m7i.2xlarge` (8 vCPU, 32 GiB), uno por AZ. El sandbox corre en un node group aparte, con taint, para que LibreOffice no comparta nodo con la API.

## 4. Qué cambia y qué queda igual

| Componente | Local (hoy) | AWS (propuesta) | ¿Cambia el código? | Archivos involucrados | Justificación |
|---|---|---|---|---|---|
| Contenedores | Docker Compose | EKS + Helm | No | `docker-compose.yml` → `infra/helm/basecards/` (nuevo) | Mismas imágenes; Helm ya estaba previsto en el Manual. |
| Imágenes | build local | ECR con escaneo y firma | No | `Dockerfile`, `infra/sandbox/Dockerfile`, `infra/images.lock` | Origen confiable de imágenes; `images.lock` ya fija digests. |
| API FastAPI | `:8000` publicado en localhost | Deployment detrás de ALB interno, ruta `/api` | No | `src/basecards/api/*` | Mismo contrato HTTP y JWT. |
| Portal Streamlit | `:8501` | Deployment detrás del ALB, ruta `/` | No | `src/basecards/portal/`, `dashboard/` | Solo cambian `PORTAL_API_URL`, `OIDC_REDIRECT_URI` y `OIDC_METADATA_URL`. |
| Identidad | Keycloak con usuarios locales | Keycloak en EKS, base en RDS, **federado** con el directorio corporativo | No (configuración) | `infra/keycloak/realm-basecards.json` | Los roles del realm (`analista`, `dueno_datos`, `lider_riesgo`, `admin`, `auditor`) se mapean desde grupos del directorio; el JWT que valida la API no cambia. Cognito obligaría a migrar el realm y los mapeos. |
| PostgreSQL | contenedor `pgvector/pgvector:0.8.7-pg17` | RDS for PostgreSQL 17 Multi-AZ, cifrado con CMK, extensión `vector` | No | `infra/postgres/init.sql` (se ejecuta como migración inicial), `.env` (`APP_DB_URL`, `AGENT_DB_URL`) | RDS soporta pgvector; se conservan los roles `bc_app`, `bc_agente`, `bc_auditor` y los triggers que impiden mutar `auditoria`. |
| Redis | contenedor `redis:8.10.3` | ElastiCache (Valkey), TLS y AUTH, réplica en otra AZ | No | `.env` (`REDIS_URL` con `rediss://`) | Mismo protocolo; el stream `basecards:eventos` y el semáforo funcionan igual. |
| Parquet, predicciones, bundle | carpeta `data/` y `artefactos/modelos` | EFS montado en `/app/data` y `/app/artefactos` | No | `config/predicciones.yaml`, `src/basecards/ingesta/corte.py`, `src/basecards/modelo/puntuar.py` | DuckDB y PyArrow leen archivos locales; EFS es POSIX y compartido entre pods. |
| Skills y archivos E6 | `skills/`, `artefactos/presentaciones` | EFS en `/app/skills` y `/app/artefactos/presentaciones` | No | `src/basecards/herramientas/skills.py`, `src/basecards/presentaciones/servicio.py` | Usan `rename` y `os.replace` atómicos, que S3 (y Mountpoint for S3) no soporta. |
| CSV de entrada | archivo local | S3 `landing/` (SSE-KMS); el Job de ingesta lo lee montado en solo lectura | No | `.env` (`CORTE_CSV`) | Punto de entrega auditable para el extractor del banco. |
| MLflow | `sqlite:///mlflow.db`, `mlartifacts/` | servidor MLflow en EKS, backend en RDS, artefactos en S3 | No | `.env` (`MLFLOW_TRACKING_URI`), `src/basecards/modelo/registro.py` | `registro.py` ya lee `MLFLOW_TRACKING_URI`. |
| Tickets E4 | SQLite | Fase 1: SQLite en EFS con una sola réplica de escritura. Fase 2: tabla en RDS | Fase 2 sí | `src/basecards/soporte/tickets.py`, `dashboard/paginas/tickets.py` | SQLite sobre NFS no tolera escritores concurrentes; la tabla en Postgres ya es una evolución prevista (PostgreSQL/RLS). |
| Sandbox | `docker run --network none` | Pod efímero con NetworkPolicy *deny-all* | Sí, pequeño | `src/basecards/herramientas/conversion.py` | Dentro de EKS no hay Docker; se crea un Pod (o Job) con la misma imagen. Es el único cambio funcional fuera del LLM. |
| LLM de chat | Ollama, `ChatOllama` | vLLM (GPU, `us-east-1`) por API de OpenAI; Bedrock como alternativa | Sí, pequeño | `src/basecards/plataforma/llm.py`, `config.py`, `pyproject.toml`, `.env` | Ver secciones 6 y 7. |
| Embeddings | Ollama `qwen3-embedding:0.6b` (1,024 dim.) | vLLM con el mismo modelo (`Qwen/Qwen3-Embedding-0.6B`) | Sí, mismo cambio | `llm.py`, `infra/postgres/init.sql` (`vector(1024)`) | Conservar el modelo evita reindexar `documentos_chunks`. |
| Secretos | `.env` | Secrets Manager + Secrets Store CSI driver; identidad de pod (EKS Pod Identity) | No | `.env.example` (documenta las claves) | Rotación y auditoría de acceso; nada de contraseñas en imágenes. |
| Logs y métricas | structlog a stdout | Fluent Bit → CloudWatch Logs; Container Insights; OpenTelemetry | No | `src/basecards/plataforma/*` | structlog ya emite JSON. |
| Auditoría | tabla con cadena SHA-256, exportación JSONL | igual, más exportación diaria a S3 con Object Lock (modo *compliance*) y CloudTrail | No | `src/basecards/plataforma/auditoria.py` | Retención inmutable exigible en un banco. |

## 5. Flujos de datos y contratos

### 5.1 Tabla de flujos (numeración de las vistas detalladas)

| # | Origen → destino | Qué viaja | Protocolo y formato | Contrato | Cifrado e identidad |
|---|---|---|---|---|---|
| 1 | Navegador → Direct Connect → TGW → WAF → ALB | peticiones del usuario | HTTPS | — | TLS 1.2+ con certificado de ACM Private CA; WAF con reglas administradas |
| 2 | ALB → `dashboard` | UI de Streamlit | HTTP/WebSocket | rutas de `dashboard/paginas/*` | red privada; cookie firmada con `STREAMLIT_COOKIE_SECRET` |
| 3 | ALB → `keycloak` | login OIDC | HTTPS | realm `basecards`, cliente `OIDC_CLIENT_ID` | TLS; secreto del cliente en Secrets Manager |
| 4 | `keycloak` ↔ directorio corporativo | federación de usuarios y grupos | SAML 2.0 u OIDC (o LDAPS) | mapeo grupo → rol del realm | TLS por Direct Connect |
| 5 | `dashboard` → `api` | llamadas REST | HTTP JSON con `Authorization: Bearer <JWT>` | `POST /copiloto/preguntar` (`Pregunta`: `pregunta` ≤ 2,000 caracteres, `session_id`, `thread_id`); `POST /presentaciones` (`SolicitudPresentacion`: `skill`, `cohorte`, `corte`, `mob_min`, `mob_max`, `redaccion`); `POST /score-cohorte` (`SolicitudScore` → `RespuestaScore`); `POST /aprobaciones/{id}`; `POST /presentaciones/{id}/decision` | JWT RS256 validado contra el JWKS de Keycloak; `RunContext` desde los claims |
| 6 | extractor del banco → S3 `landing/` | CSV mensual del cubo (~1 M filas, 22 columnas) | HTTPS `PutObject` por endpoint de S3 vía Direct Connect | nombre `landing/base_cards_{AAAAMM}.csv`, separador y codificación de `CSV_SEPARADOR` y `CSV_CODIFICACION`; encabezados de negocio o `dummiN` (`config/mapeo_columnas.yaml`) | SSE-KMS con la CMK `datos`; política de bucket que solo acepta el rol del extractor y exige `aws:SecureTransport` |
| 7 | S3 → Job `ingesta` | el mismo CSV | lectura de archivo (montaje de solo lectura) | `cargar_csv` | rol del Job con solo `s3:GetObject` sobre `landing/` |
| 8 | `ingesta` → EFS | Parquet tipado y manifiesto | archivo POSIX | `data/cortes/{corte}/base_cards.parquet` (zstd) + `manifest.json` (`corte`, `parquet.sha256`, `filas`, `columnas`, `tipos`, `cohortes`, `vintage`, `mob`, `validacion` con dictamen y hallazgos) + `hallazgos_e1.json` | EFS cifrado en reposo (CMK) y en tránsito (TLS del CSI driver); punto de acceso EFS por aplicación |
| 9 | `mpdc` → EFS | predicciones y ranking | archivo POSIX | `data/predicciones/{corte}/predicciones.parquet` con las columnas de `config/predicciones.yaml` (`columnas_requeridas`: llave de cohorte, `MOB`, `indicador`, `q05`, `q50`, `q95`, `observado`, `desviacion`, `fuera_de_intervalo`, `enraccts`, `nclamts`, `driver_1..3`, `modelo_nombre`, `modelo_version`), `ranking_estrategias.parquet`, `evento_predicciones_listas.json` | igual que 8 |
| 10 | `mpdc` → RDS | copia de predicciones | PostgreSQL (psycopg 3) | tabla `predicciones_cohorte` y vista `ranking_estrategias` (`src/basecards/modelo/persistencia.py`) | TLS obligatorio (`rds.force_ssl=1`); usuario `bc_app` |
| 11 | `mpdc` → ElastiCache | evento `predicciones_listas` | Redis `XADD` | stream `basecards:eventos`, campos `corte_id`, `version_modelo` | TLS + AUTH |
| 12 | `mpdc` → MLflow → S3 | parámetros, métricas, alias `champion`, bundle | REST de MLflow; S3 para artefactos | experimento MPDC; bundle `artefactos/modelos/mpdc/v{N}/` con SHA-256 por archivo | TLS; rol con escritura solo en `mlflow/` |
| 13 | `api` → ElastiCache | trabajo encolado | Redis | `thread_id` = `{user_id}:{session_id}:{agente}` (E6: `{user_id}:{trabajo_id}:presentaciones`) | TLS + AUTH |
| 14 | ElastiCache → `workers` | trabajo y turno del semáforo del LLM | Redis | prioridades de `semaforo.py` | TLS + AUTH |
| 15 | `workers` ↔ RDS | checkpoints, preferencias, aprobaciones, auditoría, vectores | PostgreSQL | `PostgresSaver` (esquema `agente`, usuario `bc_agente`), tablas `aprobaciones_pendientes`, `auditoria` (solo `INSERT`/`SELECT`), `documentos_chunks` con índice HNSW | TLS; credenciales rotadas por Secrets Manager |
| 16 | `workers` → EFS | lectura del corte y de predicciones | DuckDB sobre Parquet local | consulta cerrada que genera `metricas_calcular` desde `metrics.yaml` | montaje de solo lectura para los workers de análisis |
| 17 | `workers` → EFS | borradores, gráficas, PPTX/DOCX, `trabajo.json`, skills | archivo POSIX con escritura atómica | `artefactos/presentaciones/{user_id}/{trabajo_id}/`, `skills/borradores/{user_id}/<nombre>-<versión>/`, `skills/aprobadas/` | punto de acceso EFS con UID fijo |
| 18 | `workers` → `sandbox` | archivo a convertir y miniaturas | Pod efímero con el workspace montado | `documento_convertir`, `documento_miniaturas` | NetworkPolicy sin egreso; límites de CPU, memoria y tiempo |
| 19–20 | `workers` → TGW → peering → VPC de inferencia | prompt acotado y respuesta | HTTPS `POST /v1/chat/completions` (API de OpenAI) | `model`, `messages`, `temperature`, `seed`, `max_tokens`, `response_format` con JSON Schema cuando el nodo exige salida estructurada; respuesta con `usage` para `leer_tokens` | TLS interno; token de servicio del gateway de vLLM o rol IAM para Bedrock |
| 21 | `workers` → vLLM de embeddings | texto de incidentes y documentos | HTTPS `POST /v1/embeddings` | 1,024 dimensiones (`EMBED_DIM`), iguales a `vector(1024)` | igual que 19 |
| B | VPC de inferencia → Bedrock (opción B) | prompt y respuesta | HTTPS por PrivateLink a `bedrock-mantle` | mismo contrato que 19 | política de endpoint que limita modelos (`openai.gpt-oss-120b`) y cuentas |
| 22 | todos los pods → CloudWatch | logs JSON de structlog, métricas | Fluent Bit / OTel por endpoint de Logs | campos `run_id`, `user_id`, `agente`, `herramienta` | grupos de logs cifrados con CMK |
| 23 | Secrets Manager → pods | credenciales de BD, Redis, OIDC, cookie | Secrets Store CSI driver | claves de `.env.example` | EKS Pod Identity, un rol por servicio |

### 5.2 Contratos que no cambian

- **`predicciones_cohorte`** (E2 → E3, copiloto, E6, tableros): `config/predicciones.yaml`, sin cambios.
- **Skills**: carpetas con `SKILL.md`, `schema.json`, `metrics.yaml`, `charts.yaml`, `metadata.json`, sin cambios; la promoción a `aprobadas/` sigue haciendo commit y etiqueta en un repositorio git, que en producción es el GitLab o GitHub Enterprise interno del banco.
- **JWT y `RunContext`**: mismos claims y roles.
- **Auditoría**: misma cadena SHA-256; S3 Object Lock agrega inmutabilidad, no cambia el formato JSONL.

## 6. Cambios mínimos de código y configuración

Ninguno de estos cambios se hace en esta rama; se listan para estimar el esfuerzo.

1. **Cliente LLM (`src/basecards/plataforma/llm.py`).** Hoy `crear_chat_model` siempre construye `ChatOllama`, aunque `config.py` ya mapea el perfil L a `"vllm"`. El cambio es ramificar por `settings.llm_provider`:
   - `ollama` → lo actual, sin cambios, para los perfiles S y M de desarrollo.
   - `openai` (vLLM o Bedrock) → `ChatOpenAI(base_url=LLM_BASE_URL, model=..., temperature=TEMPERATURA, seed=..., max_tokens=...)` y, para salida estructurada, `response_format={"type": "json_schema", ...}` en lugar de `format=`. Embeddings con `OpenAIEmbeddings(base_url=..., model=..., check_embedding_ctx_length=False)`.
   - `ChatConSemaforo` hereda hoy de `ChatOllama`; se crea la variante equivalente sobre `ChatOpenAI` para conservar el semáforo de prioridades.
   - `num_ctx` y `keep_alive` dejan de enviarse por llamada: en vLLM la ventana se fija al arrancar el servidor (`--max-model-len`) y el modelo no se descarga. `verificar_contexto` consulta `GET /v1/models`, que en vLLM devuelve `max_model_len`, y sigue bloqueando si es menor que `LLM_NUM_CTX`.
   - `leer_tokens` no cambia: LangChain llena `usage_metadata` en ambos clientes.
2. **Destino permitido (`_host_es_local`).** Hoy acepta IP privadas y una lista fija de nombres (`ollama`, `localhost`, `host.docker.internal`). Se agrega `LLM_HOSTS_PERMITIDOS` (por ejemplo `llm.basecards.internal`, `bedrock-mantle.us-east-1.api.aws`) y, para un nombre de la lista, se resuelve el DNS y se exige que la IP sea privada. Así RNF-03 se mantiene: el nombre de Bedrock solo resuelve a IP privadas cuando la consulta pasa por el endpoint de PrivateLink.
3. **Dependencia nueva.** `langchain-openai` fijado en `pyproject.toml`.
4. **Variables nuevas** en `.env.example`: `LLM_PROVIDER=openai`, `LLM_BASE_URL`, `LLM_API_KEY` (desde Secrets Manager), `LLM_HOSTS_PERMITIDOS`; `LLM_MODEL_MAIN` y `EMBED_MODEL` pasan a nombres de Hugging Face (vLLM) o IDs de Bedrock (`openai.gpt-oss-120b`).
5. **Sandbox (`src/basecards/herramientas/conversion.py`).** Un `SandboxRunner` para Kubernetes que crea un Pod efímero con la imagen del sandbox en lugar de `docker run --network none`. Las garantías se conservan con NetworkPolicy y `securityContext`.
6. **Infraestructura como código (nuevo).** `infra/helm/basecards/` (chart con los Deployments, Jobs, NetworkPolicies, volúmenes EFS y secretos) e `infra/terraform/` (VPC, endpoints, EKS, RDS, ElastiCache, EFS, S3, KMS, WAF, TGW). Es la mayor parte del trabajo, pero no toca el paquete `basecards`.
7. **Tickets (fase 2).** Mover la bandeja de SQLite a una tabla en RDS detrás del mismo contrato `TicketBackend`.

**Validación obligatoria al cambiar de servidor de LLM.** vLLM con el mismo checkpoint no produce exactamente los mismos tokens que Ollama (cuantización GGUF frente a FP8, otro muestreador). Antes de producción se corren las suites de `evals/` y `make demo` con el nuevo proveedor, y se comparan la tasa de cifras literales rechazadas, los reintentos de esquema y las discrepancias de `documento_verificar_cifras`.

## 7. Por qué vLLM en lugar de Ollama en producción

Ollama sigue siendo la opción correcta para desarrollo (perfiles S y M): instala en un comando, corre modelos GGUF en una laptop o en una GPU de consumo, y el equipo ya lo usa con el LLM del Tec por VPN. El ADR-02 ya establece "Ollama en MVP, vLLM en producción"; esta sección explica por qué.

| Criterio | Ollama | vLLM | Por qué importa en Base Cards |
|---|---|---|---|
| Concurrencia | Número fijo de ranuras por modelo (`OLLAMA_NUM_PARALLEL=4` en el Compose) y memoria de contexto reservada por ranura. | *Continuous batching*: el lote se recompone en cada paso de decodificación; PagedAttention reparte la caché KV en bloques y la libera al terminar cada petición. | E6 lanza un `Send` por sección y el copiloto hace varios pasos ReAct por pregunta; con decenas de analistas, las ranuras fijas forman cola. |
| Caché de prefijos | Limitada. | *Prefix caching* automático: reutiliza la caché KV de prefijos repetidos. | Los prompts de sistema, las reglas y el contexto de la skill se repiten en cada sección y cada paso; se ahorra cómputo de prellenado. |
| Salida estructurada | `format` con JSON Schema. | `response_format` con JSON Schema y decodificación guiada (gramática), que garantiza JSON válido. | El cierre de los grafos valida esquema con hasta dos reintentos; con decodificación guiada esos reintentos casi desaparecen. |
| API | API propia (`/api/chat`) más una capa compatible con OpenAI. | Servidor compatible con OpenAI como interfaz principal (`/v1/chat/completions`, `/v1/embeddings`, `/v1/models`). | Es la misma API de Bedrock `bedrock-mantle`: un solo cliente sirve para vLLM y para Bedrock. |
| Formatos y cuantización | GGUF (llama.cpp). | Safetensors de Hugging Face, FP8, AWQ, GPTQ, MXFP4; paralelismo tensorial entre varias GPU. | `gpt-oss-120b` se publica en MXFP4 y cabe en una GPU de 96 GB; los modelos se fijan por revisión y hash del repositorio. |
| Operación en Kubernetes | Pensado para un nodo. | Métricas Prometheus (`/metrics`: tiempo al primer token, cola, uso de caché KV), *health checks* y escalado con KEDA/HPA. | Permite alertas y escalado por cola real, y acompaña el SLO de la plataforma. |
| Ventana de contexto | `num_ctx` por petición; si no se envía, asigna 4,096 tokens (por eso `llm.py` lo exige). | Ventana fija al arrancar (`--max-model-len`). | Desaparece una clase de error: no hay petición que llegue con ventana corta por omisión. |

Costo de la decisión: vLLM exige GPU y tarda minutos en cargar pesos; se mitiga con una caché de pesos en EBS o S3 y con al menos un nodo siempre encendido en horario hábil.

**Modelos en vLLM.** El modelo principal es el checkpoint de Hugging Face equivalente a `qwen3.8:27b`, en FP8 (unos 27 GB de pesos), en 1× NVIDIA L40S de 48 GB (`g6e.xlarge`), con `--max-model-len 32768`. El perfil L (`gpt-oss-120b`, unos 63 GB en MXFP4) va en 1× GPU de 96 GB (`g7e.2xlarge`). Los embeddings (`Qwen/Qwen3-Embedding-0.6B`) corren como segundo proceso de vLLM en la misma GPU con una fracción de memoria (`--gpu-memory-utilization`). La capacidad real se mide con `vllm bench serve` antes de fijar el número de nodos; el escenario alto de la sección 8 equivale en promedio a unos 1,060 tokens de entrada y 90 de salida por segundo en horario hábil, que dos L40S deberían cubrir con margen, pero esa cifra es una estimación, no una medición.

## 8. LLM: vLLM autoalojado o Amazon Bedrock

| Criterio | vLLM en EKS (`us-east-1`) | Bedrock (`us-east-1`, inferencia en región) |
|---|---|---|
| Dónde se procesa el prompt | GPU de la cuenta del banco, fuera de México | Servicio administrado de AWS, fuera de México; AWS no usa los prompts para entrenar ni los comparte con el proveedor del modelo |
| Mismo modelo que el MVP | Sí: los mismos pesos abiertos (Qwen, gpt-oss) | Parcial: `gpt-oss-120b` y Qwen3 32B/235B, no `qwen3.8:27b`; obliga a recalibrar con `evals/` |
| Control de versión | Total: pesos fijados por hash | AWS publica y retira versiones según su calendario |
| Costo fijo | Alto: se pagan GPU encendidas | Ninguno, salvo el endpoint PrivateLink |
| Operación | El equipo opera nodos GPU, imágenes y escalado | Sin operación de GPU |
| Cambio de código | El de la sección 6 | El mismo de la sección 6 (otro `LLM_BASE_URL` y otro `LLM_MODEL_MAIN`) |
| Coherencia con RNF-03 ("LLM 100% local") | Alta: el modelo corre en infraestructura del banco | Requiere reinterpretar RNF-03 como "sin salida a Internet y sin terceros fuera de AWS" |

**Recomendación.** Construir el cliente único de la sección 6 y desplegar primero con **Bedrock `gpt-oss-120b`** si Cumplimiento acepta el procesamiento por un servicio administrado de AWS fuera de México: cuesta menos de 1/10 que mantener GPU y elimina la operación de nodos GPU en la etapa en que el volumen es bajo. Si la política exige que el modelo corra en infraestructura propia (lectura estricta de RNF-03), desplegar **vLLM** con el diseño de la sección 7. En ambos casos el resto de la arquitectura es idéntico. Cuando AWS ofrezca GPU en `mx-central-1`, vLLM puede moverse al mismo clúster en México y desaparece el tráfico entre regiones.

## 9. Estimación de costos de producción

### 9.1 Método y fuentes

- **Fuente:** AWS Price List API pública, archivos `index.json` por servicio y región, publicaciones del **01/12/2026** (por ejemplo `https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/mx-central-1/index.json`). Los precios unitarios de cada tabla se tomaron de esos archivos, que AWS publica sin necesidad de cuenta.
- **Moneda y modalidad:** USD, On-Demand, sin IVA, 730 horas por mes, sin Savings Plans, instancias reservadas ni descuentos empresariales (EDP), que en la práctica bajan el cómputo de forma importante.
- **No incluido:** el puerto de Direct Connect (el banco suele tenerlo), el plan de soporte de AWS, Security Hub y AWS Config, la Private CA de ACM, transferencia fuera de AWS (no hay) y personal.

### 9.2 Plataforma base en `mx-central-1`

| Servicio | Dimensionamiento | Precio unitario (01/12/2026) | USD/mes |
|---|---|---|---:|
| Amazon EKS | 1 clúster | 0.10/h | 73.00 |
| EC2 nodos de aplicación | 3× m7i.2xlarge | 0.42336/h | 927.16 |
| EBS gp3 de nodos | 3× 100 GB | 0.084/GB-mes | 25.20 |
| RDS PostgreSQL 17 + pgvector | db.r7g.large Multi-AZ + 200 GB gp3 | 0.502/h; 0.242/GB-mes | 414.86 |
| ElastiCache (Valkey) | 2× cache.t4g.medium | 0.0546/h | 79.72 |
| EFS | 100 GB Standard + 400 GB IA | 0.315 y 0.02625/GB-mes | 42.00 |
| S3 | 500 GB + solicitudes | 0.02415/GB-mes | 17.08 |
| ALB interno | 1 ALB + 2 LCU | 0.023625/h; 0.0084/LCU-h | 29.51 |
| AWS WAF | 1 web ACL, 10 reglas, 2 M solicitudes | 5/mes; 1/regla; 0.60/M | 16.20 |
| VPC interface endpoints | 7 endpoints × 3 AZ | 0.0105/h | 160.97 |
| Transit Gateway | 2 attachments | 0.055/h | 80.30 |
| AWS KMS | 6 CMK + 1 M solicitudes | 1/llave; 0.03/10 k | 9.00 |
| Secrets Manager | 15 secretos | 0.40/secreto | 6.00 |
| CloudWatch | 60 GB de logs, 12 meses, 150 métricas | 0.50/GB; 0.03/GB-mes; 0.30/métrica | 85.80 |
| GuardDuty | 24 vCPU de EKS + 2 M eventos | 1.575/vCPU-mes | 46.20 |
| CloudTrail | 2 M eventos de datos | 0.000001/evento | 2.00 |
| ECR | 30 GB | 0.10/GB-mes | 3.00 |
| **Total plataforma** | | | **2,017.98** |

### 9.3 Supuestos de consumo del LLM

Por usuario y mes de 21 días hábiles, con los topes reales del código (`MAX_PASOS_REACT = 8`, reintento de redacción, `LLM_NUM_CTX` de 32,768):

- **Copiloto:** 8 preguntas al día × 5 llamadas (triage, 3 pasos ReAct, reporte) × 6,000 tokens de entrada y 500 de salida.
- **E6:** 6 archivos al mes × 7 secciones × 1.3 por reintentos × 5,000 de entrada y 700 de salida.
- **Diagnóstico E3:** fijo por corte, 60 tickets × 6 pasos × 8,000 de entrada y 600 de salida.

| Escenario | Millones de tokens de entrada/mes | Millones de tokens de salida/mes |
|---|---:|---:|
| Bajo (10 usuarios) | 56.0 | 4.8 |
| Medio (30 usuarios) | 162.3 | 14.0 |
| Alto (150 usuarios) | 799.8 | 68.9 |

### 9.4 Precios del LLM usados

| Opción | Precio (01/12/2026, `us-east-1`) |
|---|---|
| g6e.xlarge (1× L40S 48 GB) | USD 1.861/h |
| g7e.2xlarge (1 GPU de 96 GB) | USD 3.36312/h |
| p5.4xlarge (1× H100 80 GB), referencia | USD 6.88/h |
| Bedrock `gpt-oss-120b` | USD 0.15 entrada / 0.60 salida por millón |
| Bedrock Qwen3 32B | USD 0.15 / 0.60 por millón |
| Bedrock Qwen3 235B A22B | USD 0.22 / 0.88 por millón |
| Bedrock Claude Haiku 5.5 (regional) | USD 0.11 / 0.55 por millón |
| Bedrock Claude Sonnet 5.5 (regional) | USD 2.20 / 11.00 por millón |
| Titan Text Embeddings V2 | USD 0.02 por millón |

### 9.5 Costo mensual del LLM (incluye red entre regiones y endpoints)

| Opción | Bajo | Medio | Alto |
|---|---:|---:|---:|
| vLLM perfil M, 1× g6e.xlarge 24/7 (sin redundancia) | 1,632 | 1,632 | 1,632 |
| vLLM perfil M, 2× g6e.xlarge 24/7 (alta disponibilidad) | 2,991 | 2,991 | 2,991 |
| vLLM perfil M, 2× g6e.xlarge 12 h × 22 días (escalado programado) | 1,256 | 1,256 | 1,256 |
| vLLM perfil L, 2× g7e.2xlarge 24/7 | 5,184 | 5,184 | 5,184 |
| Bedrock `gpt-oss-120b` | 62 | 84 | 213 |
| Bedrock Qwen3 32B | 62 | 84 | 213 |
| Bedrock Qwen3 235B A22B | 68 | 99 | 288 |
| Bedrock Claude Haiku 5.5 | 60 | 77 | 177 |
| Bedrock Claude Sonnet 5.5 | 227 | 562 | 2,569 |

Las filas de vLLM incluyen el clúster EKS de inferencia, dos nodos de sistema `m7i.large`, el attachment de Transit Gateway y la caché de pesos; las de Bedrock incluyen el endpoint PrivateLink en 2 AZ y el attachment.

### 9.6 Total mensual por escenario (plataforma + LLM)

| Escenario | Con vLLM HA (2× L40S 24/7) | Con vLLM en horario hábil | Con Bedrock `gpt-oss-120b` |
|---|---:|---:|---:|
| Bajo | 5,009 | 3,274 | 2,080 |
| Medio | 5,009 | 3,274 | 2,102 |
| Alto | 5,009 | 3,274 | 2,231 |

**Lectura.** El costo del LLM en vLLM es fijo y en Bedrock es proporcional al uso. Con la mezcla de tokens medida (12 de entrada por 1 de salida), Bedrock `gpt-oss-120b` cuesta 0.186 USD por millón de tokens, y vLLM en alta disponibilidad solo se vuelve más barato a partir de unos **15.8 mil millones de tokens al mes**. La plataforma base es la mayor parte del costo con Bedrock; dentro de ella, los nodos de EKS (USD 927) y RDS Multi-AZ (USD 415) son los rubros mayores y los primeros candidatos a Savings Plans o instancias reservadas.

## 10. Controles de seguridad para un banco

- **Red:** sin Internet Gateway ni NAT; Security Groups por servicio; NetworkPolicies en EKS (por defecto *deny*); el endpoint de la API de EKS solo privado.
- **Cifrado:** CMK de KMS por dominio (`datos` para S3 y EFS, `bd` para RDS y sus snapshots, `logs`, `secretos`, `eks` para los Secrets de Kubernetes), rotación anual automática; TLS en todos los saltos, incluido el de RDS (`rds.force_ssl=1`) y el de ElastiCache.
- **Identidad de cargas:** EKS Pod Identity, un rol IAM por servicio con mínimo privilegio (por ejemplo, el Job de ingesta solo lee `landing/`; los workers no pueden escribir en S3).
- **Identidad de personas:** federación con el directorio corporativo en Keycloak; MFA desde el IdP; acceso a la consola de AWS solo por IAM Identity Center.
- **Datos:** S3 con *Block Public Access*, versionado y Object Lock para `auditoria/`; respaldos automáticos de RDS con retención de 35 días y copia a otra región si la política de continuidad lo pide.
- **Detección:** GuardDuty (incluida la protección de runtime de EKS), CloudTrail de organización hacia la cuenta de logs, Security Hub con el estándar de AWS Foundational Security Best Practices; los eventos se envían al SIEM del banco (capacidad que el sistema ya tiene planeada).
- **Cadena de suministro:** imágenes en ECR con escaneo y firma, `infra/images.lock` con digests; admisión en EKS que rechaza imágenes sin firma.
- **LLM:** política del endpoint de Bedrock limitada a los modelos aprobados, o gateway de vLLM con token de servicio; el control de RNF-03 en `_host_es_local` sigue activo en el código.

## 11. Plan por fases y pendientes

1. **Fase 0, decisión:** Cumplimiento valida el procesamiento del LLM fuera de México y elige vLLM o Bedrock (sección 8).
2. **Fase 1, plataforma:** Terraform de red, EKS, RDS, ElastiCache, EFS, S3, KMS; chart de Helm; migración de `init.sql`; Keycloak federado. Tickets en SQLite sobre EFS con una réplica.
3. **Fase 2, LLM:** cambio de `llm.py`, despliegue de vLLM o del endpoint de Bedrock, corrida de `evals/` y `make demo` con cero discrepancias de cifras.
4. **Fase 3, endurecimiento:** tickets en RDS, exportación de auditoría a S3 con Object Lock, envío al SIEM, ingesta disparada por evento de S3.

Pendientes que esta propuesta no resuelve: el dimensionamiento final de GPU (requiere `vllm bench serve` con prompts reales), la política de continuidad (RTO/RPO) que decide si hace falta una segunda región para la aplicación, y la aprobación regulatoria.

## 12. Fuentes

- AWS Price List API, índice de ofertas y archivos regionales de EC2, RDS, ElastiCache, EKS, EFS, S3, VPC, ELB, WAF, KMS, Secrets Manager, CloudWatch, GuardDuty, CloudTrail, ECR, Data Transfer, Bedrock y Bedrock Foundation Models; publicaciones del 01/12/2026. Índice: `https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json`.
- Amazon Bedrock, Chat Completions en `bedrock-mantle`: <https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions-mantle.html>.
- Amazon Bedrock, endpoints soportados: <https://docs.aws.amazon.com/bedrock/latest/userguide/endpoints.html>.
- Anuncio de PrivateLink para los endpoints compatibles con OpenAI (12/02/2026): <https://aws.amazon.com/about-aws/whats-new/2026/02/amazon-bedrock-expands-aws-privatelink-support-openai-api-endpoints>.
- Los diagramas de AWS se dibujaron con la librería `diagrams` y los íconos oficiales de AWS Architecture Icons, la misma que usaba el AWS Diagram MCP server (obsoleto): <https://pypi.org/project/awslabs.aws-diagram-mcp-server/>; blog de AWS sobre diagramas con Amazon Q CLI y MCP: <https://aws.amazon.com/blogs/machine-learning/build-aws-architecture-diagrams-using-amazon-q-cli-and-mcp>.
- vLLM, arquitectura (PagedAttention, continuous batching, salida estructurada, caché de prefijos): <https://vllm.ai/blog/anatomy-of-vllm>.
- Código del repositorio: `docker-compose.yml`, `.env.example`, `infra/postgres/init.sql`, `src/basecards/plataforma/llm.py`, `src/basecards/plataforma/config.py`, `src/basecards/ingesta/corte.py`, `src/basecards/modelo/puntuar.py`, `src/basecards/modelo/persistencia.py`, `src/basecards/api/rutas_*.py`, `config/predicciones.yaml`.
