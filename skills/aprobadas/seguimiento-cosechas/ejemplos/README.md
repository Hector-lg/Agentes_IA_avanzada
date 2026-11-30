# Ejemplos de `seguimiento-cosechas`

El cubo no se versiona: cada integrante conserva su copia local en
`data/cortes/{corte}/` (ver `data/README.md`).

```powershell
$env:BASECARDS_CORTE = "202609"
.\.venv\Scripts\python.exe -c "from pathlib import Path; from basecards.herramientas.metricas import metricas_calcular; print(metricas_calcular(Path('skills/aprobadas/seguimiento-cosechas'), '202401', 0, 6))"
```

Las pruebas del paquete generan un cubo diminuto en un directorio temporal:

```powershell
.\.venv\Scripts\python.exe -m pytest skills/aprobadas/seguimiento-cosechas/tests -q
```
