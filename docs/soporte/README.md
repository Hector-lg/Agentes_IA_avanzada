# Agente de Soporte (Integrante 2)

Pipeline E1 → E3 → E4 sobre el cubo COHORT_MOB_MATRIX.

## Flujo

1. **E1** — reglas R/P/N/C (esquema, poblamiento, negocio, cobertura).
2. **K-01** — comparación vs `predicciones_cohorte` (mock hoy; MPDC en #23).
3. **E3** — consolidación, prioridad, confianza, diagnóstico (determinista o ReAct).
4. **E4** — tickets SQLite + precarga de contexto.

Entrada del grafo LangGraph: `correr_soporte(cubo, ...)`.

## Diagnóstico ReAct (#21)

- Prompt: `src/basecards/soporte/prompts/diagnosticar.md`
- Esquema: `src/basecards/soporte/esquemas/diagnostico.json` (Anexo E.2)
- Herramientas de lectura: `reglas_explicar`, `incidentes_buscar_similares`, `docs_buscar`, `cosecha_contexto`
- Perfil S: LLM solo si prioridad alta/crítica (salvo `usar_llm_si_prioridad_baja`)
- Fallback: plantillas RA-13 (`diagnostico_determinista`)

## Grafo (#22)

`construir_grafo_soporte` / `correr_soporte`:

`e1 → (apto) k01 → fan-out Send(diagnosticar_uno) → reunir → tickets`

Sin hallazgos K-01/R: sigue a tickets con hallazgos de esquema si aplica.

## Pendiente

- **#23** — reemplazar mock de predicciones por salida real del MPDC (Integrante 1).
