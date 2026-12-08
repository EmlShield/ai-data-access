#!/bin/sh
# Creates the read-only user the AI layer connects as (ADR-004: the read-only user is the real guarantee
# that nothing is written; the SQL check in the AI layer is a filter in front of it).
#
# A shell script, not .sql, because the password comes from an environment variable.
# The tables are owned by db_owner (POSTGRES_USER), which the data generator uses.
#
# No "set -eu" on purpose: if git stores this file without the executable flag, the postgres image
# sources it into its own start script, and "set" would change that script's settings.
# psql's ON_ERROR_STOP stops on the first error, and the failure then stops the start.

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" \
     --dbname "$POSTGRES_DB" \
     -v db_name="$POSTGRES_DB" \
     -v owner_name="$POSTGRES_USER" \
     -v reader_password="$READER_PASSWORD" <<'SQL'

CREATE ROLE ai_reader LOGIN PASSWORD :'reader_password';

-- Take away what every user (PUBLIC) gets by default: connecting, and creating temporary tables.
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- What ai_reader may do: connect, see the schema, and read the tables. Nothing else.
GRANT CONNECT ON DATABASE :"db_name" TO ai_reader;
GRANT USAGE ON SCHEMA public TO ai_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO ai_reader;

-- Tables db_owner creates later are readable too.
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_name" IN SCHEMA public GRANT SELECT ON TABLES TO ai_reader;

-- Extra layer: ai_reader's transactions start as read-only.
-- Not the guarantee: a user can switch this off with SET; the missing privileges above are what block writes.
ALTER ROLE ai_reader SET default_transaction_read_only = on;

-- Basic protection: any single query from ai_reader that runs longer than 10 seconds is stopped (MAS-23).
-- This is only the default: the user can change it for its own session, even from a plain SELECT
-- (set_config). The AI layer therefore sets the limit again itself for every query (MAS-23).
ALTER ROLE ai_reader SET statement_timeout = '10s';
SQL
