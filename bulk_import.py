"""Admin bulk-import: turn an uploaded JSON file into rows across the models
schema (models, datasets, outputs, performance_metrics, papers, model_papers,
model_modalities, model_provenance), reusing/creating vocab rows as needed.

See docs/bulk_import_format.md for the JSON format this expects.

Everything is validated up front against the same connection's cursor before
any INSERTs happen for real rows; vocab rows (licenses/architectures/...) may
be created for real during validation (to hand back a usable id), but since
the whole call happens inside one DB transaction, the caller rolling back on
any error undoes those too. Nothing is committed here - the caller decides.
"""
from submit import (
    to_int_or_none, to_float_or_none, generate_model_key, insert_dataset_links,
    DATASET_ROLE_VALUES, EVAL_SETTING_VALUES,
)

MODEL_STATUS_VALUES = {'pending', 'approved', 'rejected', 'hidden'}
DATASET_STATUS_VALUES = {'pending', 'approved', 'rejected', 'hidden'}
OUTPUT_DATA_TYPES = {'probability', 'label', 'scalar', 'mask', 'vector', 'bbox', 'text'}
EVALUATION_KINDS = {'internal', 'external', 'unknown'}
PAPER_RELATIONSHIPS = {'original', 'validation', 'related'}
DEMOGRAPHICS_COMPLETENESS_VALUES = {'unknown', 'partial', 'full'}

# Describes each "vocab reference" field: which table it resolves against,
# whether that table hangs off a *_groups table, and which extra columns a
# creation object may set. Shared by resolve_ref() for every vocab kind.
VOCAB_SPECS = {
    'license': {
        'table': 'licenses', 'id_col': 'license_id',
        'group_table': 'license_groups', 'group_id_col': 'license_group_id',
        'extra_cols': ['spdx_id', 'url', 'is_open_source', 'allows_commercial',
                       'attribution_required', 'share_alike_required',
                       'modification_allowed', 'summary'],
        'bool_cols': {'is_open_source', 'allows_commercial', 'attribution_required',
                      'share_alike_required', 'modification_allowed'},
    },
    'architecture': {
        'table': 'architectures', 'id_col': 'architecture_id',
        'group_table': 'architecture_groups', 'group_id_col': 'architecture_group_id',
        'extra_cols': ['description'], 'bool_cols': set(),
    },
    'framework': {
        'table': 'frameworks', 'id_col': 'framework_id',
        'group_table': 'framework_groups', 'group_id_col': 'framework_group_id',
        'extra_cols': [], 'bool_cols': set(),
    },
    'modality': {
        'table': 'modalities', 'id_col': 'modality_id',
        'group_table': 'modality_groups', 'group_id_col': 'modality_group_id',
        'extra_cols': ['description'], 'bool_cols': set(),
    },
    'clinical_target': {
        'table': 'clinical_targets', 'id_col': 'clinical_target_id',
        'group_table': 'clinical_target_groups', 'group_id_col': 'clinical_target_group_id',
        'extra_cols': [], 'bool_cols': set(),
    },
    'task_type': {
        'table': 'task_types', 'id_col': 'task_type_id',
        'group_table': 'task_type_groups', 'group_id_col': 'task_type_group_id',
        'extra_cols': ['description'], 'bool_cols': set(),
    },
    'metric_type': {
        'table': 'metric_types', 'id_col': 'metric_type_id',
        'group_table': None, 'group_id_col': None,
        'extra_cols': ['higher_is_better', 'notes'], 'bool_cols': {'higher_is_better'},
    },
}


def resolve_ref(cur, kind, value, errors, ctx):
    """Resolves a vocab reference to an id, or None (appending to `errors`).

    `value` may be:
      - an int: must already exist in the table
      - a string: exact case-insensitive name match against an existing row
      - an object {"name": ..., "group": "...", ...extra fields...}: reused
        if a row with that name already exists (case-insensitive), else
        created (extra fields set the row's other columns; "group" names an
        existing *_groups row for tables that have one)
      - None: returns None (field left unset)
    """
    if value is None:
        return None

    spec = VOCAB_SPECS[kind]
    table, id_col = spec['table'], spec['id_col']

    if isinstance(value, bool):
        errors.append(f'{ctx}: "{kind}" must be an id, name, or object, not a boolean')
        return None

    if isinstance(value, int):
        row = cur.execute(f'SELECT 1 FROM {table} WHERE {id_col} = ?', (value,)).fetchone()
        if row is None:
            errors.append(f'{ctx}: unknown {kind} id {value}')
            return None
        return value

    if isinstance(value, str):
        row = cur.execute(f'SELECT {id_col} FROM {table} WHERE lower(name) = lower(?)', (value,)).fetchone()
        if row is None:
            group_hint = ' and "group"' if spec['group_table'] else ''
            errors.append(
                f'{ctx}: no existing {kind} named "{value}" '
                f'(pass an object with "name"{group_hint} to create one)'
            )
            return None
        return row[id_col]

    if isinstance(value, dict):
        name = (value.get('name') or '').strip()
        if not name:
            errors.append(f'{ctx}: {kind} object is missing "name"')
            return None

        row = cur.execute(f'SELECT {id_col} FROM {table} WHERE lower(name) = lower(?)', (name,)).fetchone()
        if row is not None:
            return row[id_col]  # reuse rather than duplicate

        cols, vals = ['name'], [name]

        if spec['group_table']:
            group_name = (value.get('group') or '').strip()
            if not group_name:
                errors.append(f'{ctx}: creating new {kind} "{name}" requires a "group"')
                return None
            grow = cur.execute(
                f'SELECT {spec["group_id_col"]} FROM {spec["group_table"]} WHERE lower(name) = lower(?)',
                (group_name,)
            ).fetchone()
            if grow is None:
                errors.append(f'{ctx}: unknown {kind} group "{group_name}"')
                return None
            cols.append(spec['group_id_col'])
            vals.append(grow[spec['group_id_col']])

        for col in spec['extra_cols']:
            if col in value and value[col] is not None:
                v = value[col]
                if col in spec['bool_cols']:
                    v = 1 if v else 0
                cols.append(col)
                vals.append(v)

        placeholders = ','.join(['?'] * len(vals))
        cur.execute(f'INSERT INTO {table} ({",".join(cols)}) VALUES ({placeholders})', vals)
        return cur.lastrowid

    errors.append(f'{ctx}: "{kind}" must be an id, name, or object')
    return None


def _validate_role_links(raw_roles, errors, ctx):
    """'roles' entries are either a bare role string or an object carrying the
    link-level fields: {"role", "n_subjects_used", "eval_setting", "notes"}.
    Returns link dicts in the shape submit.insert_dataset_links expects."""
    if not isinstance(raw_roles, list) or not raw_roles:
        errors.append(f'{ctx}: "roles" must be a non-empty list')
        return []
    links = []
    for r in raw_roles:
        item = {'role': r} if isinstance(r, str) else r
        if not isinstance(item, dict):
            errors.append(f'{ctx}: each role must be a string or an object')
            continue

        role = item.get('role')
        if role not in DATASET_ROLE_VALUES:
            errors.append(f'{ctx}: unknown dataset role "{role}" (expected one of {sorted(DATASET_ROLE_VALUES)})')
            continue
        if any(link['role'] == role for link in links):
            errors.append(f'{ctx}: role "{role}" listed twice')
            continue

        eval_setting = item.get('eval_setting')
        if eval_setting is not None and role != 'test':
            errors.append(f'{ctx}: "eval_setting" only applies to the "test" role')
            eval_setting = None
        elif eval_setting is not None and eval_setting not in EVAL_SETTING_VALUES:
            errors.append(f'{ctx}: invalid eval_setting "{eval_setting}" (expected one of {sorted(EVAL_SETTING_VALUES)})')
            eval_setting = None

        n_used = item.get('n_subjects_used')
        if n_used is not None and (to_int_or_none(n_used) is None or to_int_or_none(n_used) <= 0):
            errors.append(f'{ctx}: "n_subjects_used" must be a positive integer')
            n_used = None

        links.append({
            'role': role,
            'eval_setting': eval_setting,
            'n_subjects_used': to_int_or_none(n_used),
            'notes': item.get('notes') or None,
        })
    return links


def _build_dataset_plan(cur, item, index, errors, ctx):
    ctx = f'{ctx} datasets[{index}]'
    if not isinstance(item, dict):
        errors.append(f'{ctx}: must be an object')
        return None

    links = _validate_role_links(item.get('roles'), errors, ctx)

    raw_dataset_id = item.get('dataset_id')
    if raw_dataset_id is not None:
        dataset_id = to_int_or_none(raw_dataset_id)
        if dataset_id is None or cur.execute(
            'SELECT 1 FROM datasets WHERE dataset_id = ?', (dataset_id,)
        ).fetchone() is None:
            errors.append(f'{ctx}: unknown dataset_id {raw_dataset_id!r}')
            return None
        return {'is_new': False, 'dataset_id': dataset_id, 'links': links}

    name = (item.get('name') or '').strip()
    if not name:
        errors.append(f'{ctx}: must have either "dataset_id" or "name"')
        return None

    existing = cur.execute('SELECT dataset_id FROM datasets WHERE lower(name) = lower(?)', (name,)).fetchone()
    if existing is not None:
        return {'is_new': False, 'dataset_id': existing['dataset_id'], 'links': links}

    modality_id = resolve_ref(cur, 'modality', item.get('modality'), errors, ctx) if item.get('modality') is not None else None

    status = item.get('status') or 'approved'
    if status not in DATASET_STATUS_VALUES:
        errors.append(f'{ctx}: invalid status "{status}"')

    completeness = item.get('demographics_completeness')
    if completeness is not None and completeness not in DEMOGRAPHICS_COMPLETENESS_VALUES:
        errors.append(f'{ctx}: invalid demographics_completeness "{completeness}"')
        completeness = None

    return {
        'is_new': True,
        'name': name,
        'source_url': item.get('source_url') or None,
        'modality_id': modality_id,
        'n_subjects': to_int_or_none(item.get('n_subjects')),
        'country': item.get('country') or None,
        'collection_period': item.get('collection_period') or None,
        'demographics_summary': item.get('demographics_summary') or None,
        'demographics_completeness': completeness,
        'notes': item.get('notes') or None,
        'status': status,
        'links': links,
    }


def _build_metric_plan(cur, item, output_index, metric_index, num_datasets, errors, ctx):
    ctx = f'{ctx} outputs[{output_index}].metrics[{metric_index}]'
    if not isinstance(item, dict):
        errors.append(f'{ctx}: must be an object')
        return None

    if item.get('metric_type') is None:
        errors.append(f'{ctx}: missing "metric_type"')
        metric_type_id = None
    else:
        metric_type_id = resolve_ref(cur, 'metric_type', item.get('metric_type'), errors, ctx)

    value = to_float_or_none(item.get('value'))
    if value is None:
        errors.append(f'{ctx}: missing or non-numeric "value"')

    evaluation_kind = item.get('evaluation_kind') or 'unknown'
    if evaluation_kind not in EVALUATION_KINDS:
        errors.append(f'{ctx}: invalid evaluation_kind "{evaluation_kind}"')
        evaluation_kind = 'unknown'

    dataset_ref = None
    if 'dataset_index' in item and item['dataset_index'] is not None:
        di = item['dataset_index']
        if not isinstance(di, int) or isinstance(di, bool) or di < 0 or di >= num_datasets:
            errors.append(f'{ctx}: "dataset_index" {di!r} is out of range for this model\'s datasets list')
        else:
            dataset_ref = ('index', di)
    elif item.get('dataset_id') is not None:
        did = to_int_or_none(item.get('dataset_id'))
        if did is None or cur.execute('SELECT 1 FROM datasets WHERE dataset_id = ?', (did,)).fetchone() is None:
            errors.append(f'{ctx}: unknown dataset_id {item.get("dataset_id")!r}')
        else:
            dataset_ref = ('id', did)

    if metric_type_id is None or value is None:
        return None

    return {
        'metric_type_id': metric_type_id,
        'dataset_ref': dataset_ref,
        'evaluation_kind': evaluation_kind,
        'value': value,
        'ci_low': to_float_or_none(item.get('ci_low')),
        'ci_high': to_float_or_none(item.get('ci_high')),
        'subgroup': item.get('subgroup') or None,
        'notes': item.get('notes') or None,
        'eval_dataset_label': item.get('eval_dataset_label') or None,
        'source_url': item.get('source_url') or None,
    }


def _build_output_plan(cur, item, index, num_datasets, errors, ctx):
    ctx = f'{ctx} outputs[{index}]'
    if not isinstance(item, dict):
        errors.append(f'{ctx}: must be an object')
        return None

    task_type_id = resolve_ref(cur, 'task_type', item.get('task_type'), errors, ctx) if item.get('task_type') is not None else None
    clinical_target_id = resolve_ref(cur, 'clinical_target', item.get('clinical_target'), errors, ctx) if item.get('clinical_target') is not None else None
    description = (item.get('description') or '').strip() or None

    if task_type_id is None and clinical_target_id is None and not description:
        errors.append(f'{ctx}: needs at least one of "task_type", "clinical_target", or "description"')

    output_data_type = item.get('output_data_type')
    if output_data_type is not None and output_data_type not in OUTPUT_DATA_TYPES:
        errors.append(f'{ctx}: invalid output_data_type "{output_data_type}"')
        output_data_type = None

    metrics = []
    for m_idx, m_item in enumerate(item.get('metrics') or []):
        metric_plan = _build_metric_plan(cur, m_item, index, m_idx, num_datasets, errors, ctx)
        if metric_plan is not None:
            metrics.append(metric_plan)

    return {
        'task_type_id': task_type_id,
        'clinical_target_id': clinical_target_id,
        'output_data_type': output_data_type,
        'unit': item.get('unit') or None,
        'num_classes': to_int_or_none(item.get('num_classes')),
        'vector_dim': to_int_or_none(item.get('vector_dim')),
        'description': description,
        'metrics': metrics,
    }


def _build_paper_plan(item, errors, ctx):
    if item is None:
        return None
    ctx = f'{ctx} paper'
    if not isinstance(item, dict):
        errors.append(f'{ctx}: must be an object')
        return None

    title = (item.get('title') or '').strip()
    if not title:
        errors.append(f'{ctx}: missing "title"')
        return None

    relationship = item.get('relationship') or 'original'
    if relationship not in PAPER_RELATIONSHIPS:
        errors.append(f'{ctx}: invalid relationship "{relationship}"')
        relationship = 'original'

    return {
        'title': title,
        'authors': item.get('authors') or None,
        'doi': item.get('doi') or None,
        'url': item.get('url') or None,
        'venue': item.get('venue') or None,
        'year': to_int_or_none(item.get('year')),
        'relationship': relationship,
    }


def build_model_plan(cur, raw, index):
    """Validates one model object from the "models" array. Returns
    (plan, errors) - `plan` is None if `errors` is non-empty."""
    errors = []
    name_hint = raw.get('name') if isinstance(raw, dict) else None
    ctx = f'models[{index}]' + (f' "{name_hint}"' if name_hint else '')

    if not isinstance(raw, dict):
        return None, [f'{ctx}: must be an object']

    name = (raw.get('name') or '').strip()
    if not name:
        errors.append(f'{ctx}: missing required "name"')

    creator_org = (raw.get('creator_org') or '').strip() or None

    status = raw.get('status') or 'pending'
    if status not in MODEL_STATUS_VALUES:
        errors.append(f'{ctx}: invalid status "{status}" (expected one of {sorted(MODEL_STATUS_VALUES)})')
        status = 'pending'

    model_key = (raw.get('model_key') or '').strip() or None
    if model_key and cur.execute('SELECT 1 FROM models WHERE model_key = ?', (model_key,)).fetchone():
        errors.append(f'{ctx}: model_key "{model_key}" is already in use')

    license_id = resolve_ref(cur, 'license', raw.get('license'), errors, ctx)
    architecture_id = resolve_ref(cur, 'architecture', raw.get('architecture'), errors, ctx)
    framework_id = resolve_ref(cur, 'framework', raw.get('framework'), errors, ctx)

    modalities_raw = raw.get('modalities') or {}
    if not isinstance(modalities_raw, dict):
        errors.append(f'{ctx}: "modalities" must be an object with "input"/"output" lists')
        modalities_raw = {}
    input_modality_ids = [
        mid for mid in (
            resolve_ref(cur, 'modality', v, errors, f'{ctx} modalities.input')
            for v in (modalities_raw.get('input') or [])
        ) if mid is not None
    ]
    output_modality_ids = [
        mid for mid in (
            resolve_ref(cur, 'modality', v, errors, f'{ctx} modalities.output')
            for v in (modalities_raw.get('output') or [])
        ) if mid is not None
    ]

    datasets_raw = raw.get('datasets')
    if not isinstance(datasets_raw, list) or not datasets_raw:
        errors.append(f'{ctx}: "datasets" must be a non-empty list')
        datasets_raw = []
    dataset_plans = []
    for i, item in enumerate(datasets_raw):
        plan = _build_dataset_plan(cur, item, i, errors, ctx)
        if plan is not None:
            dataset_plans.append(plan)

    outputs_raw = raw.get('outputs')
    if not isinstance(outputs_raw, list) or not outputs_raw:
        errors.append(f'{ctx}: "outputs" must be a non-empty list')
        outputs_raw = []
    output_plans = []
    for i, item in enumerate(outputs_raw):
        plan = _build_output_plan(cur, item, i, len(dataset_plans), errors, ctx)
        if plan is not None:
            output_plans.append(plan)

    paper_plan = _build_paper_plan(raw.get('paper'), errors, ctx)

    provenance_raw = raw.get('provenance') or {}
    if not isinstance(provenance_raw, dict):
        errors.append(f'{ctx}: "provenance" must be an object')
        provenance_raw = {}
    provenance_plan = {
        'source_type': provenance_raw.get('source_type') or None,
        'source_url_verified': 1 if provenance_raw.get('source_url_verified') else 0,
        'needs_review': 0 if provenance_raw.get('needs_review') is False else 1,
        'scraped_by': provenance_raw.get('scraped_by') or None,
        'date_scraped': provenance_raw.get('date_scraped') or None,
    }

    if errors:
        return None, errors

    plan = {
        'name': name,
        'version': (raw.get('version') or '').strip() or None,
        'creator_org': creator_org,
        'description': raw.get('description') or None,
        'short_description': raw.get('short_description') or None,
        'description_raw': raw.get('description_raw') or None,
        'code_url': raw.get('code_url') or None,
        'model_url': raw.get('model_url') or None,
        'license_id': license_id,
        'architecture_id': architecture_id,
        'architecture_detail': raw.get('architecture_detail') or None,
        'framework_id': framework_id,
        'num_parameters': to_int_or_none(raw.get('num_parameters')),
        'param_count_note': raw.get('param_count_note') or None,
        'model_key': model_key,
        'training_datasets_raw': raw.get('training_datasets_raw') or None,
        'source_url': raw.get('source_url') or None,
        'status': status,
        'admin_notes': raw.get('admin_notes') or None,
        'input_modality_ids': input_modality_ids,
        'output_modality_ids': output_modality_ids,
        'datasets': dataset_plans,
        'outputs': output_plans,
        'paper': paper_plan,
        'provenance': provenance_plan,
    }
    return plan, []


def insert_model(cur, plan):
    model_key = plan['model_key'] or generate_model_key(cur, plan['name'], plan['creator_org'])

    cur.execute(
        'INSERT INTO models '
        '(name, version, creator_org, description, short_description, description_raw, code_url, model_url, '
        ' license_id, architecture_id, architecture_detail, framework_id, num_parameters, '
        ' param_count_note, model_key, training_datasets_raw, source_url, status, admin_notes) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            plan['name'], plan['version'], plan['creator_org'], plan['description'], plan['short_description'], plan['description_raw'],
            plan['code_url'], plan['model_url'], plan['license_id'], plan['architecture_id'],
            plan['architecture_detail'], plan['framework_id'], plan['num_parameters'],
            plan['param_count_note'], model_key, plan['training_datasets_raw'], plan['source_url'],
            plan['status'], plan['admin_notes'],
        )
    )
    model_id = cur.lastrowid

    for mid in plan['input_modality_ids']:
        cur.execute('INSERT INTO model_modalities (model_id, modality_id, role) VALUES (?, ?, ?)', (model_id, mid, 'input'))
    for mid in plan['output_modality_ids']:
        cur.execute('INSERT INTO model_modalities (model_id, modality_id, role) VALUES (?, ?, ?)', (model_id, mid, 'output'))

    dataset_ids_in_order = []
    for ds in plan['datasets']:
        if ds['is_new']:
            cur.execute(
                'INSERT INTO datasets (name, source_url, modality_id, n_subjects, country, collection_period, '
                '       demographics_summary, demographics_completeness, notes, status) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (ds['name'], ds['source_url'], ds['modality_id'], ds['n_subjects'], ds['country'],
                 ds['collection_period'], ds['demographics_summary'], ds['demographics_completeness'],
                 ds['notes'], ds['status'])
            )
            dataset_id = cur.lastrowid
        else:
            dataset_id = ds['dataset_id']

        dataset_ids_in_order.append(dataset_id)
        insert_dataset_links(cur, model_id, dataset_id, ds['links'])

    if plan['paper']:
        p = plan['paper']
        existing_paper_id = None
        if p['doi']:
            row = cur.execute('SELECT paper_id FROM papers WHERE lower(doi) = lower(?)', (p['doi'],)).fetchone()
            existing_paper_id = row['paper_id'] if row else None
        if existing_paper_id is None and p['url']:
            row = cur.execute('SELECT paper_id FROM papers WHERE lower(url) = lower(?)', (p['url'],)).fetchone()
            existing_paper_id = row['paper_id'] if row else None

        if existing_paper_id is not None:
            paper_id = existing_paper_id
        else:
            cur.execute(
                'INSERT INTO papers (title, authors, doi, url, venue, year) VALUES (?, ?, ?, ?, ?, ?)',
                (p['title'], p['authors'], p['doi'], p['url'], p['venue'], p['year'])
            )
            paper_id = cur.lastrowid

        cur.execute(
            'INSERT INTO model_papers (model_id, paper_id, relationship) VALUES (?, ?, ?)',
            (model_id, paper_id, p['relationship'])
        )

    for output in plan['outputs']:
        cur.execute(
            'INSERT INTO outputs (model_id, task_type_id, clinical_target_id, output_data_type, unit, '
            '       num_classes, vector_dim, description) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (model_id, output['task_type_id'], output['clinical_target_id'], output['output_data_type'],
             output['unit'], output['num_classes'], output['vector_dim'], output['description'])
        )
        output_id = cur.lastrowid

        for metric in output['metrics']:
            dataset_id = None
            if metric['dataset_ref']:
                ref_type, ref_value = metric['dataset_ref']
                dataset_id = dataset_ids_in_order[ref_value] if ref_type == 'index' else ref_value

            cur.execute(
                'INSERT INTO performance_metrics '
                '(output_id, metric_type_id, dataset_id, evaluation_kind, value, ci_low, ci_high, '
                ' subgroup, notes, eval_dataset_label, source_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (output_id, metric['metric_type_id'], dataset_id, metric['evaluation_kind'], metric['value'],
                 metric['ci_low'], metric['ci_high'], metric['subgroup'], metric['notes'],
                 metric['eval_dataset_label'], metric['source_url'])
            )

    prov = plan['provenance']
    cur.execute(
        'INSERT INTO model_provenance (model_id, model_key, source_type, source_url_verified, needs_review, '
        '       scraped_by, date_scraped) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (model_id, model_key, prov['source_type'], prov['source_url_verified'], prov['needs_review'],
         prov['scraped_by'], prov['date_scraped'])
    )

    return model_id, model_key


def run_bulk_import(cur, data):
    """Validates and (if valid) inserts every model in `data["models"]`.

    Does not commit or roll back - that's the caller's job, based on
    whether the returned "errors" list is empty. Everything runs against
    the given cursor's connection/transaction so a caller-side rollback
    undoes any vocab rows created during validation too.
    """
    if not isinstance(data, dict) or not isinstance(data.get('models'), list) or not data.get('models'):
        return {'errors': ['Top-level JSON must be an object with a non-empty "models" array.'], 'created': [], 'skipped': []}

    on_duplicate = data.get('on_duplicate', 'error')
    if on_duplicate not in ('error', 'skip', 'allow'):
        return {'errors': [f'Invalid "on_duplicate" value "{on_duplicate}" (must be "error", "skip", or "allow")'], 'created': [], 'skipped': []}

    errors = []
    skipped = []
    plans = []

    for i, raw_model in enumerate(data['models']):
        if not isinstance(raw_model, dict):
            errors.append(f'models[{i}]: must be an object')
            continue

        name = (raw_model.get('name') or '').strip()
        creator_org = (raw_model.get('creator_org') or '').strip() or None

        if name and on_duplicate != 'allow':
            candidates = cur.execute('SELECT model_id, creator_org FROM models WHERE lower(name) = lower(?)', (name,)).fetchall()
            dup = next(
                (c for c in candidates if (c['creator_org'] or '').strip().lower() == (creator_org or '').strip().lower()),
                None
            )
            if dup is not None:
                msg = f'models[{i}] "{name}": duplicate of existing model_id {dup["model_id"]} (same name + creator_org)'
                if on_duplicate == 'skip':
                    skipped.append(msg)
                else:
                    errors.append(msg)
                continue

        plan, model_errors = build_model_plan(cur, raw_model, i)
        if model_errors:
            errors.extend(model_errors)
        else:
            plans.append(plan)

    if errors:
        return {'errors': errors, 'created': [], 'skipped': skipped}

    created = []
    for plan in plans:
        model_id, model_key = insert_model(cur, plan)
        created.append((plan['name'], model_key, model_id))

    return {'errors': [], 'created': created, 'skipped': skipped}
