"""Restructure the FINAL template DB (cardio_catalog.db) for the broad->narrow
tag hierarchy.

- Clears the throw-away test instance rows (models/outputs/datasets/... ).
- Adds one broad "*_groups" table per filterable dimension.
- Rebuilds each narrow lookup table with a "*_group_id" FK + sort_order.
- Populates groups + narrow lookups from the shared taxonomy.

No scraped model data is loaded; this only defines the final schema + the
reference (lookup) rows the app needs to render filters.
"""
import sqlite3, sys, os

sys.path.insert(0, os.path.dirname(__file__))
import taxonomy as T

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO, "databases", "cardio_catalog.db")

# dimension -> (group_table, narrow_table, group_fk_col, narrow_pk)
DIMS = {
    "modality":        ("modality_groups",        "modalities",       "modality_group_id",        "modality_id"),
    "clinical_target": ("clinical_target_groups", "clinical_targets", "clinical_target_group_id", "clinical_target_id"),
    "task_type":       ("task_type_groups",       "task_types",       "task_type_group_id",       "task_type_id"),
    "architecture":    ("architecture_groups",    "architectures",    "architecture_group_id",    "architecture_id"),
    "framework":       ("framework_groups",       "frameworks",       "framework_group_id",       "framework_id"),
    "license":         ("license_groups",         "licenses",         "license_group_id",         "license_id"),
}

con = sqlite3.connect(DB)
con.execute("PRAGMA foreign_keys = OFF")
cur = con.cursor()

# ---- 1. clear the throw-away instance data (keep schema, FTS, triggers) ----
for tbl in ["performance_metrics", "outputs", "model_files", "model_datasets",
            "model_papers", "model_modalities", "dataset_demographics",
            "datasets", "papers", "models", "model_families"]:
    cur.execute(f"DELETE FROM {tbl}")

# ---- 2. drop old narrow lookups + any prior group tables -------------------
for dim, (gtbl, ntbl, gfk, npk) in DIMS.items():
    cur.execute(f"DROP TABLE IF EXISTS {ntbl}")
    cur.execute(f"DROP TABLE IF EXISTS {gtbl}")

# ---- 3. create broad-group tables -----------------------------------------
for dim, (gtbl, ntbl, gfk, npk) in DIMS.items():
    gpk = gtbl[:-1] + "_id" if gtbl.endswith("s") else gtbl + "_id"
    # explicit pk names: <group_fk_col> is the pk of its own table
    cur.execute(f"""
        CREATE TABLE {gtbl} (
            {gfk}       INTEGER PRIMARY KEY,
            name        TEXT NOT NULL UNIQUE,
            description TEXT,
            sort_order  INTEGER NOT NULL DEFAULT 0
        )""")

# ---- 4. recreate narrow lookup tables with a group FK ----------------------
cur.execute("""
    CREATE TABLE modalities (
        modality_id       INTEGER PRIMARY KEY,
        name              TEXT NOT NULL UNIQUE,
        description       TEXT,
        modality_group_id INTEGER REFERENCES modality_groups(modality_group_id),
        sort_order        INTEGER NOT NULL DEFAULT 0
    )""")
cur.execute("""
    CREATE TABLE clinical_targets (
        clinical_target_id       INTEGER PRIMARY KEY,
        name                     TEXT NOT NULL UNIQUE,
        clinical_target_group_id INTEGER REFERENCES clinical_target_groups(clinical_target_group_id),
        sort_order               INTEGER NOT NULL DEFAULT 0
    )""")
cur.execute("""
    CREATE TABLE task_types (
        task_type_id       INTEGER PRIMARY KEY,
        name               TEXT NOT NULL UNIQUE,
        description        TEXT,
        task_type_group_id INTEGER REFERENCES task_type_groups(task_type_group_id),
        sort_order         INTEGER NOT NULL DEFAULT 0
    )""")
cur.execute("""
    CREATE TABLE architectures (
        architecture_id       INTEGER PRIMARY KEY,
        name                  TEXT NOT NULL UNIQUE,
        description           TEXT,
        architecture_group_id INTEGER REFERENCES architecture_groups(architecture_group_id),
        sort_order            INTEGER NOT NULL DEFAULT 0
    )""")
cur.execute("""
    CREATE TABLE frameworks (
        framework_id       INTEGER PRIMARY KEY,
        name               TEXT NOT NULL UNIQUE,
        framework_group_id INTEGER REFERENCES framework_groups(framework_group_id),
        sort_order         INTEGER NOT NULL DEFAULT 0
    )""")
cur.execute("""
    CREATE TABLE licenses (
        license_id        INTEGER PRIMARY KEY,
        name              TEXT NOT NULL UNIQUE,
        spdx_id           TEXT,
        url               TEXT,
        is_open_source    INTEGER NOT NULL DEFAULT 0 CHECK (is_open_source IN (0,1)),
        allows_commercial INTEGER NOT NULL DEFAULT 0 CHECK (allows_commercial IN (0,1)),
        license_group_id  INTEGER REFERENCES license_groups(license_group_id),
        sort_order        INTEGER NOT NULL DEFAULT 0
    )""")

# ---- 5. populate group tables, capturing name -> group_id -----------------
group_id = {}   # (dim, group_name) -> id
for dim, (gtbl, ntbl, gfk, npk) in DIMS.items():
    for i, (gname, gdesc) in enumerate(T.groups_for(dim)):
        cur.execute(f"INSERT INTO {gtbl}({gfk}, name, description, sort_order) VALUES (?,?,?,?)",
                    (i + 1, gname, gdesc, i + 1))
        group_id[(dim, gname)] = i + 1

# ---- 6. populate narrow lookups -------------------------------------------
def narrow_desc(dim, idx):
    tup = T.TAXONOMY[dim]["tags"][idx]
    return tup[2] if len(tup) > 2 and dim != "license" else None

for dim in ("modality", "task_type", "architecture"):
    gtbl, ntbl, gfk, npk = DIMS[dim]
    for i, (tname, gname) in enumerate(T.tags_for(dim)):
        cur.execute(
            f"INSERT INTO {ntbl}({npk}, name, description, {gfk}, sort_order) VALUES (?,?,?,?,?)",
            (i + 1, tname, narrow_desc(dim, i), group_id[(dim, gname)], i + 1))

# clinical_targets (no description column)
gtbl, ntbl, gfk, npk = DIMS["clinical_target"]
for i, (tname, gname) in enumerate(T.tags_for("clinical_target")):
    cur.execute(
        f"INSERT INTO {ntbl}({npk}, name, {gfk}, sort_order) VALUES (?,?,?,?)",
        (i + 1, tname, group_id[("clinical_target", gname)], i + 1))

# frameworks (no description column)
gtbl, ntbl, gfk, npk = DIMS["framework"]
for i, (tname, gname) in enumerate(T.tags_for("framework")):
    cur.execute(
        f"INSERT INTO {ntbl}({npk}, name, {gfk}, sort_order) VALUES (?,?,?,?)",
        (i + 1, tname, group_id[("framework", gname)], i + 1))

# licenses (spdx + flags from taxonomy tuples)
gtbl, ntbl, gfk, npk = DIMS["license"]
for i, tup in enumerate(T.TAXONOMY["license"]["tags"]):
    name, gname, spdx, is_oss, comm = tup
    cur.execute(
        f"INSERT INTO {ntbl}({npk}, name, spdx_id, url, is_open_source, allows_commercial, {gfk}, sort_order)"
        f" VALUES (?,?,?,?,?,?,?,?)",
        (i + 1, name, spdx, None, is_oss, comm, group_id[("license", gname)], i + 1))

con.commit()

# ---- report ---------------------------------------------------------------
print("cardio_catalog.db restructured:\n")
for dim, (gtbl, ntbl, gfk, npk) in DIMS.items():
    ng = cur.execute(f"SELECT COUNT(*) FROM {gtbl}").fetchone()[0]
    nn = cur.execute(f"SELECT COUNT(*) FROM {ntbl}").fetchone()[0]
    print(f"  {dim:16s} {gtbl:26s} {ng} groups   {ntbl:18s} {nn} narrow tags")
print("\ninstance rows remaining in models:",
      cur.execute("SELECT COUNT(*) FROM models").fetchone()[0])

# integrity: every narrow tag has a valid group
con.execute("PRAGMA foreign_keys = ON")
fk = con.execute("PRAGMA foreign_key_check").fetchall()
print("foreign_key_check:", "OK" if not fk else fk)
con.close()
