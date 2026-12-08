-- Database roles and databases for local development and CI.
--
-- research_owner  owns the schema and runs migrations (created by the container as POSTGRES_USER)
-- research_app    runtime role used by the API and workers:
--                 can read and write rows, cannot change the schema, cannot bypass row-level
--                 security (docs/security/security-and-data-governance.md, SEC-TI-3)
--
-- Run with psql:  psql --set app_password=... --file roles-and-databases.sql
-- Expects to be connected to the "research" database as research_owner.

CREATE ROLE research_app LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;

CREATE DATABASE research_test OWNER research_owner;

-- Privileges are per database, so apply them to both databases.
\connect research
REVOKE ALL ON DATABASE research FROM PUBLIC;
GRANT CONNECT ON DATABASE research TO research_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO research_app;
ALTER DEFAULT PRIVILEGES FOR ROLE research_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO research_app;
ALTER DEFAULT PRIVILEGES FOR ROLE research_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO research_app;

\connect research_test
REVOKE ALL ON DATABASE research_test FROM PUBLIC;
GRANT CONNECT ON DATABASE research_test TO research_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO research_app;
ALTER DEFAULT PRIVILEGES FOR ROLE research_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO research_app;
ALTER DEFAULT PRIVILEGES FOR ROLE research_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO research_app;
