# Plataforma de IA para Data Science (ciencia de datos) — Cubo Base Cards (Banamex)

Plataforma integral de IA (inteligencia artificial) local para el análisis, diagnóstico de calidad, pronóstico de riesgo crediticio y generación automática de presentaciones ejecutivas sobre el cubo agregado **Base Cards** de Banamex.

- **Diseño sin fuga de datos:** Opera 100% en infraestructura local mediante modelos de lenguaje de pesos abiertos (Ollama / vLLM). Ningún dato sale del perímetro.
- **Documentación oficial:**
  - [PRD_agentes.md](docs/PRD_agentes.md): Requisitos de producto, reglas de negocio y arquitectura funcional.
  - [Manual_Tecnico_Plataforma_BaseCards.md](docs/Manual_Tecnico_Plataforma_BaseCards.md): Manual técnico de arquitectura, despliegue y referencia operativa.
  - [ARQUITECTURA_SISTEMA.md](docs/ARQUITECTURA_SISTEMA.md): mapa de componentes, rutas, módulos y estado de la implementación local.
  - [E1_E2_Ingesta_y_MPDC.md](docs/E1_E2_Ingesta_y_MPDC.md): ingesta del corte, modelo MPDC, scoring y API `/score-cohorte` (cómo correrlos y contratos de salida).

---

## Estado actual de la implementación

El repositorio combina capacidades implementadas y capacidades objetivo. En el estado actual:

- **E4 Tickets:** página Streamlit con hallazgos K-01, generación bajo demanda, feedback, cierre y dictamen. La bandeja usa SQLite local configurable con `BANDEJA_TICKETS`; Postgres/RLS (control de acceso por fila), notificaciones y conectores MCP/REST quedan pendientes.
- **E6 Presentaciones:** portal y API para skills, corte/cohorte/MOB, redacción de plantilla o LLM, PPTX, PDF, miniaturas y deck de ejemplo. Las aprobaciones de skill y publicación son propias de E6. El `PostgresSaver` es opcional mediante `AGENT_DB_URL`; en local se usa `InMemorySaver`.
- **API:** la comprobación pública es `http://localhost:8000/health`. La raíz `/` no está definida y puede devolver `404` aunque la API esté funcionando.
- **Auditoría y aprobaciones:** E6 conserva `BitacoraJSONL` para idempotencia y comentarios completos, y replica decisiones nuevas a la auditoría común. La cola genérica `/aprobaciones/{id}` está separada de E6.

Las rutas principales de la API son `/health`, `/salud`, `/modelo`, `/ranking-estrategias`, `/cohortes`, `/score-cohorte`, `/copiloto/preguntar`, `/presentaciones/*` y `/aprobaciones/{id}`. Las rutas `/v1`, jobs, SSE (eventos enviados por el servidor) y upload de paquetes no forman parte del contrato actual.

**Siglas usadas en este README.** IA significa inteligencia artificial; LLM, *Large language model* (modelo de lenguaje grande); API, *Application programming interface* (interfaz de programación de aplicaciones); MPDC, Modelo de Pronóstico de Desempeño por Cohorte; E4 y E6, las etapas de tickets y generación de archivos.

---

## Dos modos de ejecución: ¿Despliegue o Desarrollo?

| Modo | ¿Para quién es? | ¿Cómo se ejecuta? |
|---|---|---|
| **1. Despliegue Completo (Implementación local / Evaluación)** | Quien desea levantar API, portal Streamlit, PostgreSQL, Redis, Keycloak y Ollama con Docker Compose; MPDC y workers se habilitan mediante perfiles cuando están disponibles. | **100% Docker Compose.** No se instala nada en el host. |
| **2. Entorno de Desarrollo Local** | Desarrolladores del equipo o nuevos colaboradores que van a programar módulos, agentes en LangGraph, skills o correr pruebas unitarias (`pytest`). | **Entorno virtual `.venv` local.** Permite iterar y depurar en segundos sin esperar builds de Docker. |

---

## Modo 1: Despliegue Rápido de la Plataforma (Docker)

Para replicar y levantar la plataforma completa en una máquina con Docker y Docker Compose:

```powershell
# 1. Clonar el repositorio
git clone <url-del-repositorio>
cd Agentes_IA_avanzada

# 2. Configurar variables de entorno
Copy-Item .env.example .env

# 3. Descargar modelos y levantar los servicios
make modelos
make up
# En PowerShell, también puedes levantar solo la API y sus dependencias:
docker compose up -d --wait api

# 4. Inicializar Keycloak y la memoria documental
make init

# 5. Comprobar la API y abrir el portal
Invoke-WebRequest -UseBasicParsing http://localhost:8000/health
docker compose up -d dashboard
```

La API se comprueba en `http://localhost:8000/health`; la documentación interactiva está en `http://localhost:8000/docs`. El portal está en `http://localhost:8501`. Un `404` en `http://localhost:8000/` es normal porque la API no define una ruta raíz.

---

## Modo 2: Guía de Desarrollo Local (Equipo y Colaboradores)

Esta sección es para quienes van a desarrollar código en `src/`, construir subagentes o agregar skills.

### Requisitos previos
- **Python 3.13** instalado en tu sistema operativo.
- **Git**.
- *(Opcional pero recomendado)* `uv` para gestión ultra rápida de paquetes.

---

### Paso a paso: Inicialización del entorno `.venv`

El entorno virtual se crea siempre en la **raíz del proyecto** (nunca dentro de `src/`).

#### En Windows (PowerShell):
```powershell
# 1. Posicionarse en la raíz del proyecto
cd Agentes_IA_avanzada

# 2. Crear el entorno virtual
python -m venv .venv

# 3. Activar el entorno
.venv\Scripts\Activate.ps1

# 4. Instalar dependencias base y registrar el paquete en modo editable
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

#### En Linux o macOS (Bash / Zsh):
```bash
# 1. Posicionarse en la raíz del proyecto
cd Agentes_IA_avanzada

# 2. Crear el entorno virtual
python3 -m venv .venv

# 3. Activar el entorno
source .venv/bin/activate

# 4. Instalar dependencias base y registrar el paquete en modo editable
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

#### Alternativa ultra rápida con `uv`:
Si tienes instalado [`uv`](https://docs.astral.sh/uv/):
```bash
uv venv --python 3.13
# Activar según tu OS (.venv\Scripts\Activate.ps1 o source .venv/bin/activate)
uv pip install -r requirements.txt
uv pip install -e .
```

> **¿Qué hace `pip install -e .`?**  
> Gracias a la configuración en `pyproject.toml`, instala la carpeta `src/basecards` en modo *editable*. Esto permite que desde cualquier archivo o test puedas hacer:
> ```python
> from basecards.presentaciones.grafo import loop_presentaciones
> from basecards.presentaciones.marcadores import formatear_marcador
> ```
> Cualquier cambio que hagas en tu código se refleja al instante sin reinstalar el paquete.

---

## Núcleo de analítica (E1/E2) en 4 comandos

Con el `.venv` activo y el CSV del corte a la mano:

```powershell
python -m basecards.ingesta --csv <ruta>\base_cards_sintetica.csv --corte 202609 --validar   # CSV → Parquet + dictamen E1
python -m basecards.modelo.entrenar --corte 202609     # champion MPDC; --rapido para iterar
python -m basecards.modelo.puntuar --corte 202609      # predicciones para E3, E5 y E6
uvicorn basecards.api.app:app --host 127.0.0.1 --port 8000   # API; /health y /docs
```

Para ejecutar el portal local contra una API ya levantada:

```powershell
$env:PORTAL_API_URL = "http://localhost:8000"
$env:PORTAL_SIN_LOGIN = "1"
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py
```

`data/`, `artefactos/` y `mlflow.db` no se versionan: cada máquina corre estos pasos con su CSV.
Detalle, contratos de salida y resultados con el corte 202609:
[docs/E1_E2_Ingesta_y_MPDC.md](docs/E1_E2_Ingesta_y_MPDC.md).

---

## Estructura del Código y Módulos

```
Agentes_IA_avanzada/
├── docs/                        # Documentación técnica y funcional
│   ├── PRD_agentes.md
│   ├── Manual_Tecnico_Plataforma_BaseCards.md
│   ├── ARQUITECTURA_SISTEMA.md
│   └── E1_E2_Ingesta_y_MPDC.md  # Ingesta, MPDC, scoring y API (Integrante 1)
│
├── pyproject.toml               # Configuración del paquete basecards y herramientas
├── requirements.txt             # Dependencias base con versiones fijadas
│
├── src/basecards/               # Paquete fuente principal
│   ├── ingesta/                 # [Integrante 1] CSV del corte → Parquet tipado + manifiesto (E1)
│   ├── modelo/                  # [Integrante 1] MPDC: features, entrenamiento, CQR, scoring (E2)
│   ├── api/                     # [Integrante 1] FastAPI: POST /score-cohorte, /ranking-estrategias
│   ├── soporte/                 # [Integrante 2] Validación determinista y tickets E4
│   ├── copiloto/                # [Integrante 4] Grafo de análisis y triage de preguntas
│   ├── agentes/presentaciones/  # [Integrante 3] StateGraph principal de E6
│   │   └── grafo.py             # Nodos, Send, interrupt y rutas del grafo
│   ├── presentaciones/          # Servicio, estado, bitácora y compatibilidad de imports
│   │   ├── servicio.py          # Trabajos E6, avance, archivos y decisiones
│   │   ├── estado.py            # Estado tipado del trabajo
│   │   └── bitacora.py          # JSONL hash-encadenado y réplica de auditoría
│   └── plataforma/              # [Integrante 4] Identidad, checkpoints, memoria y auditoría
│
├── skills/                      # Catálogo versionado de Agent Skills
│   ├── aprobadas/               # Skills oficiales disponibles en la implementación local
│   │   ├── seguimiento-cosechas/
│   │   └── rentabilidad/
│   └── borradores/              # Skills propuestas por el agente en revisión
│
└── tests/                       # Pruebas unitarias y de integración
    ├── presentaciones/          # Grafo, servicio, skills, bitácora y E6
    ├── api/                     # Rutas API, aprobaciones y persistencia
    ├── portal/                  # Portal, RBAC, E4 Tickets y E6 Documentos
    └── plataforma/              # Auditoría, memoria, cola y semáforo
```

---

## División de Responsabilidades del Equipo

| Integrante | Capacidad / Área | Responsabilidad Principal |
|---|---|---|
| **Integrante 1** | Núcleo de Analítica (E1, E2) | Features, entrenamiento MPDC (9 modelos LightGBM), scoring, API `/score-cohorte`. |
| **Integrante 2** | Agente de Soporte (E1, E3, E4) | Reglas R-, P-, N-, C-, detección de desvíos K-01, diagnóstico ReAct y bandeja SQLite de tickets en la implementación local. |
| **Integrante 3** | Creador de Presentaciones (E6) | Skills de negocio y formato, grafo LangGraph E6, servicio de trabajos, ensamblado Office y verificación de cifras. |
| **Integrante 4** | Copiloto y Plataforma (E0, E5, E7)| Infraestructura Docker, orquestador, LLM local, Keycloak, memoria y auditoría. |

---

## Lineamientos para Nuevas Aportaciones

1. **El LLM nunca calcula cifras ni decide permisos:**
   - Toda cifra proviene de consultas a DuckDB/Pandas o del modelo de ML.
   - En la generación de texto se usan marcadores como `{{m.tasa_ncl.202401.MOB12|pct2}}`.
   - Si el LLM escribe números literales, el validador de cifras los rechaza.

2. **Nuevas Skills:**
   - Deben crearse dentro de `skills/aprobadas/<nombre>/` con la estructura oficial: `SKILL.md`, `schema.json`, `metrics.yaml`, `charts.yaml`, `template.pptx` y `metadata.json`.
   - Las métricas deben definirse usando el DSL cerrado de `metrics.yaml` (nunca código Python arbitrario ni `eval`).

3. **Pruebas de Calidad:**
   Antes de hacer commit, verifica que el código cumpla con los estándares:
   ```powershell
   # Ruff sobre los archivos que se modificaron
   .\.venv\Scripts\python.exe -m ruff check <archivos-modificados>

   # Pruebas unitarias
   .\.venv\Scripts\python.exe -m pytest tests\ -q
   ```

   No ejecutes `ruff format .` sobre todo el repositorio: formatea solo los archivos que cambiaste.

---

## Contacto y Soporte

Proyecto desarrollado para la materia *Inteligencia Artificial Avanzada para la Ciencia de Datos (TC3009C.621)* con el socio formador **Banamex**.
Para dudas arquitectónicas o de negocio, consultar [docs/PRD_agentes.md](docs/PRD_agentes.md).
