# Portal de la plataforma (servicio `dashboard`, :8501)

El portal es la entrada del empleado a la plataforma (Manual §3.3–§3.5). Ahí se ven los
tableros, se conversa con los agentes y se atienden los tickets, las presentaciones y las
aprobaciones. Es una app de Streamlit con varias páginas: `dashboard/app.py` arma la navegación,
y cada página de `dashboard/paginas/` solo acomoda lo que calcula `src/basecards/`.

El portal no se conecta a la base principal (RNF-01): lee las salidas que cada etapa publica y
llama a la API con el token del usuario.

## Correrlo

En Docker, con Postgres, Keycloak y la API (`.env` copiado de `.env.example`):

```powershell
docker compose up -d --wait dashboard
```

Fuera de Docker, con Keycloak arriba en `localhost:8080` (lee las variables del `.env`):

```powershell
.\.venv\Scripts\python.exe -m basecards.portal
```

Solo en tu máquina, sin Keycloak (modo local: sin token y con dos personas de prueba que eliges en
**Ver como**, en la barra lateral: `local`, con todos los roles menos `lider_riesgo`, y `local-lider`,
que es `lider_riesgo`). Quien pide una skill nueva no puede aprobarla (S-09), por eso no hay un
solo usuario que haga todo: pide la skill como `local` y apruébala como `local-lider`:

```powershell
$env:PORTAL_SIN_LOGIN = "1"; .\.venv\Scripts\python.exe -m basecards.portal
```

Las tres abren en `http://localhost:8501`. Los tableros del MPDC siguen corriendo solos con
`streamlit run dashboard/paginas/mpdc_vintage.py` (o `mpdc_rentabilidad.py`).

| Variable | Para qué | Por defecto |
|---|---|---|
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | Cliente `basecards-portal` de Keycloak | `.env` |
| `OIDC_REDIRECT_URI` | Regreso del login; debe estar en el cliente del realm | `http://localhost:8501/oauth2callback` |
| `OIDC_METADATA_URL` | Dónde lee el portal la configuración de Keycloak | `{OIDC_ISSUER}/.well-known/openid-configuration` |
| `STREAMLIT_COOKIE_SECRET` | Firma la cookie de la sesión | `.env` |
| `PORTAL_SIN_LOGIN` | `1` abre el portal sin Keycloak (solo desarrollo) | vacío |
| `FECHA_CORTE` | Corte que se abre primero | el más reciente con ingesta |
| `DIR_CORTES` | Salidas de E1 (`{corte}/manifest.json`, `hallazgos_e1.json`, Parquet) | `data/cortes` |
| `DIR_PREDICCIONES` | Salidas de E2 (`{corte}/predicciones.parquet` y el evento) | `data/predicciones` |
| `MPDC_DIR_MODELOS` | Bundles del MPDC y `champion.json` | `artefactos/modelos/mpdc` |
| `PORTAL_API_URL` | API de la plataforma | `http://localhost:8000` |
| `BANDEJA_TICKETS` | SQLite de la bandeja E4 (Agente de Soporte). En Docker va en el volumen `tickets`, porque `data/` es de solo lectura | `data/tickets/bandeja.sqlite3` |
| `METRICAS_LLM` | Archivo JSONL con una línea por petición al LLM; la API lo escribe y Monitoreo lo lee. En Docker va en el volumen `metricas-llm`. `no` lo apaga | `artefactos/metricas/llm_llamadas.jsonl` |

## Login y roles

`python -m basecards.portal` arma la sección `[auth]` de `st.login` con las variables del `.env`
en un `secrets.toml` temporal (no se versiona ni se copia a mano) y corre
`streamlit run dashboard/app.py`. El empleado da clic en **Entrar**, Keycloak le pide usuario y
contraseña y regresa al portal. Los claims del ID token (`sub`, `name`, `roles` y `area`) dicen
quién es; el access token va como Bearer a cada llamada a la API, que lo vuelve a validar (RP-03).

En Compose, el navegador llega a Keycloak por `localhost:8080`, pero el contenedor del portal no.
Por eso `OIDC_METADATA_URL` apunta a `http://keycloak:8080`. Con `KC_HOSTNAME_BACKCHANNEL_DYNAMIC`,
Keycloak responde con las direcciones correctas para cada lado y el `iss` del token sigue siendo
`OIDC_ISSUER`, el que valida la API.

Cada usuario ve solo las páginas de sus roles (tabla RBAC del Manual §3.4, en
`basecards.portal.sesion.ACCESO`). Una página fuera de su rol no existe en su navegación:

| Página | analista, dueno_datos, lider_riesgo, admin | auditor | sin rol de la plataforma |
|---|---|---|---|
| Inicio e Ingesta | sí | sí | — |
| Tableros del MPDC | sí | — | — |
| Tickets (E4) | sí | — | — |
| Chat y copiloto (E5) | sí | — | — |
| Documentos (E6) | sí | — | — |
| Auditoría (E7) | analista, lider_riesgo y admin (no dueno_datos) | sí | — |
| Monitoreo del modelo de IA | solo lider_riesgo y admin | — | — |

Un usuario sin ningún rol de la plataforma (por ejemplo, una cuenta de servicio) ve "Sin acceso".

**La sesión dura una jornada.** El realm emite el access token por 8 horas, lo mismo que dura la
sesión de Keycloak (`accessTokenLifespan`, `ssoSessionIdleTimeout` y `ssoSessionMaxLifespan`),
porque `st.login` no lo renueva. Así una generación de documento no se queda sin sesión a la mitad.
Cuando el token vence, el portal muestra "Tu sesión terminó" con el botón **Entrar de nuevo**, que
cierra la sesión de Keycloak y regresa a la pantalla de login. **Salir** hace lo mismo: el cliente
permite `/oauth2callback` como regreso después de cerrar sesión (`post.logout.redirect.uris`).

### Pantallas de entrada

La entrada al portal (Entrar, "Tu sesión terminó" y el aviso de login sin configurar) y la página de
login de Keycloak tienen el mismo diseño, pensado para escritorio: una tarjeta blanca con un panel
azul a la izquierda (logo en blanco, mensaje y el símbolo de Banamex de marca de agua) y, a la
derecha, el nombre del portal, los campos con línea inferior y el botón rojo en píldora. En el
celular el panel se oculta y queda el formulario con el logo a color. La del portal está en `basecards.portal.tema.entrada`; la de Keycloak es el tema
`basecards` (`infra/keycloak/themes/basecards/login`), que el realm usa como `loginTheme` y Compose
monta en `/opt/keycloak/themes`. Ese tema hereda las plantillas de `keycloak`, cambia solo los
estilos y pone los textos en español (`defaultLocale` `es`). En modo desarrollo Keycloak no cachea
el tema: un cambio al CSS se ve al recargar la página.

### Usuarios de prueba

Keycloak aplica el realm `infra/keycloak/realm-basecards.json` **cada vez que arranca**
(`infra/keycloak/import-realm.sh`): ya arrancado, `kcadm` corre `partialImport` con OVERWRITE para
roles, usuarios y clientes, y `update` para los ajustes del realm. Así los roles y usuarios del JSON
son siempre los que hay en Keycloak, aunque el realm ya exista en Postgres. El realm no se borra:
conserva sus llaves de firma, y los tokens emitidos antes de un reinicio siguen valiendo (si se
regeneraran, **Salir** fallaría con "id_token_hint" inválido). Cada usuario lleva un `id` fijo, así
su `sub` (con el que E6 guarda los trabajos) no cambia. Los usuarios se dan de alta en el JSON; uno
creado a mano en la consola se conserva, pero los del JSON se reescriben tal como están ahí. Todos usan la contraseña `DEV_USER_PASSWORD` del `.env`.

| Usuario | Rol | Qué hace en el portal |
|---|---|---|
| `analista1`, `analista2` | `analista` | Genera documentos con una skill aprobada, pide skills nuevas y aprueba la publicación de sus propios documentos. Ve tableros, Tickets y Copiloto. Uno no ve los trabajos del otro |
| `lider1` | `lider_riesgo` | Aprueba o rechaza las skills nuevas que piden los analistas (S-09). No genera documentos |
| `dueno1` | `dueno_datos` | Tableros, Tickets y Copiloto; recibe notificaciones. No entra a Auditoría |
| `auditor1` | `auditor` | Inicio, Ingesta y Auditoría: lee, verifica y exporta la bitácora |
| `admin1` | `admin` | Ve todas las páginas y la bitácora (sin exportarla); no aprueba contenido de negocio |

## Páginas

La barra lateral lleva el logo de Banamex y, debajo, un menú con una entrada por etapa del flujo
(E0 a E7), como en el diseño del equipo. El menú imita el de banamex.com:

- Es un panel blanco con esquinas redondeadas y una flecha `›` en cada opción. Al pasar el mouse,
  la opción se resalta en agua; la página abierta queda resaltada y con su insignia en rojo.
- Una etapa con varias páginas (E2 Modelo MPDC) abre, al pasar el mouse o con el teclado, un
  subpanel agua con sus tableros. En el celular ese subpanel va debajo de la opción.
- Un punto rojo en Ingesta avisa que la validación E1 del corte tiene hallazgos críticos o altos.
- Una etapa sin página aparecería atenuada, con la marca "Pronto"; con E7 ya no queda ninguna.

| Etapa | Página | Qué muestra | Fuente |
|---|---|---|---|
| E0 | Inicio | Dictamen del corte, indicadores, pipeline, pendientes, actividad y servicios | `basecards.portal.resumen` |
| E1 | Ingesta | Archivo, esquema y huellas del corte, y los hallazgos de la validación | `basecards.portal.resumen` |
| E2 | Curvas de vintage | Curva observada contra la esperada y cohortes fuera de la banda | `basecards.modelo.consultas` |
| E2 | Riesgo × rentabilidad | Mapa de estrategias, ranking y calidad del modelo | `basecards.modelo.consultas` |
| E4 | Tickets | Hallazgos K-01, bandeja local, feedback útil/no útil y dictamen | `basecards.portal.soporte_vista` |
| E5 | Chat y copiloto | Pregunta, avance de la corrida, evidencia y memo | API `/copiloto` (`basecards.portal.copiloto`) |
| E6 | Documentos | Generar una presentación con una skill, verificación, miniaturas, descarga y aprobación | API `/presentaciones` (`basecards.presentaciones.servicio`) |
| E7 | Auditoría | Propuestas de los agentes por aprobar, resueltas, bitácora con cadena de hashes y exportación | API `/aprobaciones` y `/auditoria` (`basecards.portal.auditoria`) |

**Inicio.** Sigue el diseño del equipo, de arriba abajo:

- **Dictamen del corte.** Es el de la validación E1 (apto o no apto para reportes), con los
  hallazgos graves (críticos o altos) de E1 y K-01. Sus botones llevan a la ingesta y a las curvas.
- **Indicadores.** Son cuatro: filas ingeridas, reglas con hallazgos (de las 29 de E1, sin contar
  N-01), cohortes fuera del intervalo (K-01) y tickets abiertos de E4, por prioridad y cuántos en
  revisión manual. Mientras E4 no publique tickets, el cuarto es el de predicciones del MPDC.
- **Pipeline de este corte.** Cada etapa dice quién la hace (código, ML, LLM o persona), su estado
  y cuánto tardó. E3 queda completa al correr K-01; lo grave pasa a E7, revisión humana. E4 pasa a
  completo cuando hay tickets en la bandeja (página **Tickets**).
- **Requiere tu atención.** Lista las etapas por correr (con su comando), lo crítico, las
  propuestas que tu rol aprueba en E7 y el resto de lo grave. Lo grave son los hallazgos de E1 y,
  si E4 ya publicó tickets, los tickets críticos y altos abiertos (con su estado y la confianza del
  diagnóstico); si no, los hallazgos K-01. Lleva a **Auditoría** y a **Tickets**, y la tarjeta E7
  del pipeline cuenta las propuestas por aprobar.
- **Bandeja de E4.** El inicio solo la lee (`BANDEJA_TICKETS`): si todavía no existe, no la crea.
- **Actividad reciente.** Lo que publicó cada etapa (ingesta, validación, champion y scoring), con
  la huella SHA-256 del archivo.
- **Servicios.** `/health` de la plataforma y `/salud` del MPDC, que no piden JWT. **Tu sesión**
  confirma que la API acepta el token del usuario (`GET /modelo`, que sí lo pide). Solo lo ve el
  rol `admin` (`sesion.SERVICIOS`): es información técnica para quien administra la plataforma.

Con el corte real, K-01 tarda ~0.2 s y da 24 hallazgos (1 crítica, 2 alta y 21 media). Si el
nombre del CSV dice "sintetica", el inicio lo marca con el chip **Datos sintéticos**.

**Documentos (E6).** El analista elige una skill aprobada, el corte, la cohorte y el rango de MOB,
y da clic en **Generar**. El agente de presentaciones corre en segundo plano: calcula las métricas
con el DSL de la skill (DuckDB), arma las gráficas, redacta con marcadores, ensambla el `.pptx` o
el reporte Word y verifica cada cifra. Solo con 0 discrepancias llega a **Espera tu aprobación**:
ahí se ven el reporte de verificación, las miniaturas (si hay sandbox) y el botón para descargar
el borrador. **Aprobar** publica el archivo (y el PDF, si hay sandbox); **Pedir ajustes** y
**Rechazar** lo dejan como borrador. Solo quien generó el archivo decide su publicación. Las skills
nuevas las aprueba `lider_riesgo` (S-09), en la misma página.

La página tiene dos pestañas, **Generar documento** y **Pedir una skill nueva**, y debajo
**Tus trabajos**: el último trabajo se ve en un recuadro propio y sus miniaturas solo se abren
cuando hay que decidir si se publica.

- Con login, la página llama a `/presentaciones` de la API con el token. En modo local
  (`PORTAL_SIN_LOGIN=1`) corre el mismo servicio dentro del portal.
- **Redacción.** Siempre la hace el LLM de la plataforma (`OLLAMA_BASE_URL`); la página no ofrece
  otra opción. Para revisar el flujo sin Ollama (solo desarrollo) se arranca con
  `PORTAL_REDACCION_PRUEBA=1`, que pone un texto fijo sin cifras; esos trabajos llevan el chip
  **Texto de prueba**.
- Los archivos quedan en `artefactos/presentaciones/{user_id}/{trabajo}/`
  (`BASECARDS_ARTEFACTOS_DIR`), con el borrador, las gráficas, lo publicado y `trabajo.json`.
  No se versionan.
- **Presentación o reporte Word.** Cada skill declara su formato en `salidas`. Las de reporte
  (por ejemplo `reporte-cosechas`) aparecen en el selector como "reporte Word" y generan un
  `.docx` con portada (con el logo y quién presenta), resumen, una sección por gráfica o tabla
  (cada gráfica con la tabla de sus datos, para verificar cada cifra), conclusiones y siguientes
  pasos. El botón de descarga dice `.pptx` o `.docx`.
- **Pedir una skill nueva.** La pestaña pide la skill base, un nombre, el formato y para qué se
  necesita. Se crea un borrador en `skills/borradores/{user_id}/` y entra al flujo de siempre:
  pruebas de la skill, documento de ejemplo, aprobación del `lider_riesgo` (que no puede ser quien
  la pidió) y, si la aprueba, la skill queda en `aprobadas/` con su etiqueta
  `skill/<nombre>@1.0.0` y se genera tu documento para publicarlo. Con la API en Docker la skill
  queda aprobada y disponible de inmediato; el commit y la etiqueta se crean después desde el host
  con `.\.venv\Scripts\python.exe -m basecards.herramientas.skills etiquetar`.
- **Miniaturas y PDF.** Salen del sandbox sin red (`soffice` y `pdftoppm`). La imagen se construye
  una vez con `docker build -t bc/sandbox:0.1.0 infra/sandbox`. Con Compose, la API le pide cada
  conversión al servicio `sandbox-runner` (`BASECARDS_SANDBOX=servicio`, el valor por defecto en
  `docker-compose.yml`), que arranca junto con la API y lanza un sandbox efímero por conversión.
  Con la API o el portal corriendo en el host se usa `BASECARDS_SANDBOX=docker`. Sin sandbox, la
  página lo avisa y el archivo se descarga igual.
- Las pausas viven en el checkpointer del proceso: si se reinicia la API (o el portal en modo
  local), un trabajo pendiente ya no se puede aprobar y hay que generarlo otra vez.

**Chat y copiloto (E5).** El analista escribe una pregunta. La página llama a
`POST /copiloto/preguntar`, que responde 202, y consulta `GET /copiloto/sesiones/{thread_id}`
cada dos segundos mientras la corrida sigue. Al terminar muestra riesgo, rentabilidad, confianza
y acción solo si hay evidencia con `llamada_id`. Si la evidencia viene vacía, dice «sin evidencia»
y no pinta cifras. Un caso que pide revisión humana muestra el identificador de la aprobación y
un enlace que la abre en E7 (**Auditoría**), donde se aprueba o rechaza. El memo se pinta escapado. Exportar
el memo queda deshabilitado («Pronto (E6)»).

- Con login, la página usa el token del usuario. No manda `user_id`, roles ni área.
- En modo local (`PORTAL_SIN_LOGIN=1`) no llama al modelo: responde con un texto de prueba y el
  chip **Respuesta de prueba**.
- Si el modelo no está verificado, la API responde 503 y la página avisa que no está disponible.
- «Olvidar mis preferencias» llama a `DELETE /copiloto/preferencias`.

**Auditoría (E7).** Es la revisión humana y la bitácora, con tres pestañas:

- **Por aprobar.** Las propuestas de los agentes que esperan una decisión (hoy, los memos del
  Copiloto que piden revisión). Cada una muestra el borrador, el riesgo, la acción, la confianza
  y la evidencia. Solo decide el rol que pide la fila (`analista` o `lider_riesgo`); auditor y
  admin las leen. Rechazar exige un comentario. La decisión va a `POST /aprobaciones/{id}`, que
  reanuda el grafo y la deja en la bitácora.
- **Resueltas.** Las aprobadas y las rechazadas.
- **Bitácora.** Solo para auditor y admin, como en `policy`. Se filtra por usuario y agente, se
  pagina hacia las filas más antiguas y muestra si la cadena de hashes cierra
  (`/auditoria/verificar`). El auditor puede descargar la cadena completa en JSONL.

Con `?aprobacion=<id>` (el enlace del chat), la página pone esa propuesta primero, con su borrador
abierto, o avisa si ya se resolvió o no le toca a tu rol.

Cada lectura de la API pasa por `policy.check` y queda en la bitácora. Por eso la página guarda
lo que leyó en la sesión y solo vuelve a pedirlo con **Actualizar**, al buscar o después de
decidir. En modo local no hay token: la página usa una cola y una bitácora de ejemplo, con una
cadena de hashes real, y lo marca con el chip **Datos de ejemplo · modo local**.

**Monitoreo del modelo de IA.** Para `lider_riesgo` y `admin`. Muestra el uso del LLM en el
periodo elegido (últimas 24 horas, 7 días, 30 días o todo):

- Indicadores: peticiones, tokens procesados (entrada y salida), tiempo de respuesta p50 y p95 y
  tasa de error.
- Peticiones por hora o por día, con una barra por agente, y las series de tiempo de respuesta y de
  tokens.
- Desglose por agente (Copiloto, Presentaciones y documentos, Soporte (tickets) y tareas en segundo
  plano) y por
  modelo, y la lista de peticiones con error.

La fuente es el archivo de `METRICAS_LLM`: `ChatConSemaforo` (`basecards.plataforma.llm`) agrega
ahí el mismo evento `llm_llamada` que deja en el log, con fecha, agente, prioridad, modelo,
tokens, duración y error (`basecards.plataforma.metricas_llm`). Si el archivo no se puede
escribir, la petición sigue y solo queda un aviso en el log. El tiempo de respuesta incluye la
espera en el semáforo. En modo local, sin peticiones guardadas, la página muestra datos de
ejemplo con el chip **Datos de ejemplo · modo local**. Es monitoreo local para el MVP; la
telemetría completa (CloudWatch u OpenTelemetry) es trabajo futuro.

Para verla con login, entra como `lider1` o `admin1`; en modo local, como `local` (tiene `admin`)
o `local-lider`.

## Diseño

El portal usa la identidad visual de Banamex, tomada de banamex.com y de la App Banamex:

- **Colores.** La barra lateral y los títulos van en verde azulado (`#003746`). La acción principal
  es un botón píldora rojo (`#FF1B44`) y los enlaces van en agua (`#008294`). Las tarjetas son
  blancas, con esquinas de 16 px, sobre un fondo verde agua muy claro.
- **Chips e insignias.** Usan los tonos secundarios de la marca (menta, durazno, rosa, cielo y
  lila), todos con contraste AA.
- **Tipografía.** Banamex Text y Banamex Display donde estén instaladas; si no, Segoe UI, Roboto
  o Arial. El portal no descarga fuentes (corre on-prem).
- **Logo.** Está en `dashboard/recursos/`, con fondo transparente, en tres versiones:
  - `banamex_logo_blanco.png` va en la barra lateral, sobre el verde azulado;
  - `banamex_logo.png` va en la pantalla de entrada, sobre fondo claro;
  - `banamex_simbolo.png` es el ícono de la pestaña y lo que queda con la barra cerrada.

`dashboard/.streamlit/config.toml` pone el tema de Streamlit: botones, entradas, barra lateral y
colores de las gráficas. Streamlit lo lee junto a `dashboard/app.py`, con `streamlit run` o con
`python -m basecards.portal`. `basecards.portal.tema` agrega el CSS y arma las piezas HTML que el
tema no cubre (tarjetas, chips, insignias y el menú). Todo texto que llega de los datos pasa por
`html.escape`. Para cambiar un color se tocan los dos archivos; `tests/portal/test_tema.py` revisa
que coincidan.

### Probar Tickets (E4)

Con predicciones publicadas (`data/predicciones/{corte}/predicciones.parquet`):

```powershell
$env:PORTAL_SIN_LOGIN = "1"
.\.venv\Scripts\python.exe -m basecards.portal
```

Abre http://localhost:8501 → **`E4` Tickets** → **Generar / actualizar tickets** → feedback en
**Mis tickets**. Sin Keycloak usa el rol `analista`.

## Lo que sigue

Cada punto es un PR chico desde main y ocupa su lugar en la barra lateral:

1. ~~**E4 Tickets.**~~
2. ~~**E5 Chat y copiloto.**~~
3. ~~**E7 Auditoría.**~~

Con E7 ya existen todas las etapas del mock, y el inicio ya muestra los tickets de E4 y abre E7 desde
el chat (E5).
