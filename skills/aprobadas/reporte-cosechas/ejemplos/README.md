# Ejemplos de `reporte-cosechas`

Es el seguimiento de cosechas en un reporte Word (`.docx`) con su PDF. Comparte métricas con
`seguimiento-cosechas` y agrega la tabla de riesgo por estrategia.

El cubo no se versiona: cada integrante conserva su copia local en `data/cortes/{corte}/`.
Se genera desde el portal (E6 Documentos) o con las pruebas del paquete:

```powershell
.\.venv\Scripts\python.exe -m pytest skills/aprobadas/reporte-cosechas/tests -q
```