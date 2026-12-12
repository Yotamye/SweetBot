ALTER TABLE glucose_segment
    ADD COLUMN source TEXT NOT NULL DEFAULT 'daily' CHECK (source IN ('daily', 'weekly'));
