import os
import re
import json
import pathlib
import hashlib
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse

import boto3
from botocore.client import Config
from flask import Blueprint, render_template, request, redirect, url_for, abort, session, flash, current_app, send_file
from werkzeug.security import check_password_hash

from db import get_connection, get_model_detail, DATABASE_PATH, KEY_ID, APP_KEY, BUCKET_NAME, BUCKET_ENDPOINT_URL
from storage import determine_file_info, build_storage_path
from security import generate_csrf_token, validate_csrf_token
from submit import to_int_or_none, to_float_or_none, parse_role_links, insert_dataset_links
from bulk_import import run_bulk_import

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@admin_bp.context_processor
def inject_versioned_static():
    """A url_for('static', ...) alternative that appends the file's mtime as
    a cache-busting query string, so edits to admin JS/CSS during
    development always reach the browser instead of being served stale."""
    def versioned_static(filename):
        url = url_for('static', filename=filename)
        try:
            path = os.path.join(current_app.static_folder, filename)
            version = int(os.path.getmtime(path))
        except OSError:
            version = 0
        return f'{url}?v={version}'
    return dict(versioned_static=versioned_static)

ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME')
ADMIN_PASSWORD_HASH = os.environ.get('ADMIN_PASSWORD_HASH')


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin.login', next=request.path))
        return view(*args, **kwargs)
    return wrapped


def check_csrf():
    if not validate_csrf_token(request.form.get('csrf_token')):
        abort(400, description='Invalid or expired form submission. Please refresh and try again.')


@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    error = None

    if request.method == 'POST':
        check_csrf()
        username = request.form.get('username', '')
        password = request.form.get('password', '')

        if (
            ADMIN_USERNAME and ADMIN_PASSWORD_HASH
            and username == ADMIN_USERNAME
            and check_password_hash(ADMIN_PASSWORD_HASH, password)
        ):
            session['admin_logged_in'] = True
            return redirect(request.args.get('next') or url_for('admin.dashboard'))

        error = 'Invalid username or password.'

    return render_template(
        'admin/login.jinja',
        title='Admin Login',
        error=error,
        csrf_token=generate_csrf_token(),
    )


@admin_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    check_csrf()
    session.pop('admin_logged_in', None)
    return redirect(url_for('admin.login'))


@admin_bp.route('')
@login_required
def dashboard():
    con = get_connection()
    cur = con.cursor()

    cur.execute("SELECT model_id FROM models WHERE status = 'pending' ORDER BY date_added ASC")
    pending_ids = [row[0] for row in cur.fetchall()]
    pending = [get_model_detail(con, model_id=mid) for mid in pending_ids]

    cur.execute(
        "SELECT m.model_id, m.name, m.version, m.creator_org, m.status, m.date_added, m.model_key, "
        "       m.code_url, m.model_url, m.admin_notes, l.name AS license_name, "
        "       (SELECT COUNT(*) FROM model_files mf WHERE mf.model_id = m.model_id) AS file_count, "
        "       (SELECT COUNT(*) FROM scrape_flags f WHERE f.model_id = m.model_id AND f.resolved_at IS NULL) AS open_flag_count "
        "FROM models m LEFT JOIN licenses l ON m.license_id = l.license_id "
        "ORDER BY CASE m.status WHEN 'pending' THEN 0 ELSE 1 END, m.date_added DESC"
    )
    all_models = cur.fetchall()

    con.close()

    return render_template(
        'admin/dashboard.jinja',
        title='Admin Dashboard',
        pending=pending,
        all_models=all_models,
        csrf_token=generate_csrf_token(),
    )


@admin_bp.route('/download-database', methods=['GET'])
@login_required
def download_database():
    if not os.path.exists(DATABASE_PATH):
        abort(404, description='Database file not found on this server.')

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    return send_file(
        DATABASE_PATH,
        as_attachment=True,
        download_name=f'cardio_catalog-{timestamp}.db',
        mimetype='application/x-sqlite3',
    )


@admin_bp.route('/bulk-import', methods=['POST'])
@login_required
def bulk_import():
    check_csrf()

    file = request.files.get('file')
    if not file or not file.filename:
        flash('No file selected.')
        return redirect(url_for('admin.dashboard'))

    try:
        data = json.loads(file.read())
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        flash(f'Invalid JSON file: {e}')
        return redirect(url_for('admin.dashboard'))

    con = get_connection()
    cur = con.cursor()

    try:
        result = run_bulk_import(cur, data)
    except Exception:
        current_app.logger.exception('Bulk import crashed')
        con.rollback()
        con.close()
        flash('Bulk import failed unexpectedly - no changes were made.')
        return redirect(url_for('admin.dashboard'))

    if result['errors']:
        con.rollback()
        con.close()
        flash(f'Bulk import aborted - {len(result["errors"])} error(s) found, no changes were made.')
        for err in result['errors'][:25]:
            flash(f'  • {err}')
        if len(result['errors']) > 25:
            flash(f'  • ...and {len(result["errors"]) - 25} more.')
        return redirect(url_for('admin.dashboard'))

    con.commit()
    con.close()

    flash(f'Bulk import succeeded: added {len(result["created"])} model(s).')
    for name, model_key, model_id in result['created']:
        flash(f'  • {name} (model_id {model_id}, key "{model_key}")')
    if result['skipped']:
        flash(f'Skipped {len(result["skipped"])} likely duplicate(s) (use "on_duplicate": "allow" to force):')
        for s in result['skipped']:
            flash(f'  • {s}')

    return redirect(url_for('admin.dashboard'))


@admin_bp.route('/models/<int:model_id>/approve', methods=['POST'])
@login_required
def approve_model(model_id):
    check_csrf()
    con = get_connection()
    con.execute("UPDATE models SET status = 'approved' WHERE model_id = ?", (model_id,))
    # Any brand-new dataset proposed alongside this submission gets approved
    # too - the admin already saw it flagged during review.
    con.execute(
        "UPDATE datasets SET status = 'approved' "
        "WHERE status = 'pending' AND dataset_id IN "
        "(SELECT dataset_id FROM model_datasets WHERE model_id = ?)",
        (model_id,)
    )
    con.commit()
    con.close()
    flash('Model approved.')
    return redirect(url_for('admin.dashboard'))


@admin_bp.route('/models/<int:model_id>/reject', methods=['POST'])
@login_required
def reject_model(model_id):
    check_csrf()
    reason = request.form.get('reason', '').strip() or None
    con = get_connection()
    con.execute("UPDATE models SET status = 'rejected', admin_notes = ? WHERE model_id = ?", (reason, model_id))
    con.commit()
    con.close()
    flash('Model rejected.')
    return redirect(url_for('admin.dashboard'))


@admin_bp.route('/models/<int:model_id>/toggle-hidden', methods=['POST'])
@login_required
def toggle_hidden(model_id):
    check_csrf()
    con = get_connection()
    row = con.execute('SELECT status FROM models WHERE model_id = ?', (model_id,)).fetchone()
    if row is None:
        con.close()
        abort(404)

    if row['status'] not in ('approved', 'hidden'):
        con.close()
        abort(400, description='Only approved or hidden models can be toggled here.')

    new_status = 'hidden' if row['status'] == 'approved' else 'approved'
    con.execute('UPDATE models SET status = ? WHERE model_id = ?', (new_status, model_id))
    con.commit()
    con.close()
    flash(f'Model {"hidden" if new_status == "hidden" else "unhidden"}.')
    return redirect(url_for('admin.dashboard'))


@admin_bp.route('/models/<int:model_id>/upload-file', methods=['POST'])
@login_required
def upload_file(model_id):
    check_csrf()

    next_url = request.form.get('next') or url_for('admin.dashboard')

    file = request.files.get('file')
    if not file or not file.filename:
        flash('No file selected.')
        return redirect(next_url)

    con = get_connection()
    row = con.execute('SELECT model_key FROM models WHERE model_id = ?', (model_id,)).fetchone()
    if row is None:
        con.close()
        abort(404)

    model_key = row['model_key']
    if not model_key:
        con.close()
        flash('This model has no model_key set, so a file cannot be matched to it.')
        return redirect(next_url)

    data = file.read()
    ext = pathlib.Path(file.filename).suffix
    object_key = f'{model_key}{ext}'
    file_type, file_format = determine_file_info(file.filename)

    s3_client = boto3.client(
        's3',
        endpoint_url=BUCKET_ENDPOINT_URL,
        aws_access_key_id=KEY_ID,
        aws_secret_access_key=APP_KEY,
        config=Config(signature_version='s3v4'),
    )
    s3_client.put_object(Bucket=BUCKET_NAME, Key=object_key, Body=data)

    storage_path = build_storage_path(BUCKET_NAME, object_key)
    checksum = hashlib.md5(data).hexdigest()

    # Replace any existing file of the same type for this model rather than duplicating.
    con.execute('DELETE FROM model_files WHERE model_id = ? AND file_type = ?', (model_id, file_type))
    con.execute(
        'INSERT INTO model_files (model_id, file_type, file_format, size_bytes, storage_path, checksum) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (model_id, file_type, file_format, len(data), storage_path, checksum)
    )
    con.commit()
    con.close()

    flash(f'Uploaded {file.filename} as {file_type}.')
    return redirect(next_url)


@admin_bp.route('/models/<int:model_id>/files/<int:file_id>/delete', methods=['POST'])
@login_required
def delete_file(model_id, file_id):
    check_csrf()
    next_url = request.form.get('next') or url_for('admin.dashboard')

    con = get_connection()
    row = con.execute(
        'SELECT storage_path FROM model_files WHERE file_id = ? AND model_id = ?',
        (file_id, model_id)
    ).fetchone()
    if row is None:
        con.close()
        abort(404)

    storage_path = row['storage_path']
    con.execute('DELETE FROM model_files WHERE file_id = ?', (file_id,))
    con.commit()
    con.close()

    if storage_path:
        try:
            object_key = urlparse(storage_path).path.lstrip('/')
            s3_client = boto3.client(
                's3',
                endpoint_url=BUCKET_ENDPOINT_URL,
                aws_access_key_id=KEY_ID,
                aws_secret_access_key=APP_KEY,
                config=Config(signature_version='s3v4'),
            )
            s3_client.delete_object(Bucket=BUCKET_NAME, Key=object_key)
        except Exception:
            pass  # DB row is already gone; the stored object becoming orphaned isn't fatal

    flash('File deleted.')
    return redirect(next_url)


# ============================================================================
# Model edit page: lets an admin edit a model and everything linked to it
# (modalities, paper, datasets, outputs/metrics, provenance) in one form.
# ============================================================================

# Field-name regexes for the flat form keys the edit page posts. Two shapes
# of dataset/output blocks exist - ones the model already has (identified by
# their real DB id) and new ones added client-side via JS (identified by a
# throwaway index) - so each shape gets its own prefix/regex to avoid clashes.
LINKED_DATASET_FIELD_RE = re.compile(r'^linked-(\d+)-(\w+)$')
NEW_DATASET_LINK_FIELD_RE = re.compile(r'^dataset-(\d+)-')
EXISTING_OUTPUT_METRIC_FIELD_RE = re.compile(r'^output-(\d+)-metric-(\d+)-(\w+)$')
NEW_METRIC_ON_EXISTING_OUTPUT_RE = re.compile(r'^output-(\d+)-newmetric-(\d+)-(\w+)$')
EXISTING_OUTPUT_FIELD_RE = re.compile(r'^output-(\d+)-(\w+)$')
NEW_OUTPUT_METRIC_FIELD_RE = re.compile(r'^newoutput-(\d+)-metric-(\d+)-(\w+)$')
NEW_OUTPUT_FIELD_RE = re.compile(r'^newoutput-(\d+)-(\w+)$')
SCRAPE_FLAG_FIELD_RE = re.compile(r'^flag-(\d+)-(\w+)$')


def load_edit_taxonomy(cur):
    """Vocabulary/lookup lists for the edit form's dropdowns and checkboxes.

    Unlike submit.load_taxonomy (public submission form), this includes
    datasets of every status since an admin may need to link a pending or
    rejected one.
    """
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

    cur.execute('SELECT dataset_id AS id, name, status FROM datasets ORDER BY name ASC')
    all_datasets = cur.fetchall()

    return {
        'licenses': licenses,
        'architectures': architectures,
        'frameworks': frameworks,
        'modalities': modalities,
        'clinical_targets': clinical_targets,
        'task_types': task_types,
        'metric_types': metric_types,
        # named distinctly from the model's own linked-datasets list (also
        # passed to the template) to avoid a render_template kwarg collision
        'all_datasets': all_datasets,
    }


def parse_linked_dataset_edits(form):
    """Edits to datasets the model is already linked to (server-rendered
    blocks named 'linked-<dataset_id>-<field>')."""
    dataset_ids = set()
    for key in form:
        m = LINKED_DATASET_FIELD_RE.match(key)
        if m:
            dataset_ids.add(int(m.group(1)))

    edits = []
    for did in dataset_ids:
        prefix = f'linked-{did}-'
        edits.append({
            'dataset_id': did,
            'remove': form.get(prefix + 'remove') == 'on',
            'links': parse_role_links(form, prefix),
            'name': form.get(prefix + 'name', '').strip(),
            'source_url': form.get(prefix + 'source_url', '').strip() or None,
            'modality_id': to_int_or_none(form.get(prefix + 'modality_id')),
            'n_subjects': to_int_or_none(form.get(prefix + 'n_subjects')),
            'country': form.get(prefix + 'country', '').strip() or None,
            'collection_period': form.get(prefix + 'collection_period', '').strip() or None,
            'demographics_summary': form.get(prefix + 'demographics_summary', '').strip() or None,
            'demographics_completeness': form.get(prefix + 'demographics_completeness') or None,
            'notes': form.get(prefix + 'notes', '').strip() or None,
            'status': form.get(prefix + 'status') or 'approved',
        })
    return edits


def parse_new_dataset_links(form):
    """New dataset links added via the JS 'add dataset' template - mirrors
    submit.parse_datasets, but admin-created datasets go straight to
    'approved' rather than being flagged 'pending' for review."""
    indices = set()
    for key in form:
        m = NEW_DATASET_LINK_FIELD_RE.match(key)
        if m:
            indices.add(int(m.group(1)))

    links = []
    for i in sorted(indices):
        dataset_id_raw = form.get(f'dataset-{i}-dataset_id', '').strip()
        role_links = parse_role_links(form, f'dataset-{i}-')

        # model_datasets.role is NOT NULL, so a dataset with no role ticked can't be linked
        if not dataset_id_raw or not role_links:
            continue

        if dataset_id_raw == 'other':
            new_name = form.get(f'dataset-{i}-new_name', '').strip()
            if not new_name:
                continue
            links.append({
                'is_new': True,
                'links': role_links,
                'new_name': new_name,
                'new_source_url': form.get(f'dataset-{i}-new_source_url', '').strip() or None,
                'new_modality_id': to_int_or_none(form.get(f'dataset-{i}-new_modality_id')),
                'new_n_subjects': to_int_or_none(form.get(f'dataset-{i}-new_n_subjects')),
                'new_country': form.get(f'dataset-{i}-new_country', '').strip() or None,
                'new_collection_period': form.get(f'dataset-{i}-new_collection_period', '').strip() or None,
                'new_notes': form.get(f'dataset-{i}-new_notes', '').strip() or None,
            })
        else:
            dataset_id = to_int_or_none(dataset_id_raw)
            if dataset_id is not None:
                links.append({'is_new': False, 'links': role_links, 'dataset_id': dataset_id})

    return links


def parse_existing_outputs(form):
    """Edits to outputs the model already has, plus any new metric rows
    added onto them (blocks named 'output-<output_id>-...')."""
    grouped = {}
    for key in form:
        m = EXISTING_OUTPUT_METRIC_FIELD_RE.match(key)
        if m:
            oid, mid, field = m.groups()
            entry = grouped.setdefault(int(oid), {'fields': {}, 'metrics': {}, 'new_metrics': {}})
            entry['metrics'].setdefault(int(mid), {})[field] = form[key]
            continue

        m = NEW_METRIC_ON_EXISTING_OUTPUT_RE.match(key)
        if m:
            oid, j, field = m.groups()
            entry = grouped.setdefault(int(oid), {'fields': {}, 'metrics': {}, 'new_metrics': {}})
            entry['new_metrics'].setdefault(int(j), {})[field] = form[key]
            continue

        m = EXISTING_OUTPUT_FIELD_RE.match(key)
        if m:
            oid, field = m.groups()
            entry = grouped.setdefault(int(oid), {'fields': {}, 'metrics': {}, 'new_metrics': {}})
            entry['fields'][field] = form[key]

    outputs = []
    for oid in sorted(grouped):
        entry = grouped[oid]
        # 'metric_id' was the grouping key, not a submitted field - fold it back in.
        metrics = [{**entry['metrics'][mid], 'metric_id': mid} for mid in sorted(entry['metrics'])]
        outputs.append({
            'output_id': oid,
            'fields': entry['fields'],
            'metrics': metrics,
            'new_metrics': [entry['new_metrics'][i] for i in sorted(entry['new_metrics'])],
        })
    return outputs


def parse_new_outputs(form):
    """Brand-new outputs added via the JS 'add output' template (blocks
    named 'newoutput-<i>-...'), mirroring submit.parse_outputs."""
    grouped = {}
    for key in form:
        m = NEW_OUTPUT_METRIC_FIELD_RE.match(key)
        if m:
            i, j, field = m.groups()
            entry = grouped.setdefault(int(i), {'fields': {}, 'metrics': {}})
            entry['metrics'].setdefault(int(j), {})[field] = form[key]
            continue

        m = NEW_OUTPUT_FIELD_RE.match(key)
        if m:
            i, field = m.groups()
            entry = grouped.setdefault(int(i), {'fields': {}, 'metrics': {}})
            entry['fields'][field] = form[key]

    outputs = []
    for i in sorted(grouped):
        entry = grouped[i]
        metrics = [entry['metrics'][j] for j in sorted(entry['metrics'])]
        metrics = [m for m in metrics if m.get('metric_type_id') and to_float_or_none(m.get('value')) is not None]
        outputs.append({'fields': entry['fields'], 'metrics': metrics})

    return [
        o for o in outputs
        if o['fields'].get('task_type_id') or o['fields'].get('clinical_target_id')
        or (o['fields'].get('description') or '').strip()
    ]


def _apply_paper_edits(cur, model_id, form):
    paper_id = to_int_or_none(form.get('paper_id'))
    title = form.get('paper_title', '').strip()
    authors = form.get('paper_authors', '').strip() or None
    doi = form.get('paper_doi', '').strip() or None
    url = form.get('paper_url', '').strip() or None
    venue = form.get('paper_venue', '').strip() or None
    year = to_int_or_none(form.get('paper_year'))
    relationship = form.get('paper_relationship', '').strip() or 'original'

    if paper_id:
        if title:  # papers.title is NOT NULL - if it was cleared, leave the paper as-is
            cur.execute(
                'UPDATE papers SET title = ?, authors = ?, doi = ?, url = ?, venue = ?, year = ? '
                'WHERE paper_id = ?',
                (title, authors, doi, url, venue, year, paper_id)
            )
            cur.execute(
                'UPDATE model_papers SET relationship = ? WHERE model_id = ? AND paper_id = ?',
                (relationship, model_id, paper_id)
            )
    elif title:
        cur.execute(
            'INSERT INTO papers (title, authors, doi, url, venue, year) VALUES (?, ?, ?, ?, ?, ?)',
            (title, authors, doi, url, venue, year)
        )
        cur.execute(
            'INSERT INTO model_papers (model_id, paper_id, relationship) VALUES (?, ?, ?)',
            (model_id, cur.lastrowid, relationship)
        )


def _apply_dataset_edits(cur, model_id, form):
    for edit in parse_linked_dataset_edits(form):
        did = edit['dataset_id']

        if edit['remove']:
            cur.execute('DELETE FROM model_datasets WHERE model_id = ? AND dataset_id = ?', (model_id, did))
            continue

        if edit['name']:
            cur.execute(
                'UPDATE datasets SET name = ?, source_url = ?, modality_id = ?, n_subjects = ?, '
                '       country = ?, collection_period = ?, demographics_summary = ?, '
                '       demographics_completeness = ?, notes = ?, status = ? '
                'WHERE dataset_id = ?',
                (edit['name'], edit['source_url'], edit['modality_id'], edit['n_subjects'],
                 edit['country'], edit['collection_period'], edit['demographics_summary'],
                 edit['demographics_completeness'], edit['notes'], edit['status'], did)
            )

        # Reset this model's links to the dataset rather than diffing them
        # (unticking every role therefore unlinks it too).
        cur.execute('DELETE FROM model_datasets WHERE model_id = ? AND dataset_id = ?', (model_id, did))
        insert_dataset_links(cur, model_id, did, edit['links'])

    for link in parse_new_dataset_links(form):
        if link['is_new']:
            cur.execute(
                'INSERT INTO datasets (name, source_url, modality_id, n_subjects, country, '
                '       collection_period, notes, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (link['new_name'], link['new_source_url'], link['new_modality_id'], link['new_n_subjects'],
                 link['new_country'], link['new_collection_period'], link['new_notes'], 'approved')
            )
            dataset_id = cur.lastrowid
        else:
            dataset_id = link['dataset_id']

        # In case the admin re-picked a dataset that's already linked, reset
        # rather than duplicate its role rows.
        cur.execute('DELETE FROM model_datasets WHERE model_id = ? AND dataset_id = ?', (model_id, dataset_id))
        insert_dataset_links(cur, model_id, dataset_id, link['links'])


def _apply_output_edits(cur, model_id, form):
    for output in parse_existing_outputs(form):
        oid = output['output_id']
        fields = output['fields']

        if fields.get('remove') == 'on':
            cur.execute('DELETE FROM performance_metrics WHERE output_id = ?', (oid,))
            cur.execute('DELETE FROM outputs WHERE output_id = ?', (oid,))
            continue

        cur.execute(
            'UPDATE outputs SET task_type_id = ?, clinical_target_id = ?, output_data_type = ?, '
            '       unit = ?, num_classes = ?, vector_dim = ?, description = ? WHERE output_id = ?',
            (
                to_int_or_none(fields.get('task_type_id')),
                to_int_or_none(fields.get('clinical_target_id')),
                (fields.get('output_data_type') or '').strip() or None,
                (fields.get('unit') or '').strip() or None,
                to_int_or_none(fields.get('num_classes')),
                to_int_or_none(fields.get('vector_dim')),
                (fields.get('description') or '').strip() or None,
                oid,
            )
        )

        for metric in output['metrics']:
            mid = to_int_or_none(metric.get('metric_id'))
            if mid is None:
                continue
            # performance_metrics.value is NOT NULL, so a cleared value means "delete this row".
            if metric.get('remove') == 'on' or to_float_or_none(metric.get('value')) is None:
                cur.execute('DELETE FROM performance_metrics WHERE metric_id = ?', (mid,))
                continue
            cur.execute(
                'UPDATE performance_metrics SET metric_type_id = ?, dataset_id = ?, evaluation_kind = ?, '
                '       value = ?, ci_low = ?, ci_high = ?, subgroup = ?, notes = ?, '
                '       eval_dataset_label = ?, source_url = ? WHERE metric_id = ?',
                (
                    to_int_or_none(metric.get('metric_type_id')),
                    to_int_or_none(metric.get('dataset_id')),
                    metric.get('evaluation_kind') or 'unknown',
                    to_float_or_none(metric.get('value')),
                    to_float_or_none(metric.get('ci_low')),
                    to_float_or_none(metric.get('ci_high')),
                    (metric.get('subgroup') or '').strip() or None,
                    (metric.get('notes') or '').strip() or None,
                    (metric.get('eval_dataset_label') or '').strip() or None,
                    (metric.get('source_url') or '').strip() or None,
                    mid,
                )
            )

        for metric in output['new_metrics']:
            if not metric.get('metric_type_id') or to_float_or_none(metric.get('value')) is None:
                continue
            cur.execute(
                'INSERT INTO performance_metrics '
                '(output_id, metric_type_id, dataset_id, evaluation_kind, value, ci_low, ci_high, '
                ' subgroup, notes, eval_dataset_label, source_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    oid,
                    to_int_or_none(metric.get('metric_type_id')),
                    to_int_or_none(metric.get('dataset_id')),
                    metric.get('evaluation_kind') or 'unknown',
                    to_float_or_none(metric.get('value')),
                    to_float_or_none(metric.get('ci_low')),
                    to_float_or_none(metric.get('ci_high')),
                    (metric.get('subgroup') or '').strip() or None,
                    (metric.get('notes') or '').strip() or None,
                    (metric.get('eval_dataset_label') or '').strip() or None,
                    (metric.get('source_url') or '').strip() or None,
                )
            )

    for output in parse_new_outputs(form):
        fields = output['fields']
        cur.execute(
            'INSERT INTO outputs (model_id, task_type_id, clinical_target_id, output_data_type, '
            '       unit, num_classes, vector_dim, description) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (
                model_id,
                to_int_or_none(fields.get('task_type_id')),
                to_int_or_none(fields.get('clinical_target_id')),
                (fields.get('output_data_type') or '').strip() or None,
                (fields.get('unit') or '').strip() or None,
                to_int_or_none(fields.get('num_classes')),
                to_int_or_none(fields.get('vector_dim')),
                (fields.get('description') or '').strip() or None,
            )
        )
        new_output_id = cur.lastrowid

        for metric in output['metrics']:
            cur.execute(
                'INSERT INTO performance_metrics '
                '(output_id, metric_type_id, dataset_id, evaluation_kind, value, ci_low, ci_high, eval_dataset_label, source_url) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    new_output_id,
                    to_int_or_none(metric.get('metric_type_id')),
                    to_int_or_none(metric.get('dataset_id')),
                    metric.get('evaluation_kind') or 'unknown',
                    to_float_or_none(metric.get('value')),
                    to_float_or_none(metric.get('ci_low')),
                    to_float_or_none(metric.get('ci_high')),
                    (metric.get('eval_dataset_label') or '').strip() or None,
                    (metric.get('source_url') or '').strip() or None,
                )
            )


def _apply_provenance_edits(cur, model_id, form):
    exists = cur.execute('SELECT 1 FROM model_provenance WHERE model_id = ?', (model_id,)).fetchone() is not None

    source_type = form.get('prov_source_type', '').strip() or None
    needs_review = 1 if form.get('prov_needs_review') == 'on' else 0
    source_url_verified = 1 if form.get('prov_source_url_verified') == 'on' else 0

    if exists:
        cur.execute(
            'UPDATE model_provenance SET source_type = ?, needs_review = ?, source_url_verified = ? '
            'WHERE model_id = ?',
            (source_type, needs_review, source_url_verified, model_id)
        )
    elif source_type or needs_review or source_url_verified:
        cur.execute(
            'INSERT INTO model_provenance (model_id, source_type, needs_review, source_url_verified) '
            'VALUES (?, ?, ?, ?)',
            (model_id, source_type, needs_review, source_url_verified)
        )


def load_scrape_flags(cur, model_id):
    """Scrape flags relevant to this model: ones raised on the model itself
    (incl. its links/metrics), plus dataset-level flags (model_id NULL) on any
    dataset it's linked to. Open flags first."""
    cur.execute(
        'SELECT f.flag_id, f.flag_code, f.model_id, f.dataset_id, f.metric_id, f.note, '
        '       f.created_at, f.resolved_at, f.resolution, d.name AS dataset_name '
        'FROM scrape_flags f LEFT JOIN datasets d ON f.dataset_id = d.dataset_id '
        'WHERE f.model_id = ? '
        '   OR (f.model_id IS NULL AND f.dataset_id IN (SELECT dataset_id FROM model_datasets WHERE model_id = ?)) '
        '   OR f.metric_id IN (SELECT pm.metric_id FROM performance_metrics pm '
        '                      JOIN outputs o ON pm.output_id = o.output_id WHERE o.model_id = ?) '
        'ORDER BY f.resolved_at IS NOT NULL, f.flag_code, f.flag_id',
        (model_id, model_id, model_id)
    )
    return [dict(row) for row in cur.fetchall()]


def _apply_flag_edits(cur, form):
    """Resolve/reopen scrape flags shown on the edit page. Each rendered flag
    posts a hidden 'flag-<id>-shown' so an unticked 'resolved' box can reopen it."""
    flag_ids = {int(m.group(1)) for m in (SCRAPE_FLAG_FIELD_RE.match(key) for key in form) if m}
    for flag_id in flag_ids:
        resolved = form.get(f'flag-{flag_id}-resolved') == 'on'
        resolution = form.get(f'flag-{flag_id}-resolution', '').strip() or None
        cur.execute(
            'UPDATE scrape_flags SET resolution = ?, '
            "       resolved_at = CASE WHEN ? THEN COALESCE(resolved_at, datetime('now')) ELSE NULL END "
            'WHERE flag_id = ?',
            (resolution, resolved, flag_id)
        )


def _apply_model_edits(cur, model_id, form):
    name = form.get('name', '').strip()
    version = form.get('version', '').strip() or None
    creator_org = form.get('creator_org', '').strip() or None
    description = form.get('description', '').strip() or None
    short_description = form.get('short_description', '').strip() or None
    code_url = form.get('code_url', '').strip() or None
    model_url = form.get('model_url', '').strip() or None
    license_id = to_int_or_none(form.get('license_id'))
    architecture_id = to_int_or_none(form.get('architecture_id'))
    architecture_detail = form.get('architecture_detail', '').strip() or None
    framework_id = to_int_or_none(form.get('framework_id'))
    num_parameters = to_int_or_none(form.get('num_parameters'))
    param_count_note = form.get('param_count_note', '').strip() or None
    model_key = form.get('model_key', '').strip() or None
    training_datasets_raw = form.get('training_datasets_raw', '').strip() or None
    status = form.get('status') or 'pending'
    admin_notes = form.get('admin_notes', '').strip() or None

    cur.execute(
        'UPDATE models SET name = ?, version = ?, creator_org = ?, description = ?, short_description = ?, '
        '       code_url = ?, model_url = ?, license_id = ?, architecture_id = ?, '
        '       architecture_detail = ?, framework_id = ?, num_parameters = ?, '
        '       param_count_note = ?, model_key = ?, training_datasets_raw = ?, '
        '       status = ?, admin_notes = ? '
        'WHERE model_id = ?',
        (name, version, creator_org, description, short_description, code_url, model_url, license_id,
         architecture_id, architecture_detail, framework_id, num_parameters,
         param_count_note, model_key, training_datasets_raw, status, admin_notes,
         model_id)
    )

    input_modality_ids = [mid for mid in (to_int_or_none(v) for v in form.getlist('input_modality_ids')) if mid]
    output_modality_ids = [mid for mid in (to_int_or_none(v) for v in form.getlist('output_modality_ids')) if mid]
    cur.execute('DELETE FROM model_modalities WHERE model_id = ?', (model_id,))
    for mid in input_modality_ids:
        cur.execute(
            'INSERT INTO model_modalities (model_id, modality_id, role) VALUES (?, ?, ?)',
            (model_id, mid, 'input')
        )
    for mid in output_modality_ids:
        cur.execute(
            'INSERT INTO model_modalities (model_id, modality_id, role) VALUES (?, ?, ?)',
            (model_id, mid, 'output')
        )

    _apply_paper_edits(cur, model_id, form)
    _apply_dataset_edits(cur, model_id, form)
    _apply_output_edits(cur, model_id, form)
    _apply_provenance_edits(cur, model_id, form)
    _apply_flag_edits(cur, form)


@admin_bp.route('/models/<int:model_id>/edit', methods=['GET'])
@login_required
def edit_model(model_id):
    con = get_connection()
    cur = con.cursor()

    detail = get_model_detail(con, model_id=model_id)
    if detail is None:
        con.close()
        abort(404)

    cur.execute('SELECT modality_id, role FROM model_modalities WHERE model_id = ?', (model_id,))
    input_modality_ids, output_modality_ids = [], []
    for row in cur.fetchall():
        (input_modality_ids if row['role'] == 'input' else output_modality_ids).append(row['modality_id'])

    provenance = cur.execute('SELECT * FROM model_provenance WHERE model_id = ?', (model_id,)).fetchone()

    scrape_flags = load_scrape_flags(cur, model_id)
    open_flag_counts_by_dataset = {}
    for flag in scrape_flags:
        if flag['dataset_id'] and not flag['resolved_at']:
            open_flag_counts_by_dataset[flag['dataset_id']] = open_flag_counts_by_dataset.get(flag['dataset_id'], 0) + 1

    # For the sidebar's prev/next buttons - lets an admin step through every
    # model in id order without going back to the dashboard each time.
    prev_row = cur.execute('SELECT MAX(model_id) AS id FROM models WHERE model_id < ?', (model_id,)).fetchone()
    next_row = cur.execute('SELECT MIN(model_id) AS id FROM models WHERE model_id > ?', (model_id,)).fetchone()
    prev_model_id = prev_row['id'] if prev_row else None
    next_model_id = next_row['id'] if next_row else None

    taxonomy = load_edit_taxonomy(cur)
    con.close()

    return render_template(
        'admin/edit_model.jinja',
        title=f'Edit: {detail["model"]["name"]}',
        model=detail['model'],
        paper=detail['paper'],
        datasets=detail['datasets'],
        outputs=detail['outputs'],
        files=detail['files'],
        provenance=provenance,
        scrape_flags=scrape_flags,
        open_flag_count=sum(1 for f in scrape_flags if not f['resolved_at']),
        open_flag_counts_by_dataset=open_flag_counts_by_dataset,
        input_modality_ids=input_modality_ids,
        output_modality_ids=output_modality_ids,
        prev_model_id=prev_model_id,
        next_model_id=next_model_id,
        csrf_token=generate_csrf_token(),
        **taxonomy,
    )


@admin_bp.route('/models/<int:model_id>/edit', methods=['POST'])
@login_required
def update_model(model_id):
    check_csrf()
    form = request.form

    con = get_connection()
    cur = con.cursor()

    if cur.execute('SELECT 1 FROM models WHERE model_id = ?', (model_id,)).fetchone() is None:
        con.close()
        abort(404)

    name = form.get('name', '').strip()
    if not name:
        con.close()
        flash('Model name is required.')
        return redirect(url_for('admin.edit_model', model_id=model_id))

    model_key = form.get('model_key', '').strip() or None
    if model_key:
        conflict = cur.execute(
            'SELECT 1 FROM models WHERE model_key = ? AND model_id != ?', (model_key, model_id)
        ).fetchone()
        if conflict is not None:
            con.close()
            flash(f'Model key "{model_key}" is already used by another model - choose a different one.')
            return redirect(url_for('admin.edit_model', model_id=model_id))

    try:
        _apply_model_edits(cur, model_id, form)
    except Exception:
        current_app.logger.exception('Failed to save edits for model_id=%s', model_id)
        con.rollback()
        con.close()
        flash('Could not save changes. Please check your entries and try again.')
        return redirect(url_for('admin.edit_model', model_id=model_id))

    con.commit()
    con.close()
    flash('Model updated.')
    return redirect(url_for('admin.edit_model', model_id=model_id))
