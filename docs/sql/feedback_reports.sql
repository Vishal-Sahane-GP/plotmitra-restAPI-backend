-- Problem reports, wrong land details and ideas from the app's Help & feedback
-- (POST /api/v1/feedback/report). Ratings ("Rate PlotMitra") stay in the existing `feedback` table.
-- Run once on the live database; safe to run again (IF NOT EXISTS). No existing table is changed.
-- Before this runs, the backend accepts reports but does not keep them.

CREATE TABLE IF NOT EXISTS feedback_reports (
    id                  SERIAL PRIMARY KEY,
    user_id             INTEGER REFERENCES users(id) ON DELETE SET NULL,
    mobile              VARCHAR(15),
    type                VARCHAR(10) NOT NULL CHECK (type IN ('problem', 'data', 'idea')),
    topic               VARCHAR(50),
    details             TEXT NOT NULL,
    source              VARCHAR(10),
    platform            VARCHAR(20),
    app_version         VARCHAR(20),
    user_agent          TEXT,
    screen              VARCHAR(20),
    language            VARCHAR(20),
    client_submitted_at TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS feedback_reports_created_at_idx ON feedback_reports (created_at DESC);
