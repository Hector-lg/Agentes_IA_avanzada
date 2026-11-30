# Datos de entrada

`metricas_calcular` resuelve la fuente de datos en este orden:

1. El parámetro `datos` de la llamada.
2. La variable de entorno `BASECARDS_DATOS` (ruta explícita a un archivo).
3. La variable de entorno `BASECARDS_CORTE` (por ejemplo `202609`): busca, en este
   orden, dentro de `data/cortes/{corte}/`:
   - `base_cards.parquet` (salida de la ingesta E1),
   - `base_cards.csv`,
   - `base_cards_sintetica.csv` (copia local del cubo sintético).
4. La ruta por defecto `data/base_cards.parquet`.

Formatos admitidos: `.parquet`, `.csv`, `.duckdb` y `.db`. Una base DuckDB debe
tener una sola tabla; si tiene varias, se indica con el parámetro `tabla`.

## Corte real disponible

El corte de trabajo es `202609`:

```powershell
$env:BASECARDS_CORTE = "202609"
.\.venv\Scripts\python.exe -c "from pathlib import Path; from basecards.herramientas.metricas import metricas_calcular; print(metricas_calcular(Path('skills/aprobadas/seguimiento-cosechas'), '202401', 0, 12))"
```

`data/cortes/202609/base_cards_sintetica.csv` tiene 1,089,833 filas, 33 cosechas
(`VINTAGE` 202401–202609), `MOB` 0–32 y 64,245 llaves de cohorte. El archivo no se
versiona en el repositorio (está en `.gitignore`); cada integrante conserva su copia.

Si existe el Parquet de la ingesta (`base_cards.parquet`), se prefiere sobre el CSV
porque ya trae los tipos y las normalizaciones de E1.

## Columnas y métricas

Las columnas mínimas son las que declara `schema.json` de cada skill. Para
`seguimiento-cosechas`: `VINTAGE`, `MOB`, las dimensiones de la llave y las
métricas `ENRACCTS`, `OVER30ACCTS`, `NCLAMTS`, `ENRAMTS`, `ACCOUNTS`, `REVENUE` y
`EXPENSES_TOTAL`.

`EXPENSES_TOTAL` es un gasto **del mes**: la skill lo declara en `acumulados` y
`metricas_calcular` lo suma con una ventana hasta el MOB reportado. Así `margen`
queda como `REVENUE − NCLAMTS − Σ EXPENSES_TOTAL(m ≤ MOB)`, que es la definición
de E2.

## Filtro de exposición

El filtro `ENRACCTS >= 200` de `metrics.yaml` se evalúa sobre la exposición
**agregada** de la cohorte × MOB, no fila por fila. El cubo sintético es muy
granular (mediana de 8 cuentas por fila), así que un filtro por fila dejaría fuera
MOB 0 y 1 y perdería el gasto de adquisición. Con datos reales el umbral se puede
subir sin cambiar el código.

## Predicciones

Las bandas q05–q95 salen del contrato E2 → E3 (`config/predicciones.yaml`):

- `fuente: mock` → `data/predicciones/mock/{corte}.parquet` (solo pruebas).
- `fuente: parquet` → `data/predicciones/{corte}/predicciones.parquet` (lo genera
  Integrante 1 con `python -m basecards.modelo.puntuar --corte 202609`).

El default de `config/predicciones.yaml` es `fuente: parquet` (scoring MPDC en
`data/predicciones/{corte}/`, local / gitignore). El mock de `202609` (MOB 0–2)
sigue disponible con `fuente: mock` para pruebas sin el artefacto.

## Skill `rentabilidad`

Usa las mismas columnas y la misma fuente. Compara estrategias y segmentos en
MOB 12 (`mob` en `charts.yaml`). Con `cohorte="todas"` solo entran las cosechas
que ya llegaron al MOB reportado; en el corte `202609` son las de 202401 a 202509,
por lo que las estrategias sin cosechas maduras no aparecen.

## Pruebas de integración

`tests/integracion/test_datos_reales.py` usa el cubo local y se omite si no existe:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\integracion -q
```

