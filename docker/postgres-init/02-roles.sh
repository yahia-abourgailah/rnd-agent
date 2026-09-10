#!/bin/bash
# Runs automatically on FIRST container startup (docker-entrypoint-initdb.d).
#
# Creates the three least-privilege roles the stack connects as. Without this,
# `docker compose up` brings up a database that the migrate step cannot log
# into: it connects as launch_intel_migrator, and the api, collector and
# scheduler as launch_intel_app.
#
# It executes scripts/setup_roles.sql — the same file an operator runs by hand
# on a managed database — rather than restating the grants. Two definitions of
# who may do what is how a production role quietly ends up with rights the
# local one does not have.
#
# A .sh rather than a .sql because the entrypoint runs shell scripts with the
# environment available, and the passwords come from the environment. Plain
# .sql files get no variable substitution.
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" \
     --dbname "$POSTGRES_DB" \
     -v app_pw="${POSTGRES_APP_PASSWORD:-app_local_dev}" \
     -v ro_pw="${POSTGRES_RO_PASSWORD:-ro_local_dev}" \
     -f /opt/setup_roles.sql
