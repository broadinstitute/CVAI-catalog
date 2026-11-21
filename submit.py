import os
import re

from flask import Blueprint, render_template, request, redirect, url_for, abort

from db import get_connection
from security import generate_csrf_token, validate_csrf_token

submit_bp = Blueprint('submit', __name__)

OUTPUT_METRIC_FIELD_RE = re.compile(r'^output-(\d+)-metric-(\d+)-(\w+)$')
OUTPUT_FIELD_RE = re.compile(r'^output-(\d+)-(\w+)$')
DATASET_FIELD_RE = re.compile(r'^dataset-(\d+)-')
# Must match the CHECK constraints on model_datasets.role / eval_setting.
DATASET_ROLE_VALUES = ('pretrain', 'train', 'test')
EVAL_SETTING_VALUES = ('internal', 'temporal', 'external', 'unknown')


def load_taxonomy(cur):
    cur.execute('SELECT license_id AS id, name FROM licenses ORDER BY sort_order ASC, name ASC')
    licenses = cur.fetchall()

    cur.execute('SELECT architecture_id AS id, name FROM architectures ORDER BY sort_order ASC, name ASC')
    architectures = cur.fetchall()

    cur.execute('SELECT framework_id AS id, name FROM frameworks ORDER BY sort_order ASC, name ASC')
    frameworks = cur.fetchall()

    cur.execute('SELECT modality_id AS id, name FROM modalities ORDER BY sort_order ASC, name ASC')
    modalities = cur.fetchall()

    cur.execute('SELECT clinical_target_id AS id, name FROM clinical_targets ORDER BY sort_order ASC, name ASC')
    clinical_targets = cur.fetchall()

    cur.execute('SELECT task_type_id AS id, name FROM task_types ORDER BY sort_order ASC, name ASC')
    task_types = cur.fetchall()

    cur.execute('SELECT metric_type_id AS id, name FROM metric_types ORDER BY name ASC')
    metric_types = cur.fetchall()

    cur.execute("SELECT dataset_id AS id, name FROM datasets WHERE status = 'approved' ORDER BY name ASC")
    datasets = cur.fetchall()

    return {
        'licenses': licenses,
        'architectures': architectures,
        'frameworks': frameworks,
        'modalities': modalities,
        'clinical_targets': clinical_targets,
        'task_types': task_types,
        'metric_types': metric_types,
        'datasets': datasets,
    }


def slugify(text):
    text = (text or '').lower().strip()
    text = re.sub(r'[^a-z0-9]+', '-', text)
    return text.strip('-')


def generate_model_key(cur, name, creator_org):
    base = slugify(f'{name}-{creator_org}') if creator_org else slugify(name)
    if not base:
        base = 'model'

    candidate = base
    suffix = 2
    while True:
        cur.execute('SELECT 1 FROM models WHERE model_key = ?', (candidate,))
        if cur.fetchone() is None:
            return candidate
        candidate = f'{base}-{suffix}'
        suffix += 1


def parse_outputs(form):
    """Groups flat 'output-<i>-field' / 'output-<i>-metric-<j>-field' form keys
    into an ordered list of {fields, metrics} dicts."""
    grouped = {}
    for key in form:
        m = OUTPUT_METRIC_FIELD_RE.match(key)
        if m:
            output_idx, metric_idx, field = m.groups()
            output_idx, metric_idx = int(output_idx), int(metric_idx)
            entry = grouped.setdefault(output_idx, {'fields': {}, 'metrics': {}})
            entry['metrics'].setdefault(metric_idx, {})[field] = form[key].strip()
            continue

        m = OUTPUT_FIELD_RE.match(key)
        if m:
            output_idx, field = m.groups()
            output_idx = int(output_idx)
            entry = grouped.setdefault(output_idx, {'fields': {}, 'metrics': {}})
            entry['fields'][field] = form[key].strip()

    outputs = []
    for output_idx in sorted(grouped):
        entry = grouped[output_idx]
        metrics = [entry['metrics'][i] for i in sorted(entry['metrics'])]
        # Drop metric rows the user didn't actually fill in, or left an unparseable value in.
        metrics = [
            m for m in metrics
            if m.get('metric_type_id') and to_float_or_none(m.get('value')) is not None
        ]
        outputs.append({'fields': entry['fields'], 'metrics': metrics})

    # Drop output blocks with no task type and no clinical target selected.
    return [o for o in outputs if o['fields'].get('task_type_id') or o['fields'].get('clinical_target_id')]


def parse_role_links(form, prefix):
    """Per-role link details for one dataset block (one model_datasets row
    each). A role counts if it's checked in '<prefix>roles'; its subject count
    and notes come from '<prefix><role>_n_subjects_used' / '<prefix><role>_notes',
    and only the test link gets an eval setting ('<prefix>test_eval_setting')."""
    checked = set(form.getlist(prefix + 'roles'))
    links = []
    for role in DATASET_ROLE_VALUES:
        if role not in checked:
            continue
        n_used = to_int_or_none(form.get(f'{prefix}{role}_n_subjects_used'))
        eval_setting = form.get(f'{prefix}test_eval_setting') if role == 'test' else None
        links.append({
            'role': role,
            'n_subjects_used': n_used if n_used and n_used > 0 else None,  # column CHECKs n > 0
            'eval_setting': eval_setting if eval_setting in EVAL_SETTING_VALUES else None,
            'notes': (form.get(f'{prefix}{role}_notes') or '').strip() or None,
        })
    return links


def insert_dataset_links(cur, model_id, dataset_id, links):
    """Insert one model_datasets row per link (from parse_role_links)."""
    for link in links:
        cur.execute(
            'INSERT INTO model_datasets (model_id, dataset_id, role, eval_setting, n_subjects_used, notes) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (model_id, dataset_id, link['role'], link['eval_setting'], link['n_subjects_used'], link['notes'])
        )


def parse_datasets(form):
    """Groups flat 'dataset-<i>-field' form keys into an ordered list of
    dataset-usage entries, each either referencing an existing dataset_id or
    describing a brand new dataset to be created (pending review)."""
    indices = set()
    for key in form:
        m = DATASET_FIELD_RE.match(key)
        if m:
            indices.add(int(m.group(1)))

    datasets = []
    for i in sorted(indices):
        dataset_id_raw = form.get(f'dataset-{i}-dataset_id', '').strip()
        links = parse_role_links(form, f'dataset-{i}-')

        # model_datasets.role is NOT NULL, so a dataset with no role ticked can't be linked
        if not dataset_id_raw or not links:
            continue

        if dataset_id_raw == 'other':
            new_name = form.get(f'dataset-{i}-new_name', '').strip()
            if not new_name:
                continue  # incomplete "add new dataset" block, skip it
            datasets.append({
                'is_new': True,
                'links': links,
                'new_name': new_name,
                'new_source_url': form.get(f'dataset-{i}-new_source_url', '').strip() or None,
                'new_modality_id': to_int_or_none(form.get(f'dataset-{i}-new_modality_id')),
                'new_description': form.get(f'dataset-{i}-new_description', '').strip() or None,
                'n_subjects': to_int_or_none(form.get(f'dataset-{i}-new_n_subjects'))
            })
        else:
            dataset_id = to_int_or_none(dataset_id_raw)
            if dataset_id is not None:
                datasets.append({'is_new': False, 'links': links, 'dataset_id': dataset_id})

    return datasets


def to_int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@submit_bp.route('/submit', methods=['GET'])
def submit_form():
    submitted = request.args.get('submitted') == '1'

    con = get_connection()
    cur = con.cursor()
    taxonomy = load_taxonomy(cur)
    con.close()

    return render_template(
        'main/submit.jinja',
        title='Submit a Model',
        submitted=submitted,
        csrf_token=generate_csrf_token(),
        **taxonomy,
    )


@submit_bp.route('/submitted-test-page', methods=['GET'])
def submitted_test_page():
    submitted = True
    return render_template(
        'main/submit.jinja',
        title='Submit a Model',
        submitted=submitted,
        csrf_token=generate_csrf_token(),
    )


@submit_bp.route('/submit', methods=['POST'])
def submit_model():
    form = request.form

    # Honeypot: real users never fill this hidden field in.
    if form.get('website'):
        return redirect(url_for('submit.submit_form', submitted=1))

    if not validate_csrf_token(form.get('csrf_token')):
        abort(400, description='Invalid or expired form submission. Please try again.')

    name = form.get('name', '').strip()
    description = form.get('description', '').strip()
    short_description = form.get('short_description', '').strip()
    creator_org = form.get('creator_org', '').strip() or None
    
    confirmed = form.get('confirm_criteria') == 'on'
    
    weights_public = form.get('weights_public') == 'true'
    private_weight_just = form.get('private_weight_just', '').strip() or None
    admin_note = f'Submitter reason for private weights: "{private_weight_just}"' if private_weight_just else None
    # print(weights_public)
    code_url = form.get('code_url', '').strip()
    model_url = code_url if form.get('same_source') == 'on' else (form.get('model_url', '').strip() or None)
    
    license_id = to_int_or_none(form.get('license_id'))
    architecture_id = to_int_or_none(form.get('architecture_id'))
    paper_title = form.get('paper_title', '').strip() or None



    if not (name and description and short_description and creator_org and code_url and confirmed and paper_title and architecture_id and (((not weights_public) and admin_note) or (weights_public and model_url and license_id))):
        abort(400, description='Please fill in all required fields and confirm the acceptance criteria.')

    version = form.get('version', '').strip() or None

    architecture_detail = form.get('architecture_detail', '').strip() or None
    framework_id = to_int_or_none(form.get('framework_id'))

    num_parameters = to_int_or_none(form.get('num_parameters'))
    param_count_note = form.get('param_count_note', '').strip() or None

    training_datasets_raw = form.get('training_datasets_raw', '').strip() or None

    submitter_name = form.get('submitter_name', '').strip() or None
    submitter_email = form.get('submitter_email', '').strip() or None

    modality_ids = [mid for mid in (to_int_or_none(v) for v in form.getlist('modality_ids')) if mid]

    paper_authors = form.get('paper_authors', '').strip() or None
    paper_doi = form.get('paper_doi', '').strip() or None
    paper_url = form.get('paper_url', '').strip() or None
    paper_venue = form.get('paper_venue', '').strip() or None
    paper_year = to_int_or_none(form.get('paper_year'))

    outputs = parse_outputs(form)
    datasets = parse_datasets(form)

    con = get_connection()
    cur = con.cursor()

    try:
        _insert_submission(cur, name, version, creator_org, description, short_description, code_url, model_url,
                            license_id, architecture_id, architecture_detail, framework_id,
                            num_parameters, param_count_note, training_datasets_raw,
                            submitter_name, submitter_email, modality_ids,
                            paper_title, paper_authors, paper_doi, paper_url, paper_venue, paper_year,
                            outputs, datasets, admin_note)
    except Exception:
        con.rollback()
        con.close()
        abort(400, description='Could not save your submission. Please check your entries and try again.')

    con.commit()
    con.close()

    return redirect(url_for('submit.submit_form', submitted=1))


def _insert_submission(cur, name, version, creator_org, description, short_description, code_url, model_url,
                        license_id, architecture_id, architecture_detail, framework_id,
                        num_parameters, param_count_note, training_datasets_raw,
                        submitter_name, submitter_email, modality_ids,
                        paper_title, paper_authors, paper_doi, paper_url, paper_venue, paper_year,
                        outputs, datasets, admin_note):
    model_key = generate_model_key(cur, name, creator_org)

    cur.execute(
        'INSERT INTO models '
        '(name, version, creator_org, description, short_description, code_url, model_url, license_id, '
        ' architecture_id, architecture_detail, framework_id, num_parameters, param_count_note, '
        ' model_key, training_datasets_raw, status, submitter_name, submitter_email, admin_notes) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (name, version, creator_org, description, short_description, code_url, model_url, license_id,
         architecture_id, architecture_detail, framework_id, num_parameters, param_count_note,
         model_key, training_datasets_raw, 'pending', submitter_name, submitter_email, admin_note)
    )
    model_id = cur.lastrowid

    for modality_id in modality_ids:
        cur.execute(
            'INSERT INTO model_modalities (model_id, modality_id, role) VALUES (?, ?, ?)',
            (model_id, modality_id, 'input')
        )

    for dataset in datasets:
        if dataset['is_new']:
            cur.execute(
                'INSERT INTO datasets (name, source_url, modality_id, notes, status, n_subjects) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (
                    dataset['new_name'], dataset['new_source_url'],
                    dataset['new_modality_id'], dataset['new_description'], 
                    'pending', dataset['n_subjects']
                )
            )
            dataset_id = cur.lastrowid
        else:
            dataset_id = dataset['dataset_id']

        insert_dataset_links(cur, model_id, dataset_id, dataset['links'])

    if paper_title:
        cur.execute(
            'INSERT INTO papers (title, authors, doi, url, venue, year) VALUES (?, ?, ?, ?, ?, ?)',
            (paper_title, paper_authors, paper_doi, paper_url, paper_venue, paper_year)
        )
        paper_id = cur.lastrowid
        cur.execute(
            'INSERT INTO model_papers (model_id, paper_id, relationship) VALUES (?, ?, ?)',
            (model_id, paper_id, 'original')
        )

    for output in outputs:
        fields = output['fields']
        cur.execute(
            'INSERT INTO outputs (model_id, task_type_id, clinical_target_id, output_data_type, description) '
            'VALUES (?, ?, ?, ?, ?)',
            (
                model_id,
                to_int_or_none(fields.get('task_type_id')),
                to_int_or_none(fields.get('clinical_target_id')),
                fields.get('output_data_type') or None,
                fields.get('description') or None,
            )
        )
        output_id = cur.lastrowid

        for metric in output['metrics']:
            cur.execute(
                'INSERT INTO performance_metrics '
                '(output_id, metric_type_id, evaluation_kind, value, ci_low, ci_high, eval_dataset_label, source_url) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    output_id,
                    to_int_or_none(metric.get('metric_type_id')),
                    metric.get('evaluation_kind') or 'unknown',
                    to_float_or_none(metric.get('value')),
                    to_float_or_none(metric.get('ci_low')),
                    to_float_or_none(metric.get('ci_high')),
                    metric.get('eval_dataset_label') or None,
                    metric.get('source_url') or None,
                )
            )
