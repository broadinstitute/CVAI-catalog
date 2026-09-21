"""One-off, idempotent migration adding database versioning.

Adds a 'db_meta' key/value table tracking two counters:
    version_minor - incremented every time a model becomes fully approved
                    (an INSERT with status='approved', or an UPDATE whose
                    status transitions into 'approved')
    version_patch - incremented on every other write to any content table;
                    reset to 0 whenever version_minor increments

Combined with an app-level major version (DB_VERSION_MAJOR env var, see
db.py), this gives a MAJOR.MINOR.PATCH version - e.g. "1.42.7" means major
release 1, 42 fully-added models, and 7 other database changes since the
last model was added.

The counters are maintained entirely by SQL triggers so every write path
(admin edits, bulk import, dataset/output edits, future code) is covered
automatically without needing to remember to bump anything in Python.

Run once per database (local dev DB, then again against production):
    python scripts/add_db_versioning.py
"""
import sqlite3
import os

DB_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))

# Every real content table except 'models' (which gets special-cased triggers
# below, since only it can trigger a minor-version bump) and the FTS virtual
# table + its shadow tables (which mirror 'models' and would double-count).
GENERIC_VERSIONED_TABLES = [
    'architecture_groups', 'architectures',
    'clinical_target_groups', 'clinical_targets',
    'dataset_demographics', 'datasets', 'demographic_dimensions',
    'framework_groups', 'frameworks',
    'license_groups', 'licenses',
    'metric_types',
    'modalities', 'modality_groups',
    'model_datasets', 'model_families', 'model_files', 'model_files_scraped',
    'model_modalities', 'model_papers', 'model_provenance',
    'outputs', 'papers', 'performance_metrics',
    'task_type_groups', 'task_types',
]


def table_exists(cur, name):
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))
    return cur.fetchone() is not None


def main():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    cur.execute('CREATE TABLE IF NOT EXISTS db_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')

    cur.execute("SELECT COUNT(*) FROM db_meta WHERE key = 'version_minor'")
    if cur.fetchone()[0] == 0:
        # Seed minor with the current count of approved models, so numbering
        # continues sensibly from "models added so far" rather than from 0.
        cur.execute("SELECT COUNT(*) FROM models WHERE status = 'approved'")
        approved_count = cur.fetchone()[0]
        cur.execute("INSERT INTO db_meta (key, value) VALUES ('version_minor', ?)", (str(approved_count),))
        cur.execute("INSERT INTO db_meta (key, value) VALUES ('version_patch', '0')")
        cur.execute("INSERT INTO db_meta (key, value) VALUES ('last_updated', datetime('now'))")
        print(f"Seeded db_meta: version_minor={approved_count}, version_patch=0")
    else:
        print("db_meta already seeded, skipping.")

    # --- models: special-cased triggers (can bump minor + reset patch) ---
    cur.executescript('''
        DROP TRIGGER IF EXISTS trg_ver_models_ins;
        CREATE TRIGGER trg_ver_models_ins AFTER INSERT ON models
        BEGIN
            UPDATE db_meta SET value = CASE WHEN NEW.status = 'approved'
                THEN CAST(value AS INTEGER) + 1 ELSE value END
                WHERE key = 'version_minor';
            UPDATE db_meta SET value = CASE WHEN NEW.status = 'approved'
                THEN '0' ELSE CAST(value AS INTEGER) + 1 END
                WHERE key = 'version_patch';
            UPDATE db_meta SET value = datetime('now') WHERE key = 'last_updated';
        END;

        DROP TRIGGER IF EXISTS trg_ver_models_upd;
        CREATE TRIGGER trg_ver_models_upd AFTER UPDATE ON models
        BEGIN
            UPDATE db_meta SET value = CASE WHEN NEW.status = 'approved' AND OLD.status != 'approved'
                THEN CAST(value AS INTEGER) + 1 ELSE value END
                WHERE key = 'version_minor';
            UPDATE db_meta SET value = CASE WHEN NEW.status = 'approved' AND OLD.status != 'approved'
                THEN '0' ELSE CAST(value AS INTEGER) + 1 END
                WHERE key = 'version_patch';
            UPDATE db_meta SET value = datetime('now') WHERE key = 'last_updated';
        END;

        DROP TRIGGER IF EXISTS trg_ver_models_del;
        CREATE TRIGGER trg_ver_models_del AFTER DELETE ON models
        BEGIN
            UPDATE db_meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'version_patch';
            UPDATE db_meta SET value = datetime('now') WHERE key = 'last_updated';
        END;
    ''')
    print("Installed versioning triggers on 'models'.")

    # --- every other content table: plain patch-bump triggers ---
    installed = 0
    for table in GENERIC_VERSIONED_TABLES:
        if not table_exists(cur, table):
            print(f"  (skipping '{table}', table not found)")
            continue
        for event, suffix in (('INSERT', 'ins'), ('UPDATE', 'upd'), ('DELETE', 'del')):
            trigger_name = f'trg_ver_{table}_{suffix}'
            cur.execute(f'DROP TRIGGER IF EXISTS {trigger_name}')
            cur.execute(f'''
                CREATE TRIGGER {trigger_name} AFTER {event} ON {table}
                BEGIN
                    UPDATE db_meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'version_patch';
                    UPDATE db_meta SET value = datetime('now') WHERE key = 'last_updated';
                END;
            ''')
            installed += 1
    print(f"Installed {installed} generic versioning triggers across {len(GENERIC_VERSIONED_TABLES)} tables.")

    con.commit()

    cur.execute("SELECT key, value FROM db_meta")
    print("\nCurrent db_meta:")
    for key, value in cur.fetchall():
        print(f"  {key}: {value}")

    con.close()
    print("\nMigration complete.")


if __name__ == '__main__':
    main()
