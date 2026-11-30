"""Revocable opaque sessions, bounded login attempts and same-origin CSRF checks."""
from timeutils import utcnow
import hashlib
import hmac
import secrets
from datetime import timedelta
import bcrypt
from fastapi import HTTPException, Request
from sqlalchemy import delete
from database import AdminUser, AdminSession, LoginAttempt
COOKIE = 'neuro_session'
DUMMY_HASH = bcrypt.hashpw(b'no-default-account', bcrypt.gensalt()).decode()

def hash_password(password):
    raw = password.encode('utf-8')
    if len(password) < 12 or len(raw) > 72:
        raise ValueError('Password must contain at least 12 characters and at most 72 UTF-8 bytes')
    return bcrypt.hashpw(raw, bcrypt.gensalt()).decode()

def verify_password(password, hashed):
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except (ValueError, TypeError):
        return False

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()

def csrf_token(token):
    return hmac.new(token.encode(), b'csrf', hashlib.sha256).hexdigest()

def check_origin(request):
    origin = request.headers.get('origin')
    if origin and origin != request.app.state.settings.site_url:
        raise HTTPException(403, 'Unexpected origin')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, 'Cross-site request blocked')

def current_admin(request: Request):
    token = request.cookies.get(COOKIE, '')
    with request.app.state.database.session() as db:
        session = db.get(AdminSession, token_hash(token)) if token else None
        user = db.get(AdminUser, session.user_id) if session else None
        if not session or session.expires_at <= utcnow() or not user:
            raise HTTPException(401, 'Please sign in')
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            check_origin(request)
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), csrf_token(token)):
                raise HTTPException(403, 'Invalid CSRF token')
        return user.username

def login(request, username, password):
    check_origin(request)
    if request.headers.get('x-requested-with') != 'NeuroReadout':
        raise HTTPException(403, 'Missing application header')
    now = utcnow()
    key = token_hash(request.client.host if request.client else 'unknown')
    with request.app.state.database.session() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        db.execute(delete(LoginAttempt).where(LoginAttempt.started_at < now - timedelta(minutes=15)))
        attempt = db.get(LoginAttempt, key)
        if attempt and attempt.count >= 10:
            raise HTTPException(429, 'Too many attempts. Try again in 15 minutes.', headers={'Retry-After': '900'})
        if not attempt:
            attempt = LoginAttempt(key=key, started_at=now, count=0)
            db.add(attempt)
        attempt.count += 1
        db.commit()
        user = db.query(AdminUser).filter_by(username=username).first()
        valid = verify_password(password, user.password_hash if user else DUMMY_HASH)
        if not valid or not user:
            raise HTTPException(401, 'Invalid username or password')
        token = secrets.token_urlsafe(32)
        db.execute(delete(AdminSession).where(AdminSession.expires_at < now))
        db.add(AdminSession(token_hash=token_hash(token), user_id=user.id, expires_at=now + timedelta(hours=12)))
        db.commit()
        return token
