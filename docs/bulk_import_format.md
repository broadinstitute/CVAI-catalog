# Admin bulk import: JSON format

`POST /admin/bulk-import` (from the file input on the admin dashboard) accepts
a single JSON file describing one or more new models to add to the catalog.
Everything is validated first; if **any** model in the file has an error, the
**entire file is rejected and nothing is written** (all-or-nothing). Errors
are shown as flash messages on the dashboard listing every problem found, so
you can fix the file and re-upload.

This does not update existing models - it only inserts new ones. Use the
per-model "Edit" page in the admin dashboard for that.

## Top-level shape

```json
{
  "on_duplicate": "error",
  "models": [ { "...": "one model object, see below" } ]
}
```

- `models` (required): a non-empty array of model objects.
- `on_duplicate` (optional, default `"error"`): what to do when a model's
  `name` + `creator_org` (case-insensitive) already matches an existing
  model, regardless of status:
  - `"error"` - reject the whole file (default; safest).
  - `"skip"` - silently skip just that model, import everything else.
  - `"allow"` - import it anyway (you're intentionally adding a second
    entry with the same name/org, e.g. two model variants).

## Model object

```json
{
  "name": "ECGFounder",
  "version": "v1",
  "creator_org": "Some Lab",
  "short_description": "About two sentences shown on the catalog card: the pipeline and what makes the model useful.",
  "description": "Full description shown on the model page.",
  "description_raw": null,
  "code_url": "https://github.com/example/ecgfounder",
  "model_url": "https://huggingface.co/example/ecgfounder",
  "license": "MIT",
  "architecture": "Transformer",
  "architecture_detail": null,
  "framework": "PyTorch",
  "num_parameters": 12000000,
  "param_count_note": null,
  "training_datasets_raw": null,
  "source_url": null,
  "model_key": null,
  "status": "pending",
  "admin_notes": null,

  "modalities": { "input": ["12-lead ECG"], "output": [] },

  "datasets": [ { "...": "see Datasets" } ],
  "outputs":  [ { "...": "see Outputs & metrics" } ],
  "paper":    { "...": "see Paper" },
  "provenance": { "...": "see Provenance" }
}
```

Required fields: `name`, at least one entry in `datasets`, and at least one
entry in `outputs`. Everything else is optional and defaults to `NULL`/empty
as appropriate - **do not guess or make up a value to fill a field; leave it
out (or `null`) instead.** This mirrors the scraping brief: absence of code,
weights, license, etc. is not itself a problem, fabricated data is.

- `status` defaults to `"pending"` (matches the scraping brief - new
  additions should land as pending for review). Allowed values: `pending`,
  `approved`, `rejected`, `hidden`.
- `model_key` is auto-generated from `name` + `creator_org` if omitted
  (recommended - just let it auto-generate unless you have a reason not to).
- `license` is for the **model weights'** license, not the code's - see the
  "Vocabulary references" rules below for how license/architecture/framework
  license inference should (and shouldn't) work.

## Vocabulary references (`license`, `architecture`, `framework`, `modality`, `task_type`, `clinical_target`, `metric_type`)

Anywhere the format calls for one of these, you can pass:

1. **An integer** - an existing row's id (e.g. `"license": 4`). Fails if it
   doesn't exist.
2. **A string** - an existing row's `name`, matched case-insensitively (e.g.
   `"license": "MIT"`, `"architecture": "Transformer"`). Fails if no row with
   that name exists yet.
3. **An object** - look up by `name` (case-insensitive); if found, that
   existing row is reused (never duplicated). If not found, a new row is
   created. Tables that sit under a `*_groups` table (all of the above except
   `metric_type`) **require** a `"group"` field naming an existing broad
   group (also case-insensitive) to file the new entry under - e.g. a novel
   license that doesn't fit anywhere should use `"group": "Other"`. Extra
   fields set the new row's other columns:

   | kind               | extra fields (all optional)                                                                 |
   |--------------------|----------------------------------------------------------------------------------------------|
   | `license`          | `spdx_id`, `url`, `is_open_source` (bool), `allows_commercial` (bool), `attribution_required` (bool), `share_alike_required` (bool), `modification_allowed` (bool), `summary` |
   | `architecture`     | `description`                                                                                |
   | `framework`        | *(none)*                                                                                      |
   | `modality`         | `description`                                                                                |
   | `clinical_target`  | *(none)*                                                                                      |
   | `task_type`        | `description`                                                                                |
   | `metric_type`      | `higher_is_better` (bool, default true), `notes` — **no `group` needed**, this table is flat  |

   Example creating a new license:
   ```json
   "license": {
     "name": "Custom Research-Only License",
     "group": "Non-commercial / Research-only",
     "is_open_source": false,
     "url": "https://example.com/license.txt"
   }
   ```

Passing `null` (or omitting the field) leaves it unset.

## Modalities

```json
"modalities": {
  "input":  ["12-lead ECG"],
  "output": []
}
```

Each entry is a modality reference (see above). `input` is what the model
consumes, `output` is for models that generate a modality (e.g. image
synthesis) - most models only need `input`.

## Datasets

`datasets` is a non-empty array. Each entry either references an **existing**
dataset, or describes a **new** one (which is checked for a name collision
against existing datasets first, to avoid creating duplicates):

```json
{ "dataset_id": 17, "roles": ["train", "test"] }
```
```json
{
  "dataset_id": 42,
  "roles": [
    { "role": "train", "n_subjects_used": 8000 },
    { "role": "test", "n_subjects_used": 2000, "eval_setting": "internal" }
  ]
}
```
```json
{
  "name": "PTB-XL",
  "source_url": "https://physionet.org/content/ptb-xl/",
  "modality": "12-lead ECG",
  "n_subjects": 18885,
  "country": null,
  "collection_period": null,
  "demographics_summary": null,
  "demographics_completeness": "unknown",
  "notes": null,
  "status": "approved",
  "roles": ["train"]
}
```

- `roles` (required, non-empty): any of `pretrain`, `train`, `test`. List
  several if the same dataset serves multiple roles. Each entry is either the
  bare role name or an object with the details of how *this model* used the
  dataset (these live on the model-dataset link, not the dataset itself):
  - `n_subjects_used`: subjects actually used for this role, if only part of
    the dataset was used (the dataset's own `n_subjects` is its total size).
  - `eval_setting` (`test` only): `internal` (held-out split of the
    development data), `temporal` (same source, later time period),
    `external` (different site/population), or `unknown`. This drives the
    catalog's "Externally validated" filter.
  - `notes`: free text about this link.
- For a brand-new dataset: `name` is required; everything else is optional.
  `modality` is a modality reference (id/name/object, see above). `status`
  defaults to `"approved"` (an admin-driven import, unlike a public
  submission, doesn't need to flag its own datasets for review by default -
  set `"pending"` explicitly if you do want that). `demographics_completeness`
  must be one of `unknown`, `partial`, `full` if set.
- If `name` matches an existing dataset (case-insensitive), that dataset is
  reused instead of creating a duplicate - other new-dataset fields are
  ignored in that case.

## Outputs & metrics

`outputs` is a non-empty array. Each output needs at least one of
`task_type`, `clinical_target`, or `description`:

```json
{
  "task_type": "Classification",
  "clinical_target": "Atrial Fibrillation",
  "output_data_type": "probability",
  "unit": null,
  "num_classes": null,
  "vector_dim": null,
  "description": "AF detection probability",
  "metrics": [ { "...": "see below" } ]
}
```

- `output_data_type`, if set, must be one of: `probability`, `label`,
  `scalar`, `mask`, `vector`, `bbox`, `text`.
- `task_type` / `clinical_target` are vocabulary references (see above).

Each metric:

```json
{
  "metric_type": "AUROC",
  "value": 0.91,
  "ci_low": 0.89,
  "ci_high": 0.93,
  "evaluation_kind": "external",
  "subgroup": null,
  "notes": null,
  "eval_dataset_label": "Held-out UK Biobank cohort",
  "source_url": null,
  "dataset_index": 0
}
```

- `metric_type` (required, vocabulary reference) and `value` (required
  number) are the only mandatory fields. If there's no reported performance,
  just omit `metrics` (or leave it an empty list) rather than inventing one.
- `evaluation_kind` must be one of `internal`, `external`, `unknown` (default
  `unknown`).
- To point a metric at the actual dataset it was evaluated on: use
  `"dataset_index": N` to reference the Nth entry (0-based) of **this
  model's own `datasets` array** (handles the common case where the eval set
  is one of the datasets you already listed), or `"dataset_id": 17` to point
  at an existing dataset elsewhere in the catalog by id. If neither applies,
  just use the free-text `eval_dataset_label` and leave both out.

## Paper

Optional. Omit entirely if there's no associated paper - don't invent one.

```json
{
  "title": "ECGFounder: A foundation model for ECG analysis",
  "authors": "Jane Doe, John Smith",
  "doi": "10.1000/xyz123",
  "url": "https://arxiv.org/abs/xxxx.xxxxx",
  "venue": "arXiv",
  "year": 2024,
  "relationship": "original"
}
```

`relationship` is one of `original`, `validation`, `related` (default
`original`). If a paper with the same `doi` or `url` already exists in the
catalog, it's reused (linked to this model too) rather than duplicated.

## Provenance

Optional - if omitted, a default row is still created automatically
(`needs_review: true`, everything else `null`), since every model should have
a `model_provenance` entry.

```json
{
  "source_type": "web_scrape",
  "source_url_verified": true,
  "needs_review": true,
  "scraped_by": "gpt-5 candidate-discovery run 2026-09-19",
  "date_scraped": "2026-09-19"
}
```

## Full minimal example

```json
{
  "models": [
    {
      "name": "ECGFounder",
      "creator_org": "Some Lab",
      "description": "Foundation model for 12-lead ECG classification.",
      "code_url": "https://github.com/example/ecgfounder",
      "model_url": "https://huggingface.co/example/ecgfounder",
      "license": "MIT",
      "architecture": "Transformer",
      "framework": "PyTorch",
      "modalities": { "input": ["12-lead ECG"] },
      "datasets": [
        { "name": "MIMIC-IV-ECG", "modality": "12-lead ECG", "n_subjects": 800000, "roles": ["train"] }
      ],
      "outputs": [
        {
          "clinical_target": "Atrial Fibrillation",
          "output_data_type": "probability",
          "description": "AF detection probability",
          "metrics": [
            { "metric_type": "AUROC", "value": 0.94, "dataset_index": 0, "evaluation_kind": "internal" }
          ]
        }
      ],
      "paper": {
        "title": "ECGFounder: A foundation model for ECG analysis",
        "url": "https://arxiv.org/abs/xxxx.xxxxx",
        "year": 2024
      },
      "provenance": { "source_type": "web_scrape", "scraped_by": "candidate-discovery run" }
    }
  ]
}
```
