"""One-off, idempotent migration adding models.short_description.

The catalog cards used to show the full 'description' paragraph. This adds a
separate ~2-sentence 'short_description' (the model's pipeline + what makes it
useful/unique, without repeating fields the card already shows) and fills it
from scripts/data/short_descriptions.json, keyed by model_key.

Only rows whose short_description is still empty are filled, so re-running
never clobbers edits made later through the admin panel. Pass --overwrite to
force the JSON values onto every matching model.

The whole backfill counts as ONE database change: the per-row version
triggers would otherwise bump version_patch once per model updated.

Run once per database (local dev DB, then again against production):
    python scripts/add_short_description.py [--overwrite]
"""
import json
import os
import sqlite3
import sys

DB_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))
DATA_PATH = os.path.join(os.path.dirname(__file__), 'data', 'short_descriptions.json')


def existing_columns(cur, table):
    cur.execute(f'PRAGMA table_info({table})')
    return {row[1] for row in cur.fetchall()}


def get_patch(cur):
    try:
        row = cur.execute("SELECT value FROM db_meta WHERE key = 'version_patch'").fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row else None


def main():
    overwrite = '--overwrite' in sys.argv

    with open(DATA_PATH, encoding='utf-8') as f:
        short_descriptions = json.load(f)

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    if 'short_description' not in existing_columns(cur, 'models'):
        print('Adding models.short_description ...')
        cur.execute('ALTER TABLE models ADD COLUMN short_description TEXT')
    else:
        print('models.short_description already exists, skipping ALTER.')

    patch_before = get_patch(cur)

    where_empty = '' if overwrite else " AND (short_description IS NULL OR TRIM(short_description) = '')"
    updated = 0
    for model_key, text in short_descriptions.items():
        cur.execute(
            f'UPDATE models SET short_description = ? WHERE model_key = ?{where_empty}',
            (text.strip(), model_key)
        )
        updated += cur.rowcount

    if patch_before is not None and updated:
        cur.execute("UPDATE db_meta SET value = ? WHERE key = 'version_patch'", (str(patch_before + 1),))

    con.commit()

    known_keys = {row[0] for row in cur.execute('SELECT model_key FROM models')}
    unknown = sorted(set(short_descriptions) - known_keys)
    cur.execute(
        "SELECT model_id, name, status FROM models "
        "WHERE short_description IS NULL OR TRIM(short_description) = '' ORDER BY model_id"
    )
    still_empty = cur.fetchall()
    con.close()

    print(f'Filled short_description on {updated} model(s).')
    if unknown:
        print(f'{len(unknown)} key(s) in the JSON matched no model: {unknown}')
    if still_empty:
        print(f'{len(still_empty)} model(s) still have no short description '
              '(catalog falls back to the full description):')
        for model_id, name, status in still_empty:
            print(f'  [{model_id}] {name} ({status})')

    print('\nMigration complete.')


if __name__ == '__main__':
    main()
