-- Least-privilege roles. Run once per environment, as a superuser.
--
--   psql -v app_pw="$APP_PW" -v ro_pw="$RO_PW" -f scripts/setup_roles.sql
--
-- Three roles, because three different things connect and they need different
-- rights:
--
--   launch_intel_migrator  owns the tables; the only role that may change the
--                          schema. Used by the migrate step, nothing else.
--   launch_intel_app       reads and writes rows, cannot change the schema.
--                          Used by the API, the collectors and the scheduler.
--   launch_intel_ro        reads. Used by the chatbot, whose SQL is written by
--                          a language model.
--
-- After this, no serving process connects as a superuser. See
-- docs/DATABASE_SCHEMA.md for why the bootstrap role still exists.

\set ON_ERROR_STOP on

-- Roles are cluster-wide, so creating one twice is an error rather than a
-- no-op. Built as SQL and executed with \gexec because psql does not substitute
-- :variables inside a dollar-quoted DO block — the password would arrive
-- literally as ":'app_pw'".
SELECT format('CREATE ROLE launch_intel_migrator LOGIN PASSWORD %L', :'app_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'launch_intel_migrator')
\gexec

SELECT format('CREATE ROLE launch_intel_app LOGIN PASSWORD %L', :'app_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'launch_intel_app')
\gexec

SELECT format('CREATE ROLE launch_intel_ro LOGIN PASSWORD %L', :'ro_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'launch_intel_ro')
\gexec

GRANT CONNECT ON DATABASE launch_intel TO launch_intel_migrator, launch_intel_app, launch_intel_ro;
GRANT USAGE ON SCHEMA public TO launch_intel_migrator, launch_intel_app, launch_intel_ro;

-- The migrator owns the tables, so it can alter what it created.
GRANT CREATE ON SCHEMA public TO launch_intel_migrator;

-- Table by table rather than REASSIGN OWNED: the bootstrap role also owns
-- objects the database system requires, and reassigning those is refused.
SELECT format('ALTER TABLE public.%I OWNER TO launch_intel_migrator', tablename)
FROM pg_tables WHERE schemaname = 'public'
\gexec

SELECT format('ALTER SEQUENCE public.%I OWNER TO launch_intel_migrator', sequencename)
FROM pg_sequences WHERE schemaname = 'public'
\gexec

-- Rows, not structure. No CREATE, no ALTER, no DROP.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO launch_intel_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO launch_intel_app;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO launch_intel_ro;

-- Without these, a table created by the next migration is invisible to both
-- roles until someone remembers to re-grant. This is the step most often missed.
ALTER DEFAULT PRIVILEGES FOR ROLE launch_intel_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO launch_intel_app;
ALTER DEFAULT PRIVILEGES FOR ROLE launch_intel_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO launch_intel_app;
ALTER DEFAULT PRIVILEGES FOR ROLE launch_intel_migrator IN SCHEMA public
  GRANT SELECT ON TABLES TO launch_intel_ro;
