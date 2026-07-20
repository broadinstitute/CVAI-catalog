"""One-off, idempotent migration adding a moderation status to 'datasets'.

Mirrors the models.status column: existing datasets default to 'approved'
(they're already in use), while datasets proposed through a submission's
"add a new dataset" flow are inserted as 'pending' until an admin approves
the model that references them.

Run once per database (local dev DB, then again against production):
    python scripts/add_dataset_status.py
"""
import sqlite3
import os

DB_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))


def existing_columns(cur, table):
    cur.execute(f'PRAGMA table_info({table})')
    return {row[1] for row in cur.fetchall()}


def main():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cols = existing_columns(cur, 'datasets')

    if 'status' not in cols:
        print("Adding datasets.status ...")
        cur.execute("ALTER TABLE datasets ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'")
    else:
        print("datasets.status already exists, skipping.")

    cur.execute("CREATE INDEX IF NOT EXISTS idx_datasets_status ON datasets(status)")

    con.commit()

    cur.execute("SELECT status, COUNT(*) FROM datasets GROUP BY status")
    print("\nCurrent dataset status counts:")
    for status, count in cur.fetchall():
        print(f"  {status}: {count}")

    con.close()
    print("\nMigration complete.")


if __name__ == '__main__':
    main()
