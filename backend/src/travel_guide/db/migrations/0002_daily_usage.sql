-- The daily question cap (ADR 0008, 0015): one row per UTC day, holding only a count.
-- Never who asked or what.

CREATE TABLE daily_usage (
    day       date PRIMARY KEY,                       -- UTC
    questions integer NOT NULL CHECK (questions >= 0)
);
