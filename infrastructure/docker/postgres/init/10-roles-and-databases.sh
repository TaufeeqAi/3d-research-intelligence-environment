#!/bin/sh
# Runs once, when the PostgreSQL data volume is first created.
# Creates the least-privilege application role and the integration-test database.
# The entrypoint may source this file, so it deliberately does not change shell options;
# psql exits non-zero on the first error (ON_ERROR_STOP) and stops initialization.

psql --set ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set app_password="$RESEARCH_APP_DB_PASSWORD" \
  --file /opt/research/sql/roles-and-databases.sql
