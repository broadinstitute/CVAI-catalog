"""Apply the broad->narrow taxonomy + per-model detailed tags to the VERIFIED DB.

Adds three tables (non-destructive; leaves original scraped columns intact):
  tag_groups     - broad, filterable categories per dimension
  tag_hierarchy  - narrow tag -> broad group mapping per dimension
  model_tags     - detailed per-model tags (>=1 narrow tag per dimension)

Also registers the handful of NEW narrow tag values into `vocab`.
"""
import sqlite3, sys, os

sys.path.insert(0, os.path.dirname(__file__))
import taxonomy as T

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO, "databases", "claude verified - catalog_capture_verified_v3.db")

con = sqlite3.connect(DB)
con.execute("PRAGMA foreign_keys = ON")
cur = con.cursor()

# ---- validation: every refinement references a real narrow tag ------------
for mk, dims in T.MODEL_TAG_REFINEMENTS.items():
    for dim, tags in dims.items():
        for tag in tags:
            T.group_of(dim, tag)   # raises if unknown

# ---- (re)create the three taxonomy tables ---------------------------------
cur.executescript("""
DROP TABLE IF EXISTS model_tags;
DROP TABLE IF EXISTS tag_hierarchy;
DROP TABLE IF EXISTS tag_groups;

CREATE TABLE tag_groups (
    dimension    TEXT NOT NULL,
    group_name   TEXT NOT NULL,
    description  TEXT,
    sort_order   INTEGER NOT NULL,
    PRIMARY KEY (dimension, group_name)
);

CREATE TABLE tag_hierarchy (
    dimension    TEXT NOT NULL,
    tag_value    TEXT NOT NULL,
    group_name   TEXT NOT NULL,
    description  TEXT,
    sort_order   INTEGER NOT NULL,
    PRIMARY KEY (dimension, tag_value),
    FOREIGN KEY (dimension, group_name) REFERENCES tag_groups(dimension, group_name)
);

CREATE TABLE model_tags (
    model_key   TEXT NOT NULL REFERENCES models(model_key) ON DELETE CASCADE,
    dimension   TEXT NOT NULL,
    tag_value   TEXT NOT NULL,
    is_primary  INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0,1)),
    PRIMARY KEY (model_key, dimension, tag_value),
    FOREIGN KEY (dimension, tag_value) REFERENCES tag_hierarchy(dimension, tag_value)
);
""")

# ---- populate tag_groups + tag_hierarchy ----------------------------------
for dim in T.dimensions():
    for i, (gname, gdesc) in enumerate(T.groups_for(dim)):
        cur.execute("INSERT INTO tag_groups VALUES (?,?,?,?)", (dim, gname, gdesc, i + 1))
    for i, tup in enumerate(T.TAXONOMY[dim]["tags"]):
        tname, gname = tup[0], tup[1]
        tdesc = tup[2] if len(tup) > 2 and dim != "license" else None
        cur.execute("INSERT INTO tag_hierarchy VALUES (?,?,?,?,?)",
                    (dim, tname, gname, tdesc, i + 1))

# ---- register NEW narrow tags into vocab (category == dimension name) ------
VOCAB_CATEGORY = {"modality": "modality", "clinical_target": "clinical_target"}
for dim in ("modality", "clinical_target"):
    for tname, _ in T.tags_for(dim):
        cur.execute("INSERT OR IGNORE INTO vocab(category, value) VALUES (?,?)",
                    (VOCAB_CATEGORY[dim], tname))

# ---- build detailed per-model tags ----------------------------------------
cur.execute("""SELECT model_key, input_modality, primary_clinical_target,
                      primary_task_type, architecture, framework, license
               FROM models""")
rows = cur.fetchall()
cols = ["input_modality", "primary_clinical_target", "primary_task_type",
        "architecture", "framework", "license"]

inserted = 0
for row in rows:
    mk = row[0]
    flat = dict(zip(cols, row[1:]))
    refine = T.MODEL_TAG_REFINEMENTS.get(mk, {})
    for col, dim in T.FLAT_COLUMN_TO_DIM.items():
        if dim in refine:
            tags = refine[dim]
        else:
            val = flat[col]
            if val is None or val == "":
                continue
            # flat value must be a known narrow tag for this dimension
            T.group_of(dim, val)
            tags = [val]
        for idx, tag in enumerate(tags):
            cur.execute(
                "INSERT INTO model_tags(model_key, dimension, tag_value, is_primary) VALUES (?,?,?,?)",
                (mk, dim, tag, 1 if idx == 0 else 0))
            inserted += 1

con.commit()

# ---- report ---------------------------------------------------------------
print(f"models processed : {len(rows)}")
print(f"model_tags rows  : {inserted}")
print(f"tag_groups rows  : {con.execute('SELECT COUNT(*) FROM tag_groups').fetchone()[0]}")
print(f"tag_hierarchy    : {con.execute('SELECT COUNT(*) FROM tag_hierarchy').fetchone()[0]}")
print("\nmulti-tag / refined models:")
for mk in T.MODEL_TAG_REFINEMENTS:
    got = con.execute(
        "SELECT dimension, group_concat(tag_value, ' | ') FROM model_tags "
        "WHERE model_key=? GROUP BY dimension ORDER BY dimension", (mk,)).fetchall()
    detail = "; ".join(f"{d}=[{v}]" for d, v in got)
    print(f"  {mk}: {detail}")
con.close()
