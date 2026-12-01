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

Solo en tu máquina, sin Keycloak (modo local: sin token y con el rol `analista`):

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

Un usuario sin ningún rol de la plataforma (por ejemplo, una cuenta de servicio) ve "Sin acceso".

**El token dura poco.** Keycloak emite el access token por 5 minutos (su valor por defecto, que
el realm no cambia) y Streamlit no lo renueva. Cuando la API lo rechaza, el inicio lo avisa:
hay que dar clic en **Salir** y entrar otra vez, con contraseña, porque **Salir** también cierra
la sesión de Keycloak.

## Páginas

La barra lateral tiene una entrada por etapa del flujo (E0 a E7), como en el diseño del equipo.
Las páginas que todavía no existen aparecen atenuadas, con la marca "pronto".

| Etapa | Página | Qué muestra | Fuente |
|---|---|---|---|
| E0 | Inicio | Estado del corte E1 → E2 → E3 y de los servicios | `basecards.portal.estado` |
| E1 | Ingesta | Archivo, esquema y huellas del corte, y los hallazgos de la validación | `basecards.portal.resumen` |
| E2 | Curvas de vintage | Curva observada contra la esperada y cohortes fuera de la banda | `basecards.modelo.consultas` |
| E2 | Riesgo × rentabilidad | Mapa de estrategias, ranking y calidad del modelo | `basecards.modelo.consultas` |
| E4–E7 | Tickets, Chat y copiloto, Documentos, Auditoría | Pronto | — |

**Inicio.** Una tarjeta por etapa, con su estado (Listo, Revisar o Pendiente). Si una etapa falta,
la tarjeta muestra el comando que la completa.

- **E1:** filas del corte, dictamen y hallazgos de la validación, de `manifest.json` y
  `hallazgos_e1.json`.
- **E2:** predicciones publicadas, el modelo que puntuó y el % fuera de la banda en las filas
  nuevas, del evento `predicciones_listas`. Si el champion cambió después del scoring, pide volver
  a puntuar.
- **E3:** hallazgos K-01 del Agente de Soporte (`comparar_curva_esperada` del Integrante 2) sobre
  `predicciones.parquet`. Con el corte real tarda ~1.5 s y da 24 hallazgos (1 crítica, 2 alta y
  21 media).

En **Servicios** el inicio consulta `/health` de la plataforma (Postgres, Redis, Ollama y MLflow)
y `/salud` del MPDC, que no piden JWT. **Tu sesión** confirma que la API acepta el token del usuario
(`GET /modelo`, que sí lo pide). Si la API no responde, dice cómo levantarla.

## Diseño

El portal usa la identidad visual de Banamex, tomada de banamex.com y de la App Banamex:

- **Colores.** La barra lateral y los títulos van en verde azulado (`#003746`). La acción principal
  es un botón píldora rojo (`#FF1B44`) y los enlaces van en agua (`#008294`). Las tarjetas son
  blancas, con esquinas de 16 px, sobre un fondo verde agua muy claro.
- **Chips e insignias.** Usan los tonos secundarios de la marca (menta, durazno, rosa, cielo y
  lila), todos con contraste AA.
- **Tipografía.** Banamex Text y Banamex Display donde estén instaladas; si no, Segoe UI, Roboto
  o Arial. El portal no descarga fuentes (corre on-prem).

`dashboard/.streamlit/config.toml` pone el tema de Streamlit: botones, entradas, barra lateral y
colores de las gráficas. Streamlit lo lee junto a `dashboard/app.py`, con `streamlit run` o con
`python -m basecards.portal`. `basecards.portal.tema` agrega el CSS y arma las piezas HTML que el
tema no cubre (tarjetas, chips, insignias y navegación). Todo texto que llega de los datos pasa por
`html.escape`. Para cambiar un color se tocan los dos archivos; `tests/portal/test_tema.py` revisa
que coincidan.

## Lo que sigue

Cada punto es un PR chico desde main y ocupa su lugar en la barra lateral:

1. **E4 Tickets.** La bandeja "Mis tickets" del Agente de Soporte, con feedback útil / no útil.
2. **E5 Chat y copiloto.** El chat con el Copiloto y la bandeja de aprobaciones.
3. **E6 Documentos y E7 Auditoría.** Las presentaciones generadas, para descargarlas, y la bitácora.
