-- Apply manually as schema owner after public.research_runs exists.
CREATE TABLE public.research_context_snapshots (
    run_id UUID NOT NULL REFERENCES public.research_runs(run_id) ON DELETE RESTRICT,
    context_version INTEGER NOT NULL CHECK (context_version >= 1),
    schema_version INTEGER NOT NULL CHECK (schema_version >= 1),
    payload BYTEA NOT NULL CHECK (octet_length(payload) > 0),
    payload_sha256 BYTEA NOT NULL CHECK (octet_length(payload_sha256) = 32),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, context_version)
);
