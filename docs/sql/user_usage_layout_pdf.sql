-- Counts layout PDF downloads (GET /api/layouts/<project id>/documents/<file>) for the Free and Basic limit
-- of 5 in total (payments/services/limits.py). Pro users have 10 a day instead, counted in memory.
-- Run once on the live database BEFORE deploying the backend that serves the layout PDFs.
-- Safe to run again (IF NOT EXISTS). Existing rows start at 0.

ALTER TABLE user_usage ADD COLUMN IF NOT EXISTS layout_pdf_count INTEGER DEFAULT 0;
