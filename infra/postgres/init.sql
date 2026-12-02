-- Extensión y roles mínimos (issue 05).
-- La base `basecards` la crea la imagen con POSTGRES_DB.
-- La contraseña de ejemplo coincide con .env.example (APP_DB_URL / AGENT_DB_URL).
-- No es la del superusuario bc_admin (POSTGRES_PASSWORD).
-- El esquema `agente` (issue 07) es de bc_agente. setup() crea ahí
-- checkpoints, checkpoint_blobs, checkpoint_writes, checkpoint_migrations,
-- store y store_migrations. bc_agente no recibe CREATE en public.
-- La tabla `auditoria` (issue 12) es de bc_admin. bc_app inserta y lee,
-- bc_auditor solo lee, bc_agente no tiene privilegios. Un trigger rechaza
-- UPDATE y DELETE. Un volumen ya inicializado no reejecuta este script:
-- hay que aplicarlo a mano como bc_admin o recrear el volumen.
-- La tabla `aprobaciones_pendientes` (issue 13) también es de bc_admin.
-- bc_app inserta, lee y actualiza el estado. bc_auditor solo lee.
-- bc_agente no tiene privilegios. No es append-only.
-- La tabla `documentos_chunks` (issue 14) es de bc_admin. bc_app inserta,
-- lee, actualiza y borra para reindexar. bc_auditor solo lee. bc_agente
-- no tiene privilegios: la búsqueda corre con APP_DB_URL. Un volumen ya
-- inicializado no reejecuta este script.
-- La base `keycloak` (issue 06). En un volumen ya inicializado este script
-- no vuelve a correr: el one-shot keycloak-db-init la crea si falta.

CREATE EXTENSION IF NOT EXISTS vector;

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bc_app') THEN
    CREATE ROLE bc_app LOGIN PASSWORD 'cambiar_me';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bc_agente') THEN
    CREATE ROLE bc_agente LOGIN PASSWORD 'cambiar_me';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bc_auditor') THEN
    CREATE ROLE bc_auditor LOGIN PASSWORD 'cambiar_me';
  END IF;
END
$$;

GRANT CONNECT ON DATABASE basecards TO bc_app, bc_agente, bc_auditor;
GRANT USAGE ON SCHEMA public TO bc_app, bc_agente, bc_auditor;
GRANT CREATE ON SCHEMA public TO bc_app;

-- Bitácora append-only (issue 12). El dueño es quien corre este script (bc_admin).
CREATE TABLE IF NOT EXISTS auditoria (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fecha timestamptz NOT NULL,
    run_id text,
    usuario text,
    agente text NOT NULL,
    actuando_por text,
    herramienta text,
    entrada_resumen text,
    salida_resumen text,
    hash_entrada text,
    hash_salida text,
    permitida boolean,
    codigo text,
    mensaje text,
    contenido jsonb NOT NULL,
    hash_anterior text NOT NULL,
    hash text NOT NULL
);

REVOKE ALL ON TABLE auditoria FROM PUBLIC, bc_agente;
GRANT INSERT, SELECT ON TABLE auditoria TO bc_app;
GRANT USAGE, SELECT ON SEQUENCE auditoria_id_seq TO bc_app;
GRANT SELECT ON TABLE auditoria TO bc_auditor;

CREATE OR REPLACE FUNCTION auditoria_rechazar_mutacion()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'auditoria es append-only: % no está permitido', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS auditoria_sin_update_delete ON auditoria;
CREATE TRIGGER auditoria_sin_update_delete
    BEFORE UPDATE OR DELETE ON auditoria
    FOR EACH ROW
    EXECUTE FUNCTION auditoria_rechazar_mutacion();

-- Cola de revisión humana (issue 13). El estado pasa de pendiente a
-- aprobada o rechazada. No hay trigger anti-UPDATE: no es la bitácora.
CREATE TABLE IF NOT EXISTS aprobaciones_pendientes (
    id text PRIMARY KEY,
    thread_id text NOT NULL,
    agente text NOT NULL,
    rol_requerido text NOT NULL,
    payload jsonb NOT NULL,
    estado text NOT NULL,
    resuelto_por text,
    resuelto_en timestamptz,
    creado_en timestamptz NOT NULL DEFAULT now(),
    comentarios text
);

REVOKE ALL ON TABLE aprobaciones_pendientes FROM PUBLIC, bc_agente;
GRANT INSERT, SELECT, UPDATE ON TABLE aprobaciones_pendientes TO bc_app;
GRANT SELECT ON TABLE aprobaciones_pendientes TO bc_auditor;

-- Un volumen creado antes de estas columnas no vuelve a correr el CREATE.
ALTER TABLE aprobaciones_pendientes
    ADD COLUMN IF NOT EXISTS creado_en timestamptz NOT NULL DEFAULT now();
ALTER TABLE aprobaciones_pendientes
    ADD COLUMN IF NOT EXISTS comentarios text;

CREATE INDEX IF NOT EXISTS auditoria_fecha ON auditoria (fecha);
CREATE INDEX IF NOT EXISTS auditoria_usuario ON auditoria (usuario);
CREATE INDEX IF NOT EXISTS auditoria_agente ON auditoria (agente);

-- Memoria documental (issue 14). vector(1024) = EMBED_DIM. HNSW con coseno.
CREATE TABLE IF NOT EXISTS documentos_chunks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    documento_id text NOT NULL,
    version text NOT NULL,
    fuente text NOT NULL,
    area text NOT NULL,
    texto text NOT NULL,
    embedding vector(1024),
    metadatos jsonb NOT NULL DEFAULT '{}'::jsonb,
    creado_en timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS documentos_chunks_embedding_hnsw
    ON documentos_chunks USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS documentos_chunks_area
    ON documentos_chunks (area);

REVOKE ALL ON TABLE documentos_chunks FROM PUBLIC, bc_agente;
GRANT INSERT, SELECT, UPDATE, DELETE ON TABLE documentos_chunks TO bc_app;
GRANT USAGE, SELECT ON SEQUENCE documentos_chunks_id_seq TO bc_app;
GRANT SELECT ON TABLE documentos_chunks TO bc_auditor;

CREATE SCHEMA IF NOT EXISTS agente AUTHORIZATION bc_agente;

SELECT 'CREATE DATABASE keycloak'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak')\gexec
