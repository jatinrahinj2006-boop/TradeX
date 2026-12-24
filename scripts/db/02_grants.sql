-- 02_grants.sql
-- Table ownership, least-privilege grants and Data API hardening.
-- Run as the database owner / project owner (on Supabase: "postgres") AFTER
-- scripts/db/migrate.py apply has succeeded and AFTER 01_roles.sql.
-- Re-running is safe. Contains no credentials.
--
-- Runtime grants mirror exactly what the current code executes (and what the
-- existing tradex_test_runner role already uses in tradex_test):
--   research_runs              SELECT, INSERT (four columns), UPDATE (two columns)
--   research_context_snapshots SELECT, INSERT (insert-only by design)
-- No runtime role receives DELETE, TRUNCATE, DDL or ownership.
-- agent_findings, strategy_versions, experiments, deployments and trade_outcomes
-- are not yet used by any service, so only the owner and tradex_ro can read them.

BEGIN;

-- 1. Ownership belongs to the NOLOGIN owner role, never to a person.
ALTER TABLE public.research_runs OWNER TO tradex_owner;
ALTER TABLE public.agent_findings OWNER TO tradex_owner;
ALTER TABLE public.strategy_versions OWNER TO tradex_owner;
ALTER TABLE public.experiments OWNER TO tradex_owner;
ALTER TABLE public.deployments OWNER TO tradex_owner;
ALTER TABLE public.trade_outcomes OWNER TO tradex_owner;
ALTER TABLE public.research_context_snapshots OWNER TO tradex_owner;
ALTER TABLE public.schema_migrations OWNER TO tradex_owner;

-- 2. Start from no privileges for runtime roles and PUBLIC.
REVOKE ALL ON TABLE
    public.research_runs, public.agent_findings, public.strategy_versions,
    public.experiments, public.deployments, public.trade_outcomes,
    public.research_context_snapshots, public.schema_migrations
FROM PUBLIC, tradex_app, tradex_research, tradex_marketdata, tradex_ro;

-- 3. Hosted Supabase Data API roles: revoke everything on TradeX tables.
--    TradeX connects with dedicated PostgreSQL roles and does not use the
--    Supabase Data API, Auth, Storage or Realtime. These roles only exist on
--    Supabase, so this block is a no-op on a plain local PostgreSQL server.
DO $api$
DECLARE
    api_role text;
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format(
                'REVOKE ALL ON TABLE public.research_runs, public.agent_findings, public.strategy_versions, '
                'public.experiments, public.deployments, public.trade_outcomes, '
                'public.research_context_snapshots, public.schema_migrations FROM %I',
                api_role
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE tradex_owner IN SCHEMA public REVOKE ALL ON TABLES FROM %I',
                api_role
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE tradex_owner IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I',
                api_role
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE tradex_owner IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM %I',
                api_role
            );
            -- Supabase projects also carry default privileges for objects
            -- created directly by "postgres" in public. Revoke those API-role
            -- defaults too, so an accidental SQL Editor/Table Editor table is
            -- not exposed through the Data API. Only future objects created by
            -- postgres in public are affected; existing objects elsewhere are
            -- untouched.
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'postgres') THEN
                EXECUTE format(
                    'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM %I',
                    api_role
                );
                EXECUTE format(
                    'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I',
                    api_role
                );
                EXECUTE format(
                    'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM %I',
                    api_role
                );
            END IF;
        END IF;
    END LOOP;
END
$api$;

-- 4. Schema usage for runtime roles.
GRANT USAGE ON SCHEMA public TO tradex_app, tradex_research, tradex_marketdata, tradex_ro;

-- 5. Backend application and Member 2 research service: exact operations used by code.
GRANT SELECT, INSERT (objective, universe, timeframe, status),
      UPDATE (status, context_version)
ON TABLE public.research_runs TO tradex_app, tradex_research;

GRANT SELECT, INSERT ON TABLE public.research_context_snapshots TO tradex_app, tradex_research;

-- 6. Member 3 market data service: intentionally no table grants yet.
--    Grants are added only when reviewed market-data tables arrive in a migration.

-- 7. Read-only inspection role.
GRANT SELECT ON TABLE
    public.research_runs, public.research_context_snapshots, public.agent_findings,
    public.strategy_versions, public.experiments, public.deployments,
    public.trade_outcomes, public.schema_migrations
TO tradex_ro;

-- 8. Future tables created by tradex_owner (via scripts/db/migrate.py) are
--    automatically readable by tradex_ro. Nothing is granted automatically to
--    the runtime roles; each new table needs an explicit reviewed grant.
ALTER DEFAULT PRIVILEGES FOR ROLE tradex_owner IN SCHEMA public
    GRANT SELECT ON TABLES TO tradex_ro;

COMMIT;
