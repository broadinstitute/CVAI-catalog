# Catalog data / taxonomy scripts

Reproducible pipeline that builds the broad→narrow tag taxonomy and migrates the
scraped data into the final catalog schema. All scripts resolve paths relative to
the repo, so run them from anywhere:

```bash
python3 scripts/<script>.py
```

## Files

| File | Purpose |
|---|---|
| `taxonomy.py` | Single source of truth for the taxonomy: broad groups, narrow tags, and the per-model detailed-tag refinements. Imported by the others; not run directly. |
| `apply_verified.py` | Adds `tag_groups` / `tag_hierarchy` / `model_tags` (detailed per-model tags) to the **verified** scraping DB. Non-destructive to the scraped columns. Idempotent. |
| `apply_cardio.py` | Rebuilds the **final** DB's lookup tables with a broad `*_groups` layer + `*_group_id` FKs, and clears instance data. **Destructive** to model instance rows — run before `migrate.py`. |
| `migrate.py` | Copies all scraped data (models, datasets, metrics, papers, files, demographics) from the verified DB into the final normalized schema. Idempotent (clears instance tables first). |

## Order

```bash
python3 scripts/apply_verified.py   # 1. detailed tags into the verified DB
python3 scripts/apply_cardio.py     # 2. taxonomy + group schema into the final DB (wipes instance data)
python3 scripts/migrate.py          # 3. spread the scraped data across the final schema
```

## Databases (under `databases/`)

- `claude verified - catalog_capture_verified_v3.db` — scraping DB, source of truth for data.
- `cardio_catalog.db` — final DB the Flask app reads (`DATABASE_PATH`).

## Notes

- `migrate.py` adds lossless schema extensions: `models.model_key` (UNIQUE) + `models.training_datasets_raw`,
  a `model_provenance` table, `performance_metrics.eval_dataset_label` + `.source_url`, and a `'summary'`
  value_type on `dataset_demographics`.
- Nothing is fabricated: unknown → NULL; only exact dataset-name matches become links; un-parseable
  `training_datasets` prose is preserved verbatim in `models.training_datasets_raw`.
