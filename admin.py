import os
import pathlib
import hashlib
from functools import wraps

import boto3
from botocore.client import Config
from flask import Blueprint, render_template, request, redirect, url_for, abort, session, flash
from werkzeug.security import check_password_hash

from db import get_connection, get_model_detail, KEY_ID, APP_KEY, BUCKET_NAME, BUCKET_ENDPOINT_URL
from storage import determine_file_info, build_storage_path
from security import generate_csrf_token, validate_csrf_token

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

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
        os.path.join('admin', 'login.jinja'),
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
        "       (SELECT COUNT(*) FROM model_files mf WHERE mf.model_id = m.model_id) AS file_count "
        "FROM models m LEFT JOIN licenses l ON m.license_id = l.license_id "
        "ORDER BY CASE m.status WHEN 'pending' THEN 0 ELSE 1 END, m.date_added DESC"
    )
    all_models = cur.fetchall()

    con.close()

    return render_template(
        os.path.join('admin', 'dashboard.jinja'),
        title='Admin Dashboard',
        pending=pending,
        all_models=all_models,
        csrf_token=generate_csrf_token(),
    )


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

    file = request.files.get('file')
    if not file or not file.filename:
        flash('No file selected.')
        return redirect(url_for('admin.dashboard'))

    con = get_connection()
    row = con.execute('SELECT model_key FROM models WHERE model_id = ?', (model_id,)).fetchone()
    if row is None:
        con.close()
        abort(404)

    model_key = row['model_key']
    if not model_key:
        con.close()
        flash('This model has no model_key set, so a file cannot be matched to it.')
        return redirect(url_for('admin.dashboard'))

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
    return redirect(url_for('admin.dashboard'))
