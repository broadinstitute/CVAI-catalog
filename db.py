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
    """
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    if model_id is not None:
        where_clause, where_param = 'm.model_id = ?', model_id
    else:
        where_clause, where_param = 'm.model_key = ?', model_key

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

    # Datasets used, grouped so a dataset used for multiple roles (e.g. train + test)
    # appears once with all its roles collected together.
    cur.execute(
        'SELECT md.role, d.dataset_id, d.name, d.source_url, d.n_subjects, '
        '       d.country, d.collection_period, d.demographics_summary, '
        '       d.demographics_completeness, d.modality_id, '
        '       d.status, d.notes, mod.name AS modality_name '
        'FROM model_datasets md JOIN datasets d ON md.dataset_id = d.dataset_id '
        'LEFT JOIN modalities mod ON d.modality_id = mod.modality_id '
        'WHERE md.model_id = ? '
        'ORDER BY d.name ASC',
        (model_id,)
    )
    datasets = {}
    for row in cur.fetchall():
        ds = datasets.setdefault(row['dataset_id'], {
            'dataset_id': row['dataset_id'],
            'name': row['name'],
            'source_url': row['source_url'],
            'n_subjects': row['n_subjects'],
            'country': row['country'],
            'collection_period': row['collection_period'],
            'demographics_summary': row['demographics_summary'],
            'demographics_completeness': row['demographics_completeness'],
            'modality_id': row['modality_id'],
            'status': row['status'],
            'notes': row['notes'],
            'modality_name': row['modality_name'],
            'roles': [],
        })
        if row['role'] and row['role'] not in ds['roles']:
            ds['roles'].append(row['role'])
    datasets = list(datasets.values())

    # Outputs (what the model predicts) with any attached performance metrics.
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
    metrics_by_output = {}
    for row in cur.fetchall():
        metrics_by_output.setdefault(row['output_id'], []).append(dict(row))
    for output in outputs:
        output['metrics'] = metrics_by_output.get(output['output_id'], [])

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
        'datasets': datasets,
        'outputs': outputs,
        'files': files,
    }




def get_subject_sum(con, model_key=None, model_id=None):
    """Sum all the subjects from the training and pretraining datasets for a model
    """
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    if model_id is not None:
        where_clause, where_param = 'm.model_id = ?', model_id
    else:
        where_clause, where_param = 'm.model_key = ?', model_key

    cur.execute(
        f"SELECT d.dataset_id, d.n_subjects, md.role "
        f"FROM model_datasets md "
        f"JOIN datasets d ON md.dataset_id = d.dataset_id "
        f"JOIN models m ON md.model_id = m.model_id "
        f"WHERE {where_clause} "
        f"AND md.role IN ('train', 'pretrain')",
        (where_param,)
    )
    
    datasets = {}
    for row in cur.fetchall():
        ds = datasets.setdefault(row['dataset_id'], {
            'n_subjects': row['n_subjects'],
            'roles': []
        })
        if row['role'] and row['role'] not in ds['roles']:
            ds['roles'].append(row['role'])
            
    datasets_list = list(datasets.values())

    subject_sum = 0
    for dataset in datasets_list:
        if dataset['n_subjects']:
            subject_sum += dataset['n_subjects'] 

    return subject_sum