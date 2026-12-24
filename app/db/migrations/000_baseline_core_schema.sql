-- 000_baseline_core_schema.sql
-- Baseline schema for the tables currently created by app/db/init_db.py.
-- This is a faithful transcription of the existing definitions (table names,
-- columns, types, defaults, checks, primary keys and foreign keys) with no
-- schema redesign. It was also verified against the live backend_db catalog.
--
-- Portable to PostgreSQL 15, 17 (Supabase) and 19 (local): only core types and
-- core functions (gen_random_uuid(), now()) are used. No extension is required:
-- gen_random_uuid() has been built into PostgreSQL since version 13.
--
-- Applied by scripts/db/migrate.py inside one transaction. Intended for a fresh
-- database (or one with no TradeX tables yet); existing objects fail loudly
-- rather than being altered. Apply 001_research_context_snapshots.sql next.

CREATE TABLE public.research_runs (
    run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    objective TEXT NOT NULL,
    universe JSONB NOT NULL DEFAULT '[]'::jsonb,
    timeframe VARCHAR(50) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    context_version INTEGER NOT NULL DEFAULT 1
        CHECK (context_version >= 1),

    CHECK (status IN (
        'CREATED',
        'COLLECTING',
        'RESEARCHING',
        'SYNTHESISING',
        'BUILDING',
        'VALIDATING',
        'APPROVAL_PENDING',
        'PAPER_ACTIVE',
        'LIVE_ACTIVE',
        'REJECTED',
        'REVISE',
        'STOPPED',
        'FAILED'
    ))
);

CREATE TABLE public.agent_findings (
    finding_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    run_id UUID NOT NULL
        REFERENCES public.research_runs(run_id)
        ON DELETE RESTRICT,

    agent_type VARCHAR(50) NOT NULL,

    claim TEXT NOT NULL,

    evidence_refs JSONB NOT NULL DEFAULT '[]'::jsonb,

    confidence NUMERIC(4,3)
        CHECK (confidence >= 0 AND confidence <= 1),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (agent_type IN (
        'HYPOTHESIS',
        'MARKET_REGIME',
        'SIGNAL_DISCOVERY',
        'RISK_RESEARCH',
        'EVENT_INTERPRETATION',
        'STRATEGY_CRITIC'
    ))
);

CREATE TABLE public.strategy_versions (
    strategy_id UUID NOT NULL DEFAULT gen_random_uuid(),

    version INTEGER NOT NULL DEFAULT 1
        CHECK (version >= 1),

    rules JSONB NOT NULL,

    parameters JSONB NOT NULL DEFAULT '{}'::jsonb,

    universe JSONB NOT NULL DEFAULT '[]'::jsonb,

    timeframe VARCHAR(50) NOT NULL,

    parent_version INTEGER,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (strategy_id, version),

    FOREIGN KEY (strategy_id, parent_version)
        REFERENCES public.strategy_versions (strategy_id, version)
        ON DELETE RESTRICT
);

CREATE TABLE public.experiments (
    experiment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    strategy_id UUID NOT NULL,
    strategy_version INTEGER NOT NULL,

    data_range JSONB NOT NULL DEFAULT '{}'::jsonb,

    config JSONB NOT NULL DEFAULT '{}'::jsonb,

    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,

    result JSONB NOT NULL DEFAULT '{}'::jsonb,

    code_version VARCHAR(100),
    model_version VARCHAR(100),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    FOREIGN KEY (strategy_id, strategy_version)
        REFERENCES public.strategy_versions (strategy_id, version)
        ON DELETE RESTRICT
);

CREATE TABLE public.deployments (
    deployment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    strategy_id UUID NOT NULL,
    strategy_version INTEGER NOT NULL,

    mode VARCHAR(20) NOT NULL DEFAULT 'PAPER',

    approval JSONB NOT NULL DEFAULT '{}'::jsonb,

    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',

    started_at TIMESTAMPTZ,
    stopped_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    FOREIGN KEY (strategy_id, strategy_version)
        REFERENCES public.strategy_versions (strategy_id, version)
        ON DELETE RESTRICT,

    CHECK (mode IN ('PAPER', 'LIVE')),

    CHECK (status IN (
        'PENDING',
        'ACTIVE',
        'STOPPED',
        'FAILED',
        'REJECTED'
    )),

    CHECK (
        stopped_at IS NULL
        OR started_at IS NULL
        OR stopped_at >= started_at
    )
);

CREATE TABLE public.trade_outcomes (
    decision_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    deployment_id UUID
        REFERENCES public.deployments(deployment_id)
        ON DELETE RESTRICT,

    order_fill_refs JSONB NOT NULL DEFAULT '[]'::jsonb,

    realised_outcome JSONB NOT NULL DEFAULT '{}'::jsonb,

    costs JSONB NOT NULL DEFAULT '{}'::jsonb,

    review_status VARCHAR(30) NOT NULL DEFAULT 'PENDING',

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (review_status IN (
        'PENDING',
        'REVIEWED',
        'NEEDS_FOLLOW_UP'
    ))
);
