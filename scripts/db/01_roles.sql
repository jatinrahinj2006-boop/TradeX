-- 01_roles.sql
-- Least-privilege role definitions for TradeX PostgreSQL (local or Supabase).
-- Run ONCE per database project as the database owner / project owner
-- (on Supabase: the "postgres" role in the SQL editor) BEFORE migrations.
-- Re-running is safe (idempotent).
--
-- No passwords are stored in this file. Every LOGIN role is created without a
-- password and cannot log in until the owner sets one interactively
-- (psql \password <role>), or, if unavailable, via a one-off statement that is
-- never saved to a file or shell history. See docs/database/TEAM_ACCESS_AND_SECURITY.md.
--
-- Roles:
--   tradex_owner       NOLOGIN  owns schema objects; held by migration admins
--   tradex_migrator    LOGIN    designated migration administrator (inherits owner)
--   tradex_app         LOGIN    backend application runtime
--   tradex_research    LOGIN    Member 2 research service runtime
--   tradex_marketdata  LOGIN    Member 3 market data service runtime (no table grants yet)
--   tradex_ro          LOGIN    read-only inspection (default_transaction_read_only=on)

DO $roles$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            ('tradex_owner',      'NOLOGIN', 'NOINHERIT'),
            ('tradex_migrator',   'LOGIN',   'INHERIT'),
            ('tradex_app',        'LOGIN',   'INHERIT'),
            ('tradex_research',   'LOGIN',   'INHERIT'),
            ('tradex_marketdata', 'LOGIN',   'INHERIT'),
            ('tradex_ro',         'LOGIN',   'INHERIT')
        ) AS t(rolname, login_option, inherit_option)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r.rolname) THEN
            EXECUTE format(
                'CREATE ROLE %I %s %s NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
                r.rolname, r.login_option, r.inherit_option
            );
        END IF;
    END LOOP;
END
$roles$;

-- The migration login inherits ownership; the project owner keeps admin access.
GRANT tradex_owner TO tradex_migrator;
DO $owner$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'postgres') THEN
        EXECUTE 'GRANT tradex_owner TO postgres';
    END IF;
END
$owner$;

-- Read-only role: the server enforces read-only transactions for this login.
ALTER ROLE tradex_ro SET default_transaction_read_only = on;

-- Connection and schema privileges for the current database.
DO $connect$
DECLARE
    db text := current_database();
BEGIN
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO tradex_migrator, tradex_app, tradex_research, tradex_marketdata, tradex_ro',
        db
    );
END
$connect$;

-- Only the owner role may create objects. Runtime roles get USAGE only.
GRANT USAGE, CREATE ON SCHEMA public TO tradex_owner;
GRANT USAGE ON SCHEMA public TO tradex_migrator, tradex_app, tradex_research, tradex_marketdata, tradex_ro;
