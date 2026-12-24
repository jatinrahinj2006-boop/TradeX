from app.db.connection import get_connection


CREATE_RESEARCH_RUNS_TABLE = """
CREATE TABLE IF NOT EXISTS research_runs (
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
"""


CREATE_AGENT_FINDINGS_TABLE = """
CREATE TABLE IF NOT EXISTS agent_findings (
    finding_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    run_id UUID NOT NULL
        REFERENCES research_runs(run_id)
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
"""
CREATE_STRATEGY_VERSIONS_TABLE = """
CREATE TABLE IF NOT EXISTS strategy_versions (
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
        REFERENCES strategy_versions (strategy_id, version)
        ON DELETE RESTRICT
);
"""
CREATE_EXPERIMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS experiments (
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
        REFERENCES strategy_versions (strategy_id, version)
        ON DELETE RESTRICT
);
"""
CREATE_DEPLOYMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS deployments (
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
        REFERENCES strategy_versions (strategy_id, version)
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
"""
CREATE_TRADE_OUTCOMES_TABLE = """
CREATE TABLE IF NOT EXISTS trade_outcomes (
    decision_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    deployment_id UUID
        REFERENCES deployments(deployment_id)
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
"""

def create_tables():
    with get_connection() as connection:
        connection.execute(CREATE_RESEARCH_RUNS_TABLE)
        connection.execute(CREATE_AGENT_FINDINGS_TABLE)
        connection.execute(CREATE_STRATEGY_VERSIONS_TABLE)
        connection.execute(CREATE_EXPERIMENTS_TABLE)
        connection.execute(CREATE_DEPLOYMENTS_TABLE)
        connection.execute(CREATE_TRADE_OUTCOMES_TABLE)

    print("Research runs table is ready!")
    print("Agent findings table is ready!")
    print("Strategy versions table is ready!")
    print("Experiments table is ready!")
    print("Deployments table is ready!")
    print("Trade outcomes table is ready!")

if __name__ == "__main__":
    create_tables()