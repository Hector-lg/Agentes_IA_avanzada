# Portal de la plataforma (servicio `dashboard`, :8501)

El portal es la entrada del empleado a la plataforma (Manual §3.3–§3.5). Ahí se ven los
tableros, se conversa con los agentes y se atienden los tickets, las presentaciones y las
aprobaciones. Es una app de Streamlit con varias páginas: `dashboard/app.py` arma la navegación,
y cada página de `dashboard/paginas/` solo acomoda lo que calcula `src/basecards/`.

El portal no se conecta a la base principal (RNF-01): lee las salidas que cada etapa publica y
llama a la API.

## Correrlo

```powershell
.\.venv\Scripts\streamlit.exe run dashboard/app.py
```

Abre en `http://localhost:8501`. Los tableros del MPDC siguen corriendo solos con
`streamlit run dashboard/paginas/mpdc_vintage.py` (o `mpdc_rentabilidad.py`).

| Variable | Para qué | Por defecto |
|---|---|---|
| `FECHA_CORTE` | Corte que se abre primero | el más reciente con ingesta |
| `DIR_CORTES` | Salidas de E1 (`{corte}/manifest.json`, `hallazgos_e1.json`, Parquet) | `data/cortes` |
| `DIR_PREDICCIONES` | Salidas de E2 (`{corte}/predicciones.parquet` y el evento) | `data/predicciones` |
| `MPDC_DIR_MODELOS` | Bundles del MPDC y `champion.json` | `artefactos/modelos/mpdc` |
| `PORTAL_API_URL` | API de la plataforma | `http://localhost:8000` |

## Páginas

| Sección | Página | Qué muestra | Fuente |
|---|---|---|---|
| Plataforma | Inicio | Estado del corte E1 → E2 → E3 y de los servicios | `basecards.portal.estado` |
| MPDC | Curvas de vintage | Curva observada contra la esperada y cohortes fuera de la banda | `basecards.modelo.consultas` |
| MPDC | Riesgo × rentabilidad | Mapa de estrategias, ranking y calidad del modelo | `basecards.modelo.consultas` |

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
y `/salud` del MPDC, que no piden JWT. Si la API no responde, dice cómo levantarla.

## Lo que sigue

Cada punto es un PR chico desde main:

1. Login con Keycloak (`st.login`, cliente `basecards-portal`), páginas según el rol, el token
   en las llamadas a la API y el servicio `dashboard` en `docker-compose.yml`.
2. Hallazgos del Agente de Soporte y la bandeja "Mis tickets", con feedback útil / no útil.
3. Chat con el Copiloto y la bandeja de aprobaciones.
4. Presentaciones generadas, para descargarlas.
