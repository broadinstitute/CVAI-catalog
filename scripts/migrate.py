"""Migrate all data from the verified (scraping) DB into the final cardio_catalog
schema, spreading flat rows across the normalized tables.

Design rules:
  * Never fabricate: unknown -> NULL. Only exact dataset-name matches become links.
  * Never mangle: the un-parseable training_datasets prose is preserved verbatim
    in models.training_datasets_raw; only tokens that EXACTLY equal a curated
    dataset name become model_datasets links.
  * Lossless extensions (user-approved): models.model_key/training_datasets_raw,
    model_provenance, performance_metrics.eval_dataset_label/source_url, and a
    'summary' value_type for narrative demographics.
"""
import sqlite3, os
from collections import defaultdict, OrderedDict

DBDIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "databases")
SRC = os.path.join(DBDIR, "claude verified - catalog_capture_verified_v3.db")
DST = os.path.join(DBDIR, "cardio_catalog.db")

src = sqlite3.connect(SRC)
src.row_factory = sqlite3.Row
dst = sqlite3.connect(DST)
dst.execute("PRAGMA foreign_keys = OFF")   # we control insert order ourselves

def tok(s, sep=';'):
    return [t.strip() for t in (s or '').split(sep) if t.strip()]

def ybool(v):
    if v is None: return None
    return 1 if str(v).strip().upper() == 'Y' else 0

# --------------------------------------------------------------------------
# 0. schema extensions
# --------------------------------------------------------------------------
existing_cols = {r[1] for r in dst.execute("PRAGMA table_info(models)")}
if "model_key" not in existing_cols:
    dst.execute("ALTER TABLE models ADD COLUMN model_key TEXT")
    dst.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_models_model_key ON models(model_key)")
if "training_datasets_raw" not in existing_cols:
    dst.execute("ALTER TABLE models ADD COLUMN training_datasets_raw TEXT")

pm_cols = {r[1] for r in dst.execute("PRAGMA table_info(performance_metrics)")}
if "eval_dataset_label" not in pm_cols:
    dst.execute("ALTER TABLE performance_metrics ADD COLUMN eval_dataset_label TEXT")
if "source_url" not in pm_cols:
    dst.execute("ALTER TABLE performance_metrics ADD COLUMN source_url TEXT")

dst.execute("""
    CREATE TABLE IF NOT EXISTS model_provenance (
        model_id            INTEGER PRIMARY KEY REFERENCES models(model_id) ON DELETE CASCADE,
        model_key           TEXT,
        source_type         TEXT,
        source_url_verified INTEGER CHECK (source_url_verified IN (0,1)),
        needs_review        INTEGER CHECK (needs_review IN (0,1)),
        scraped_by          TEXT,
        date_scraped        TEXT
    )""")

# rebuild dataset_demographics with 'summary' added to the value_type CHECK
dst.executescript("""
    DROP TABLE IF EXISTS dataset_demographics;
    CREATE TABLE dataset_demographics (
        demo_id       INTEGER PRIMARY KEY,
        dataset_id    INTEGER NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE,
        dimension_id  INTEGER NOT NULL REFERENCES demographic_dimensions(dimension_id),
        category      TEXT,
        value_type    TEXT NOT NULL
            CHECK (value_type IN ('percent','count','mean','median','sd','range','summary')),
        value_numeric REAL,
        value_text    TEXT,
        n_total       INTEGER
    );
    CREATE INDEX IF NOT EXISTS idx_demo_dataset   ON dataset_demographics(dataset_id);
    CREATE INDEX IF NOT EXISTS idx_demo_dimension ON dataset_demographics(dimension_id);
""")

# clear any prior migration attempt (keep lookups/taxonomy)
for t in ["performance_metrics", "outputs", "model_files", "model_datasets",
          "model_papers", "model_modalities", "model_provenance",
          "papers", "models", "model_families"]:
    dst.execute(f"DELETE FROM {t}")

# --------------------------------------------------------------------------
# lookup maps (name -> id) from the target
# --------------------------------------------------------------------------
def name_map(table, id_col):
    return {r[1]: r[0] for r in dst.execute(f"SELECT {id_col}, name FROM {table}")}

LIC  = name_map("licenses", "license_id")
ARCH = name_map("architectures", "architecture_id")
FW   = name_map("frameworks", "framework_id")
MOD  = name_map("modalities", "modality_id")
TASK = name_map("task_types", "task_type_id")
TGT  = name_map("clinical_targets", "clinical_target_id")
MT   = name_map("metric_types", "metric_type_id")
DIM  = name_map("demographic_dimensions", "dimension_id")

def need(m, k, what):
    if k is None or k == "":
        return None
    if k not in m:
        raise SystemExit(f"UNMAPPED {what}: {k!r}")
    return m[k]

# --------------------------------------------------------------------------
# 1. model_families
# --------------------------------------------------------------------------
fam_id = {}
fams = sorted({r["family"].strip() for r in src.execute("SELECT family FROM models")
               if r["family"] and r["family"].strip()})
for f in fams:
    cur = dst.execute("INSERT INTO model_families(name, description) VALUES (?,NULL)", (f,))
    fam_id[f] = cur.lastrowid

# --------------------------------------------------------------------------
# 2. datasets + dataset_demographics
# --------------------------------------------------------------------------
ds_id = {}   # dataset_name -> dataset_id
for r in src.execute("SELECT * FROM datasets"):
    cur = dst.execute("""INSERT INTO datasets
        (name, source_url, modality_id, n_subjects, collection_period, country,
         demographics_summary, demographics_completeness, notes)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (r["dataset_name"], r["source_url"], need(MOD, r["modality"], "dataset.modality"),
         r["n_subjects"], r["collection_period"], r["country"],
         r["demographics_summary"], r["demographics_completeness"], r["notes"]))
    did = cur.lastrowid
    ds_id[r["dataset_name"]] = did

    def demo(dim, value_type, category=None, num=None, text=None, n_total=None):
        dst.execute("""INSERT INTO dataset_demographics
            (dataset_id, dimension_id, category, value_type, value_numeric, value_text, n_total)
            VALUES (?,?,?,?,?,?,?)""",
            (did, DIM[dim], category, value_type, num, text, n_total))

    if r["pct_female"] is not None:
        demo("Sex", "percent", category="female", num=r["pct_female"], n_total=r["n_subjects"])
    if r["mean_age"] is not None:
        demo("Age", "mean", num=r["mean_age"], n_total=r["n_subjects"])
    if r["age_range"] and str(r["age_range"]).strip():
        demo("Age", "range", text=r["age_range"])
    if r["race_ethnicity_summary"] and r["race_ethnicity_summary"].strip():
        demo("Race / ethnicity", "summary", text=r["race_ethnicity_summary"])
    if r["device_vendor_summary"] and r["device_vendor_summary"].strip():
        demo("Device / vendor", "summary", text=r["device_vendor_summary"])

curated_names = set(ds_id)

# --------------------------------------------------------------------------
# 3. models + model_provenance
# --------------------------------------------------------------------------
model_id = {}   # model_key -> model_id
smodels = list(src.execute("SELECT * FROM models ORDER BY model_key"))
for i, r in enumerate(smodels, start=1):
    mk = r["model_key"]
    dst.execute("""INSERT INTO models
        (model_id, family_id, name, version, creator_org, description, source_url,
         license_id, architecture_id, architecture_detail, framework_id,
         num_parameters, param_count_note, date_added, model_key, training_datasets_raw)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (i, fam_id.get((r["family"] or "").strip()) if r["family"] else None,
         r["name"], r["version"], r["creator_org"], r["description"], r["source_url"],
         need(LIC, r["license"], "license"), need(ARCH, r["architecture"], "architecture"),
         r["architecture_detail"], need(FW, r["framework"], "framework"),
         None, None, r["date_scraped"], mk, r["training_datasets"]))
    model_id[mk] = i
    dst.execute("""INSERT INTO model_provenance
        (model_id, model_key, source_type, source_url_verified, needs_review, scraped_by, date_scraped)
        VALUES (?,?,?,?,?,?,?)""",
        (i, mk, r["source_type"], ybool(r["source_url_verified"]),
         ybool(r["needs_review"]), r["scraped_by"], r["date_scraped"]))

# --------------------------------------------------------------------------
# 4. model_modalities  (from the refined detailed modality tags)
# --------------------------------------------------------------------------
mm = 0
for r in src.execute("SELECT model_key, tag_value FROM model_tags WHERE dimension='modality'"):
    dst.execute("INSERT OR IGNORE INTO model_modalities(model_id, modality_id, role) VALUES (?,?, 'input')",
                (model_id[r["model_key"]], need(MOD, r["tag_value"], "modality tag")))
    mm += 1

# --------------------------------------------------------------------------
# 5. model_datasets  (train from training_datasets tokens; test from eval_dataset)
#    only EXACT matches to curated dataset names become links.
# --------------------------------------------------------------------------
md = 0
for r in src.execute("SELECT model_key, training_datasets FROM models"):
    for t in tok(r["training_datasets"]):
        if t in curated_names:
            dst.execute("INSERT OR IGNORE INTO model_datasets(model_id, dataset_id, role) VALUES (?,?, 'train')",
                        (model_id[r["model_key"]], ds_id[t]))
            md += 1
for r in src.execute("SELECT DISTINCT model_key, eval_dataset FROM metrics WHERE eval_dataset IS NOT NULL"):
    if r["eval_dataset"] in curated_names:
        dst.execute("INSERT OR IGNORE INTO model_datasets(model_id, dataset_id, role) VALUES (?,?, 'test')",
                    (model_id[r["model_key"]], ds_id[r["eval_dataset"]]))
        md += 1

# --------------------------------------------------------------------------
# 6. papers + model_papers  (dedup identical papers)
# --------------------------------------------------------------------------
paper_id = {}   # (title, doi, url, year) -> paper_id
mp = 0
for r in src.execute("SELECT model_key, paper_title, paper_doi, paper_url, paper_year FROM models"):
    title = (r["paper_title"] or "").strip()
    if not title:
        continue
    key = (title, r["paper_doi"], r["paper_url"], r["paper_year"])
    if key not in paper_id:
        cur = dst.execute(
            "INSERT INTO papers(title, authors, doi, url, venue, year) VALUES (?,NULL,?,?,NULL,?)",
            (title, r["paper_doi"], r["paper_url"], r["paper_year"]))
        paper_id[key] = cur.lastrowid
    dst.execute("INSERT OR IGNORE INTO model_papers(model_id, paper_id, relationship) VALUES (?,?, 'original')",
                (model_id[r["model_key"]], paper_id[key]))
    mp += 1

# --------------------------------------------------------------------------
# 7. model_files  (one row per weight file format)
# --------------------------------------------------------------------------
mf = 0
for r in src.execute("SELECT model_key, file_formats FROM models"):
    # file_formats may use ';' or ','; normalise both
    fmts = []
    raw = r["file_formats"] or ""
    for piece in raw.replace(',', ';').split(';'):
        piece = piece.strip()
        if piece and piece not in fmts:
            fmts.append(piece)
    for fmt in fmts:
        dst.execute("""INSERT INTO model_files(model_id, file_type, file_format, size_bytes, storage_path, checksum)
                       VALUES (?, 'weights', ?, NULL, NULL, NULL)""",
                    (model_id[r["model_key"]], fmt))
        mf += 1

# --------------------------------------------------------------------------
# 8. outputs  (metric-derived + tag-coverage) and 9. performance_metrics
# --------------------------------------------------------------------------
# gather metrics per model
metrics_by_model = defaultdict(list)
for r in src.execute("SELECT * FROM metrics"):
    metrics_by_model[r["model_key"]].append(r)

# model_tags task/target sets + primary
task_tags = defaultdict(list); tgt_tags = defaultdict(list)
task_primary = {}; tgt_primary = {}
for r in src.execute("SELECT model_key, dimension, tag_value, is_primary FROM model_tags WHERE dimension IN ('task_type','clinical_target')"):
    if r["dimension"] == "task_type":
        task_tags[r["model_key"]].append(r["tag_value"])
        if r["is_primary"]: task_primary[r["model_key"]] = r["tag_value"]
    else:
        tgt_tags[r["model_key"]].append(r["tag_value"])
        if r["is_primary"]: tgt_primary[r["model_key"]] = r["tag_value"]

def okey(label, task, target, dtype):
    return ((label or ""), task, target, dtype)

output_id = {}      # (model_key, label, task, target, dtype) -> output_id
n_out = 0; n_out_synth = 0
for mk in model_id:
    mid = model_id[mk]
    # ---- metric-derived outputs (group; coalesce unit) ----
    groups = OrderedDict()   # okey -> {unit}
    for m in metrics_by_model.get(mk, []):
        k = okey(m["output_label"], m["task_type"], m["clinical_target"], m["output_data_type"])
        g = groups.setdefault(k, {"unit": None})
        if g["unit"] is None and m["unit"]:
            g["unit"] = m["unit"]
    tasks_covered = {k[1] for k in groups}
    tgts_covered  = {k[2] for k in groups}
    for k, g in groups.items():
        label, task, target, dtype = k
        cur = dst.execute("""INSERT INTO outputs
            (model_id, task_type_id, clinical_target_id, output_data_type, unit, num_classes, vector_dim, description)
            VALUES (?,?,?,?,?,NULL,NULL,?)""",
            (mid, need(TASK, task, "metric task"), need(TGT, target, "metric target"),
             dtype, g["unit"], (label or None)))
        output_id[(mk,)+k] = cur.lastrowid
        n_out += 1

    # ---- tag-coverage outputs (ensure every task/target tag is represented) ----
    p_task = task_primary.get(mk)
    p_tgt  = tgt_primary.get(mk)
    synth = []
    for t in task_tags.get(mk, []):
        if t not in tasks_covered and p_tgt is not None:
            synth.append((t, p_tgt))
    for c in tgt_tags.get(mk, []):
        if c not in tgts_covered and p_task is not None:
            synth.append((p_task, c))
    seen = set()
    for task, target in synth:
        kk = okey(None, task, target, None)
        if kk in seen or (mk,)+kk in output_id:
            continue
        seen.add(kk)
        cur = dst.execute("""INSERT INTO outputs
            (model_id, task_type_id, clinical_target_id, output_data_type, unit, num_classes, vector_dim, description)
            VALUES (?,?,?,NULL,NULL,NULL,NULL,NULL)""",
            (mid, need(TASK, task, "tag task"), need(TGT, target, "tag target")))
        output_id[(mk,)+kk] = cur.lastrowid
        n_out += 1; n_out_synth += 1

# performance_metrics
n_pm = 0
for mk, ms in metrics_by_model.items():
    for m in ms:
        k = (mk,) + okey(m["output_label"], m["task_type"], m["clinical_target"], m["output_data_type"])
        oid = output_id[k]
        did = ds_id.get(m["eval_dataset"]) if m["eval_dataset"] in curated_names else None
        dst.execute("""INSERT INTO performance_metrics
            (output_id, metric_type_id, dataset_id, evaluation_kind, value, ci_low, ci_high,
             subgroup, notes, eval_dataset_label, source_url)
            VALUES (?,?,?,?,?,?,?,?,NULL,?,?)""",
            (oid, need(MT, m["metric_name"], "metric_name"), did, m["eval_kind"],
             m["value"], m["ci_low"], m["ci_high"], m["subgroup"], m["eval_dataset"], m["source_url"]))
        n_pm += 1

dst.commit()

print("MIGRATION COMPLETE")
print(f"  model_families      {len(fam_id)}")
print(f"  datasets            {len(ds_id)}")
print(f"  dataset_demographics{dst.execute('SELECT COUNT(*) FROM dataset_demographics').fetchone()[0]:>4}")
print(f"  models              {len(model_id)}")
print(f"  model_provenance    {dst.execute('SELECT COUNT(*) FROM model_provenance').fetchone()[0]}")
print(f"  model_modalities    {mm}")
print(f"  model_datasets      {md}")
print(f"  papers              {len(paper_id)}   model_papers {mp}")
print(f"  model_files         {mf}")
print(f"  outputs             {n_out}   (of which synthesized from tags: {n_out_synth})")
print(f"  performance_metrics {n_pm}")
