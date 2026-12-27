-- Migration 002: Add username (User ID) column for ID + password login across all users.
-- Note: migrations.py conditionally executes ALTER TABLE users ADD COLUMN username TEXT
-- so repeated runs remain idempotent in SQLite.

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username COLLATE NOCASE);
