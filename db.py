"""Shared DB access, config, and model-assembly helpers.

Extracted out of app.py so the submission (submit.py) and admin (admin.py)
blueprints can reuse them without circular-importing app.py itself.
"""
import sqlite3
import os

DATABASE_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))

# MAJOR is a deliberate, manual decision (a real re-launch of the catalog), so
# it lives outside the database entirely - bump it by changing this env var.
DB_VERSION_MAJOR = os.environ.get('DB_VERSION_MAJOR', '1')

FLASK_ENV = os.environ.get('FLASK_ENV', 'production')

if FLASK_ENV == 'development':  # using backblaze b2 buckets in development
    KEY_ID = os.environ.get('B2_KEY_ID')
    APP_KEY = os.environ.get('B2_APP_KEY')
    BUCKET_NAME = os.environ.get('B2_BUCKET_NAME')
    BUCKET_ENDPOINT_URL = os.environ.get('B2_ENDPOINT_URL')
else:  # cloudflare r2 buckets in prod
    KEY_ID = os.environ.get('R2_KEY_ID')
    APP_KEY = os.environ.get('R2_APP_KEY')
    BUCKET_NAME = os.environ.get('R2_BUCKET_NAME')
    BUCKET_ENDPOINT_URL = os.environ.get('R2_ENDPOINT_URL')


def get_connection():
    con = sqlite3.connect(DATABASE_PATH)
    con.row_factory = sqlite3.Row
    return con


def get_db_version(con):
    """MAJOR.MINOR.PATCH version of the catalog database.

    MAJOR comes from the DB_VERSION_MAJOR env var (a manual, deliberate bump).
    MINOR/PATCH are maintained by SQL triggers (see scripts/add_db_versioning.py):
    MINOR counts fully-approved models, PATCH counts other changes since the
    last model was added. Returns None if the versioning migration hasn't
    been run against this database yet.
    """
    cur = con.cursor()
    try:
        cur.execute("SELECT key, value FROM db_meta WHERE key IN ('version_minor', 'version_patch', 'last_updated')")
    except sqlite3.OperationalError:
        return None

    meta = {row[0]: row[1] for row in cur.fetchall()}
    if 'version_minor' not in meta or 'version_patch' not in meta:
        return None

    return {
        'major': DB_VERSION_MAJOR,
        'minor': meta['version_minor'],
        'patch': meta['version_patch'],
        'updated_at': meta.get('last_updated'),
        'string': f"{DB_VERSION_MAJOR}.{meta['version_minor']}.{meta['version_patch']}",
    }



# Each filterable dimension is two-level: a broad "*_groups" table (what the
# user filters by) sits over a narrow lookup table (the detailed tags attached
# to models). Filtering by a broad group means "model carries some narrow tag
# belonging to that group".
FILTER_DIMENSIONS = [  # (group table, display name, color, group ref id, narrow table)
    ('modality_groups',        'Modality',        "#c8825e", 'modality_group_id',        'modalities'),
    ('clinical_target_groups', 'Disease / Trait', "#c3aa5a", 'clinical_target_group_id', 'clinical_targets'),
    ('task_type_groups',       'Task Type',       "#7cb06d", 'task_type_group_id',       'task_types'),
    ('architecture_groups',    'Architecture',    "#57aa9a", 'architecture_group_id',    'architectures'),
    ('framework_groups',       'Framework',       "#6c7ec2", 'framework_group_id',       'frameworks'),
    ('license_groups',         'License',         "#9d76c4", 'license_group_id',         'licenses'),
]

SLIDER_DIMENSIONS = [  # (name, display name, min val, max val)
    ('subjects', 'Subjects', 0, 5000000),
]

# Columns that exist directly on the 'models' table
DIRECT_COLUMNS = ['architecture_id', 'framework_id', 'license_id']

# Many-to-many narrow tags aren't linked to models via a table named after
# themselves - they go through a separate junction table.
JUNCTION_TABLES = {
    'modality_id': 'model_modalities',
    'clinical_target_id': 'outputs',
    'task_type_id': 'outputs',
}

# just translates to headings
DATA_GROUPS = [
    ('pretraining', 'Pretraining'),
    ('development', 'Development'),
    ('temporal', 'Temporal test'),
    ('external', 'External test'),
    ('test', 'Test (setting not classified)'),
]

# more translations
EVAL_LABELS = {
    'internal': 'Internal',
    'temporal': 'Temporal',
    'external': 'External',
    'unknown': 'Unclear',
    None: 'Unclassified',
}

# order that test datasets are listed in
EVAL_ORDER = {'internal': 0, 'temporal': 1, 'external': 2, 'unknown': 3, None: 4}

OUTPUT_TYPE_LABELS = {
    'probability': 'probability',
    'label': 'class label',
    'scalar': 'value',
    'mask': 'segmentation mask',
    'vector': 'embedding',
    'bbox': 'bounding boxes',
    'text': 'text',
}
 
UNSPECIFIED_COLUMN = 'unspecified'



# helpers

def _fmt_int(n):
    return f'{n:,}' if n is not None else None


def _format_metric(value, ci_low, ci_high):
    """Return (value_display, ci_display). Uses 2 decimals, or 3 if the CI would
    otherwise collapse to a single number (e.g. '0.84-0.84'); drops a CI that
    still collapses at 3 decimals."""
    if value is None:
        return None, None
    if ci_low is None or ci_high is None:
        return f'{value:.2f}', None
    for decimals in (2, 3):
        lo, hi = f'{ci_low:.{decimals}f}', f'{ci_high:.{decimals}f}'
        if lo != hi:
            return f'{value:.{decimals}f}', f'{lo}\u2013{hi}'
    return f'{value:.2f}', None
 
 
def _usage_text(roles, eval_setting):
    """One plain-language sentence describing how the model used a dataset."""
    has = set(roles)
    trained = has & {'train', 'pretrain'}
    if 'pretrain' in has and 'train' in has:
        base = 'Pretrained and fine-tuned on'
    elif 'pretrain' in has:
        base = 'Pretrained on'
    elif 'train' in has:
        base = 'Trained on'
    else:
        base = None
 
    if 'test' not in has:
        return f'{base} this data' if base else None
    if trained:
        if eval_setting == 'temporal':
            return f'{base} this data, then tested on a later time period'
        return f'{base} this data, then tested on held-out patients'
    return {
        'external': 'Tested only; not used in development',
        'temporal': 'Tested only; collected after development',
        'internal': 'Tested only; held-out data from the development population',
    }.get(eval_setting, 'Tested only')
 
 
def _data_group(roles, eval_setting):
    has = set(roles)
    if 'train' in has:
        return 'development'
    if 'test' in has and 'pretrain' in has:
        return 'development'
    if 'pretrain' in has:
        return 'pretraining'
    if eval_setting == 'external':
        return 'external'
    if eval_setting == 'temporal':
        return 'temporal'
    if eval_setting == 'internal':
        return 'development'
    return 'test'
 
 
def _output_labels(output):
    """display_name (what it predicts), type_label (task), detail (form/unit)."""
    display_name = output['target'] or output['task'] or 'Output'
    dtype = output['output_data_type']
    parts = []
    if dtype:
        parts.append(OUTPUT_TYPE_LABELS.get(dtype, dtype))
    if output['unit']:
        parts.append(output['unit'])
    if output['num_classes']:
        parts.append(f"{output['num_classes']} classes")
    if output['vector_dim']:
        parts.append(f"{output['vector_dim']}-dim")
    return display_name, output['task'], ' \u00b7 '.join(parts) or None
 

def _best_eval_level(datasets):
    settings = {ds['eval_setting'] for ds in datasets if 'test' in ds['roles']}
    for level in ('external', 'temporal', 'internal'):
        if level in settings:
            return level
    return 'unclassified' if any('test' in ds['roles'] for ds in datasets) else 'none'



def is_excluded_tag(name):
    # "Other" / "Unknown" tags are catch-all placeholders, not meaningful tags
    if not name:
        return True
    lname = name.lower()
    return lname.startswith('other') or 'unknown' in lname


def get_model_tags(con, cur, model_ids):
    if not model_ids:
        return {}

    dict_cur = con.cursor()
    dict_cur.row_factory = sqlite3.Row

    placeholders = ','.join(['?'] * len(model_ids))
    tags_by_model = {model_id: [] for model_id in model_ids}

    for group_table, display_name, color, group_ref_id, narrow_table in FILTER_DIMENSIONS:
        narrow_pk = group_ref_id.replace('_group_id', '_id')

        if narrow_pk in DIRECT_COLUMNS:
            dict_cur.execute(
                f'SELECT models.model_id AS model_id, {narrow_table}.name AS name, {narrow_table}.{group_ref_id} AS group_id '
                f'FROM models JOIN {narrow_table} ON models.{narrow_pk} = {narrow_table}.{narrow_pk} '
                f'WHERE models.model_id IN ({placeholders})',
                model_ids
            )
        else:
            junction_table = JUNCTION_TABLES[narrow_pk]
            dict_cur.execute(
                f'SELECT DISTINCT {junction_table}.model_id AS model_id, {narrow_table}.name AS name, {narrow_table}.{group_ref_id} AS group_id '
                f'FROM {junction_table} JOIN {narrow_table} ON {junction_table}.{narrow_pk} = {narrow_table}.{narrow_pk} '
                f'WHERE {junction_table}.model_id IN ({placeholders})',
                model_ids
            )

        for row in dict_cur.fetchall():
            if is_excluded_tag(row['name']):
                continue
            tags_by_model[row['model_id']].append({
                'name': row['name'],
                'color': color,
                'category': display_name,
                'group_table': group_table,
                'group_id': row['group_id'],
                'group_name': cur.execute(f'SELECT name FROM {group_table} WHERE {group_ref_id}={row["group_id"]}').fetchall()[0][0]
            })

    return tags_by_model


def get_model_paper_years(con, cur, model_ids):
    if not model_ids:
        return {}

    dict_cur = con.cursor()
    dict_cur.row_factory = sqlite3.Row

    placeholders = ','.join(['?'] * len(model_ids))
    dict_cur.execute(
        'SELECT model_papers.model_id AS model_id, MIN(papers.year) AS year '
        'FROM model_papers JOIN papers ON model_papers.paper_id = papers.paper_id '
        f'WHERE model_papers.model_id IN ({placeholders}) '
        'GROUP BY model_papers.model_id',
        model_ids
    )

    return {row['model_id']: row['year'] for row in dict_cur.fetchall()}


def get_model_detail(con, model_key=None, model_id=None):
    """Assemble everything shown on a single model's page into one dict.
 
    Looks the model up by model_key or model_id (exactly one must be given).
    Returns None if no model matches.
 
    Template-facing keys:
      model, paper, files            normal stuff
      input_modalities               list of modality names (model inputs)
      outputs                        list; each has display_name, type_label, detail,
                                     description, metrics (raw, unchanged shape)
      datasets                       flat list (backwards compatible) with roles plus
                                     link-level fields; see below
      data_groups                    [{key, label, datasets: [...]}] non-empty only,
                                     in page order
      performance                    {columns, rows, has_unspecified, is_empty}
      eval_level                     'external' | 'temporal' | 'internal' |
                                     'unclassified' | 'none'
    """
    if (model_key is None) == (model_id is None):
        raise ValueError('Pass exactly one of model_key or model_id')
 
    cur = con.cursor()
    cur.row_factory = sqlite3.Row  # scoped to this cursor; doesn't change the caller's connection
 
    if model_id is not None:
        where_clause, where_param = 'm.model_id = ?', model_id
    else:
        where_clause, where_param = 'm.model_key = ?', model_key

    # license stuff and other general model bits
    cur.execute(
        'SELECT m.*, '
        '       l.name AS license_name, l.spdx_id AS license_spdx, l.url AS license_url, '
        '       l.is_open_source AS license_open, l.allows_commercial AS license_commercial, '
        '       l.attribution_required AS license_attribution, l.share_alike_required AS license_share_alike, '
        '       l.modification_allowed AS license_modification, l.summary AS license_summary, '
        '       a.name AS architecture_name, '
        '       f.name AS framework_name, '
        '       fam.name AS family_name, fam.description AS family_description '
        'FROM models m '
        'LEFT JOIN licenses l        ON m.license_id = l.license_id '
        'LEFT JOIN architectures a   ON m.architecture_id = a.architecture_id '
        'LEFT JOIN frameworks f      ON m.framework_id = f.framework_id '
        'LEFT JOIN model_families fam ON m.family_id = fam.family_id '
        f'WHERE {where_clause}',
        (where_param,)
    )
    model = cur.fetchone()
    if model is None:
        return None
 
    model_id = model['model_id']
 
    # Paper: it's a many-to-many, but every model currently has exactly one linked
    # paper, so we surface a single paper (preferring the 'original' relationship).
    cur.execute(
        'SELECT p.*, mp.relationship '
        'FROM model_papers mp JOIN papers p ON mp.paper_id = p.paper_id '
        'WHERE mp.model_id = ? '
        "ORDER BY CASE mp.relationship WHEN 'original' THEN 0 WHEN 'validation' THEN 1 ELSE 2 END, p.year DESC "
        'LIMIT 1',
        (model_id,)
    )
    paper = cur.fetchone()
 
    cur.execute(
        'SELECT mo.name FROM model_modalities mm '
        'JOIN modalities mo ON mm.modality_id = mo.modality_id '
        "WHERE mm.model_id = ? AND mm.role = 'input' "
        'ORDER BY mo.modality_id',
        (model_id,)
    )
    input_modalities = [r['name'] for r in cur.fetchall()]
 
    # Datasets: one entry per dataset, with every role this model used it in.
    # Link-level columns are aliased so they don't collide with dataset columns
    # (both tables have `notes`).
    cur.execute(
        'SELECT md.role, md.eval_setting, md.n_subjects_used, md.notes AS link_notes, '
        '       d.dataset_id, d.name, d.source_url, d.n_subjects, '
        '       d.country, d.collection_period, d.demographics_summary, '
        '       d.demographics_completeness, d.modality_id, '
        '       d.status, d.notes AS dataset_notes, mod.name AS modality_name '
        'FROM model_datasets md JOIN datasets d ON md.dataset_id = d.dataset_id '
        'LEFT JOIN modalities mod ON d.modality_id = mod.modality_id '
        'WHERE md.model_id = ? '
        "ORDER BY CASE md.role WHEN 'pretrain' THEN 0 WHEN 'train' THEN 1 ELSE 2 END, d.name ASC",
        (model_id,)
    )
    by_id = {}
    for row in cur.fetchall():
        ds = by_id.setdefault(row['dataset_id'], {
            'dataset_id': row['dataset_id'],
            'anchor': f"dataset-{row['dataset_id']}",
            'name': row['name'],
            'source_url': row['source_url'],
            'n_subjects': row['n_subjects'],
            'country': row['country'],
            'collection_period': row['collection_period'],
            'demographics_summary': row['demographics_summary'],
            'demographics_completeness': row['demographics_completeness'],
            'modality_id': row['modality_id'],
            'status': row['status'],
            'notes': row['dataset_notes'],
            'modality_name': row['modality_name'],
            'roles': [],
            'links': {},            # role -> {n_subjects_used, notes, eval_setting}
            'eval_setting': None,   # from the test link, if any
            'n_used_development': None,
            'n_used_test': None,
        })
        role = row['role']
        if role not in ds['roles']:
            ds['roles'].append(role)
        ds['links'][role] = {
            'n_subjects_used': row['n_subjects_used'],
            'notes': row['link_notes'],
            'eval_setting': row['eval_setting'],
        }
        if role == 'test':
            ds['eval_setting'] = row['eval_setting']
            ds['n_used_test'] = row['n_subjects_used']
        elif role == 'train' or (role == 'pretrain' and ds['n_used_development'] is None):
            ds['n_used_development'] = row['n_subjects_used']
 
    datasets = list(by_id.values())
    for ds in datasets:
        ds['group'] = _data_group(ds['roles'], ds['eval_setting'])
        ds['usage_text'] = _usage_text(ds['roles'], ds['eval_setting'])
        ds['eval_label'] = EVAL_LABELS[ds['eval_setting']] if 'test' in ds['roles'] else None
        ds['n_used_development_display'] = _fmt_int(ds['n_used_development'])
        ds['n_used_test_display'] = _fmt_int(ds['n_used_test'])
        ds['n_subjects_display'] = _fmt_int(ds['n_subjects'])
 
    data_groups = []
    for key, label in DATA_GROUPS:
        members = [ds for ds in datasets if ds['group'] == key]
        if members:
            data_groups.append({'key': key, 'label': label, 'datasets': members})
 
    # ------------------------------------------------------------------ #
    # Outputs (what the model predicts) with any attached performance metrics.
    # ------------------------------------------------------------------ #
    cur.execute(
        'SELECT o.output_id, o.task_type_id, o.clinical_target_id, tt.name AS task, ct.name AS target, '
        '       o.output_data_type, o.unit, o.num_classes, o.vector_dim, o.description '
        'FROM outputs o '
        'LEFT JOIN task_types tt      ON o.task_type_id = tt.task_type_id '
        'LEFT JOIN clinical_targets ct ON o.clinical_target_id = ct.clinical_target_id '
        'WHERE o.model_id = ? '
        'ORDER BY o.output_id ASC',
        (model_id,)
    )
    outputs = [dict(row) for row in cur.fetchall()]
 
    cur.execute(
        'SELECT o.output_id, pm.metric_id, pm.metric_type_id, mt.name AS metric, '
        '       mt.higher_is_better, '
        '       pm.value, pm.ci_low, pm.ci_high, pm.dataset_id AS eval_dataset_id, '
        '       pm.evaluation_kind, pm.eval_dataset_label, pm.subgroup, '
        '       pm.notes AS metric_notes, pm.source_url AS metric_source_url '
        'FROM performance_metrics pm '
        'JOIN outputs o        ON pm.output_id = o.output_id '
        'JOIN metric_types mt  ON pm.metric_type_id = mt.metric_type_id '
        'WHERE o.model_id = ? '
        'ORDER BY pm.metric_id ASC',
        (model_id,)
    )
    metrics = [dict(row) for row in cur.fetchall()]
    for m in metrics:
        m['value_display'], m['ci_display'] = _format_metric(m['value'], m['ci_low'], m['ci_high'])
 
    metrics_by_output = {}
    for m in metrics:
        metrics_by_output.setdefault(m['output_id'], []).append(m)
    for output in outputs:
        output['display_name'], output['type_label'], output['detail'] = _output_labels(output)
        output['metrics'] = metrics_by_output.get(output['output_id'], [])
    # Clinical targets are coarse (e.g. two 'Valvular disease' outputs); disambiguate by task.
    name_counts = {}
    for output in outputs:
        name_counts[output['display_name']] = name_counts.get(output['display_name'], 0) + 1
    for output in outputs:
        if name_counts[output['display_name']] > 1 and output['type_label']:
            output['display_name'] = f"{output['display_name']} ({output['type_label'].lower()})"
 
    # ------------------------------------------------------------------ #
    # Performance table: rows = output x metric (x subgroup), columns = test
    # datasets. Column keys are strings so templates can do row.cells.get(col.key).
    # ------------------------------------------------------------------ #
    columns = {}
    for ds in datasets:
        if 'test' in ds['roles']:
            columns[f"d{ds['dataset_id']}"] = {
                'key': f"d{ds['dataset_id']}",
                'dataset_id': ds['dataset_id'],
                'name': ds['name'],
                'anchor': ds['anchor'],
                'eval_setting': ds['eval_setting'],
                'eval_label': ds['eval_label'],
                'n_display': ds['n_used_test_display'],
            }
    for m in metrics:
        if m['eval_dataset_id'] is None:
            key = UNSPECIFIED_COLUMN
            if key not in columns:
                columns[key] = {'key': key, 'dataset_id': None, 'name': 'Dataset not specified',
                                'anchor': None, 'eval_setting': None, 'eval_label': None,
                                'n_display': None}
        else:
            key = f"d{m['eval_dataset_id']}"
            if key not in columns:  # metric on a dataset without a test link (data issue)
                ds = by_id.get(m['eval_dataset_id'])
                setting = m['evaluation_kind'] if m['evaluation_kind'] in ('internal', 'external') else None
                columns[key] = {'key': key, 'dataset_id': m['eval_dataset_id'],
                                'name': ds['name'] if ds else (m['eval_dataset_label'] or 'Unknown dataset'),
                                'anchor': ds['anchor'] if ds else None,
                                'eval_setting': setting, 'eval_label': EVAL_LABELS[setting],
                                'n_display': None}
        m['column_key'] = key

    # Only keep test datasets that actually have metrics reported on them.
    used_keys = {m['column_key'] for m in metrics}
    column_list = sorted(
        (c for c in columns.values() if c['key'] in used_keys),
        key=lambda c: (c['key'] == UNSPECIFIED_COLUMN, EVAL_ORDER.get(c['eval_setting'], 4), c['name'] or ''),
    )
 
    rows = []
    output_order = {o['output_id']: i for i, o in enumerate(outputs)}
    output_by_id = {o['output_id']: o for o in outputs}
    row_index = {}
    for m in sorted(metrics, key=lambda m: (output_order.get(m['output_id'], 0), m['metric_type_id'])):
        rkey = (m['output_id'], m['metric_type_id'], m['subgroup'])
        if rkey not in row_index:
            out = output_by_id.get(m['output_id'], {})
            row_index[rkey] = {
                'output_id': m['output_id'],
                'output_name': out.get('display_name'),
                'metric': m['metric'],
                'higher_is_better': m['higher_is_better'],
                'subgroup': m['subgroup'],
                'cells': {},   # column_key -> list of metric dicts (usually one)
            }
            rows.append(row_index[rkey])
        row_index[rkey]['cells'].setdefault(m['column_key'], []).append(m)
 
    # Mark the first row of each output so templates can render a group header / rowspan.
    prev = None
    for r in rows:
        r['first_for_output'] = r['output_id'] != prev
        prev = r['output_id']
    for r in rows:
        r['output_row_count'] = sum(1 for x in rows if x['output_id'] == r['output_id'])
 
    performance = {
        'columns': column_list,
        'rows': rows,
        'has_unspecified': UNSPECIFIED_COLUMN in columns,
        'is_empty': not rows,
    }
 
    # Downloadable files (weights, scripts, etc.) - powers the download section.
    cur.execute(
        'SELECT file_type, file_format, size_bytes, storage_path '
        'FROM model_files WHERE model_id = ? ORDER BY file_id ASC',
        (model_id,)
    )
    files = [dict(row) for row in cur.fetchall()]
    for file in files:
        file['download_link'] = f'/catalog/{model["model_key"]}/download'
 
    return {
        'model': model,
        'paper': paper,
        'input_modalities': input_modalities,
        'outputs': outputs,
        'datasets': datasets,
        'data_groups': data_groups,
        'performance': performance,
        'eval_level': _best_eval_level(datasets),
        'files': files,
    }



def get_model_eval_levels(con, model_ids):
    """Map each model id to its best eval level ('external' | 'temporal' |
    'internal' | 'unclassified' | 'none'), same rules as _best_eval_level.
    Only test links matter for this, so we only pull those.
    """
    if not model_ids:
        return {}

    dict_cur = con.cursor()
    dict_cur.row_factory = sqlite3.Row

    placeholders = ','.join(['?'] * len(model_ids))
    dict_cur.execute(
        'SELECT md.model_id AS model_id, md.dataset_id AS dataset_id, md.eval_setting AS eval_setting '
        'FROM model_datasets md JOIN datasets d ON md.dataset_id = d.dataset_id '
        f"WHERE md.role = 'test' AND md.model_id IN ({placeholders})",
        model_ids
    )

    # rebuild the per-dataset shape _best_eval_level expects, so both paths share one ranking
    datasets_by_model = {model_id: [] for model_id in model_ids}
    for row in dict_cur.fetchall():
        datasets_by_model[row['model_id']].append({'roles': ['test'], 'eval_setting': row['eval_setting']})

    return {model_id: _best_eval_level(datasets) for model_id, datasets in datasets_by_model.items()}


def get_best_eval_level(con, model_id=None):
    """Get verification status of a single model from model id
    """
    if model_id is None:
        raise ValueError('Pass exactly one model_id')
    return get_model_eval_levels(con, [model_id])[model_id]





def get_model_subject_sums(con, model_ids):
    """Map each model id to the number of subjects it was developed on
    (train + pretrain links), 0 if unknown.

    Counts come from the link (model_datasets.n_subjects_used, i.e. how much of
    the dataset this model actually used), falling back to the dataset's total
    n_subjects when the link doesn't record one. A dataset used for both
    pretraining and training is only counted once (the larger of the two).
    """
    if not model_ids:
        return {}

    dict_cur = con.cursor()
    dict_cur.row_factory = sqlite3.Row

    placeholders = ','.join(['?'] * len(model_ids))
    dict_cur.execute(
        'SELECT model_id, SUM(n) AS subject_sum FROM ('
        '    SELECT md.model_id AS model_id, MAX(COALESCE(md.n_subjects_used, d.n_subjects)) AS n '
        '    FROM model_datasets md JOIN datasets d ON md.dataset_id = d.dataset_id '
        f"    WHERE md.role IN ('train', 'pretrain') AND md.model_id IN ({placeholders}) "
        '    GROUP BY md.model_id, md.dataset_id'
        ') GROUP BY model_id',
        model_ids
    )

    sums = {model_id: 0 for model_id in model_ids}
    for row in dict_cur.fetchall():
        sums[row['model_id']] = row['subject_sum'] or 0
    return sums


# How much each piece of recorded information is worth when ranking models by
# data completeness. This is about how well-documented a model is in the
# catalog, NOT how well it performs, so metric values are never looked at.
DATA_SCORE_WEIGHTS = {
    'subjects': 2.0,        # training/pretraining subject count recorded
    'metrics': 2.0,         # at least one performance metric recorded
    'metric_cis': 0.5,      # ...and at least one of them has a confidence interval
    'license': 2.0,         # a real license (not missing / "Other" / unknown)
    'weights': 1.5,         # model weights are reachable
    'code': 1.0,            # code is reachable
    'framework': 0.5,       # framework recorded
}
EVAL_LEVEL_SCORES = {'external': 2.0, 'temporal': 1.5, 'internal': 1.0, 'unclassified': 0.5}


def get_model_metric_counts(con, model_ids):
    """Map model id -> (number of performance metrics, number of them with a CI).
    Models with no metrics are absent from the result."""
    if not model_ids:
        return {}
    placeholders = ','.join(['?'] * len(model_ids))
    return {
        row[0]: (row[1], row[2]) for row in con.execute(
            'SELECT o.model_id, COUNT(*), SUM(pm.ci_low IS NOT NULL AND pm.ci_high IS NOT NULL) '
            'FROM performance_metrics pm JOIN outputs o ON pm.output_id = o.output_id '
            f'WHERE o.model_id IN ({placeholders}) GROUP BY o.model_id',
            model_ids
        )
    }


def get_model_test_subject_sums(con, model_ids):
    """Map each model id to the number of subjects it was tested on, 0 if unknown.

    A dataset the model only tested on counts its link n_subjects_used, falling
    back to the dataset's total. A dataset the model ALSO trained/pretrained on
    is a held-out split, so it only counts when the link records a number -
    the dataset total would overstate it.
    """
    if not model_ids:
        return {}
    placeholders = ','.join(['?'] * len(model_ids))
    rows = con.execute(
        'SELECT t.model_id, SUM(CASE WHEN dev.dataset_id IS NULL '
        '                            THEN COALESCE(t.n_subjects_used, d.n_subjects) '
        '                            ELSE t.n_subjects_used END) '
        'FROM model_datasets t JOIN datasets d ON t.dataset_id = d.dataset_id '
        'LEFT JOIN (SELECT DISTINCT model_id, dataset_id FROM model_datasets '
        "           WHERE role IN ('train', 'pretrain')) dev "
        '       ON dev.model_id = t.model_id AND dev.dataset_id = t.dataset_id '
        f"WHERE t.role = 'test' AND t.model_id IN ({placeholders}) "
        'GROUP BY t.model_id',
        model_ids
    )
    sums = {model_id: 0 for model_id in model_ids}
    for model_id, total in rows:
        sums[model_id] = total or 0
    return sums


def get_model_data_scores(con, models, eval_levels, subject_sums):
    """Map each model id to a data-completeness score (higher = more/better
    information recorded). Takes the models' rows plus the already-computed
    eval levels and subject sums so the catalog doesn't query them twice."""
    if not models:
        return {}

    metric_info = get_model_metric_counts(con, [model['model_id'] for model in models])
    license_names = dict(con.execute('SELECT license_id, name FROM licenses'))

    w = DATA_SCORE_WEIGHTS
    scores = {}
    for model in models:
        model_id = model['model_id']
        n_metrics, n_with_ci = metric_info.get(model_id, (0, 0))
        license_name = license_names.get(model['license_id'])

        score = EVAL_LEVEL_SCORES.get(eval_levels.get(model_id), 0)
        score += w['subjects'] if subject_sums.get(model_id) else 0
        score += w['metrics'] if n_metrics else 0
        score += w['metric_cis'] if n_with_ci else 0
        score += w['license'] if license_name and not is_excluded_tag(license_name) else 0
        score += w['weights'] if model['model_url'] else 0
        score += w['code'] if model['code_url'] else 0
        score += w['framework'] if model['framework_id'] else 0
        scores[model_id] = score
    return scores


def get_subject_sum(con, model_key=None, model_id=None):
    """Development subject count for a single model (see get_model_subject_sums)
    """
    if (model_key is None) == (model_id is None):
        raise ValueError('Pass exactly one of model_key or model_id')
    if model_id is None:
        row = con.execute('SELECT model_id FROM models WHERE model_key = ?', (model_key,)).fetchone()
        if row is None:
            return 0
        model_id = row[0]
    return get_model_subject_sums(con, [model_id])[model_id]