-- Extensión y roles mínimos (issue 05).
-- La base `basecards` la crea la imagen con POSTGRES_DB.
-- La contraseña de ejemplo coincide con .env.example (APP_DB_URL / AGENT_DB_URL).
-- No es la del superusuario bc_admin (POSTGRES_PASSWORD).
-- Los GRANT de checkpoints y store llegan en el issue 07.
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
END
$$;

GRANT CONNECT ON DATABASE basecards TO bc_app, bc_agente;
GRANT USAGE ON SCHEMA public TO bc_app, bc_agente;
GRANT CREATE ON SCHEMA public TO bc_app;

SELECT 'CREATE DATABASE keycloak'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak')\gexec
