-- Optional profile details from the app's Account page (email, profession, company).
-- Run once on the live database BEFORE deploying the backend that serves /api/v1/users/profile.
-- Safe to run again (IF NOT EXISTS). The users table is not changed: the link lives only here.
-- A user has no row until they save details; every detail may be empty.

CREATE TABLE IF NOT EXISTS user_profiles (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    email       VARCHAR(255),
    profession  VARCHAR(50),
    company     VARCHAR(150),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
