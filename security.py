"""Lightweight session-based CSRF protection (no Flask-WTF dependency)."""
import secrets
from flask import session


def generate_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']


def validate_csrf_token(submitted_token):
    expected = session.get('_csrf_token')
    return bool(submitted_token) and bool(expected) and secrets.compare_digest(submitted_token, expected)
