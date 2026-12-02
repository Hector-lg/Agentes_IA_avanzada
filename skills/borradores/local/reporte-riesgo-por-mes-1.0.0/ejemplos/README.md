# Ejemplos de `rentabilidad`

El cubo no se versiona: cada integrante conserva su copia local en
`data/cortes/{corte}/` (ver `data/README.md`). La skill compara en MOB 12 con
todas las cosechas que ya llegaron a ese MOB:

```powershell
$env:BASECARDS_CORTE = "202609"
.\.venv\Scripts\python.exe -c "from pathlib import Path; from basecards.herramientas.metricas import metricas_calcular; print(metricas_calcular(Path('skills/aprobadas/rentabilidad'), 'todas', 12, 12))"
```
