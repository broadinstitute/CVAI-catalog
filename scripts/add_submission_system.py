"""One-off, idempotent migration adding the submission/moderation status system.

Adds a status column (pending/approved/rejected/hidden) plus submitter contact
fields to 'models', migrates the two models previously hidden via the
hardcoded excluded_models list in app.py into status='hidden', and indexes
the new column for the catalog's status filter.

Run once per database (local dev DB, then again against production):
    python scripts/add_submission_system.py
"""
import sqlite3
import os

DB_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))

LEGACY_HIDDEN_MODEL_IDS = (26, 30)  # previously app.py's hardcoded excluded_models


def existing_columns(cur, table):
    cur.execute(f'PRAGMA table_info({table})')
    return {row[1] for row in cur.fetchall()}


def main():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cols = existing_columns(cur, 'models')

    if 'status' not in cols:
        print("Adding models.status ...")
        cur.execute("ALTER TABLE models ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'")
    else:
        print("models.status already exists, skipping.")

    if 'submitter_name' not in cols:
        print("Adding models.submitter_name ...")
        cur.execute("ALTER TABLE models ADD COLUMN submitter_name TEXT")
    else:
        print("models.submitter_name already exists, skipping.")

    if 'submitter_email' not in cols:
        print("Adding models.submitter_email ...")
        cur.execute("ALTER TABLE models ADD COLUMN submitter_email TEXT")
    else:
        print("models.submitter_email already exists, skipping.")

    if 'admin_notes' not in cols:
        print("Adding models.admin_notes ...")
        cur.execute("ALTER TABLE models ADD COLUMN admin_notes TEXT")
    else:
        print("models.admin_notes already exists, skipping.")

    cur.execute("CREATE INDEX IF NOT EXISTS idx_models_status ON models(status)")

    placeholders = ','.join('?' * len(LEGACY_HIDDEN_MODEL_IDS))
    cur.execute(
        f"UPDATE models SET status = 'hidden' WHERE model_id IN ({placeholders}) AND status != 'hidden'",
        LEGACY_HIDDEN_MODEL_IDS
    )
    print(f"Set status='hidden' for model_id IN {LEGACY_HIDDEN_MODEL_IDS} ({cur.rowcount} row(s) updated).")

    con.commit()

    cur.execute("SELECT status, COUNT(*) FROM models GROUP BY status")
    print("\nCurrent status counts:")
    for status, count in cur.fetchall():
        print(f"  {status}: {count}")

    con.close()
    print("\nMigration complete.")


if __name__ == '__main__':
    main()
