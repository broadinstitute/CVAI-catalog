"""Find the approved model with the highest total subject count.

Run from the project root so `db` is importable:
    python scripts/highest_subject_count.py
"""
import sqlite3
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import DATABASE_PATH, get_subject_sum

con = sqlite3.connect(DATABASE_PATH)
con.row_factory = sqlite3.Row
cur = con.cursor()

cur.execute("SELECT model_id, name FROM models WHERE status = 'approved'")
models = cur.fetchall()

best = None
for model in models:
    total = get_subject_sum(con, model_id=model['model_id'])
    if best is None or total > best[1]:
        best = (model['name'], total, model['model_id'])

print(f"{best[0]} (model_id {best[2]}): {best[1]:,} subjects")
