"""Local credentials and revocable opaque sessions backed by PostgreSQL."""
import hashlib
import hmac
import re
import secrets
from uuid import uuid4

from .core import Problem

SCRYPT_N = 2**17
DUMMY_SALT = b"ocean-dummy-salt!"


def username(value):
    normalized = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.@+\-]{2,127}", normalized):
        raise Problem("InvalidUsername", 422)
    return normalized


def password_bytes(value):
    try:
        encoded = value.encode("utf-8")
    except UnicodeError:
        raise Problem("InvalidPassword", 422) from None
    if not 12 <= len(value) or len(encoded) > 1024:
        raise Problem("InvalidPassword", 422)
    return encoded


def derive(password, salt):
    return hashlib.scrypt(password, salt=salt, n=SCRYPT_N, r=8, p=1,
                          maxmem=256 * 1024 * 1024, dklen=32)


def set_password(db, name, password, *, existing_user=None, admin=False, replace=False):
    name = username(name)
    salt = secrets.token_bytes(16)
    digest = derive(password_bytes(password), salt)
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("login/" + name,))
        current = db.execute("SELECT user_id FROM local_credentials WHERE username=%s FOR UPDATE", (name,)).fetchone()
        if current:
            if not replace or existing_user is not None:
                raise Problem("UsernameExists")
            user_id = current["user_id"]
            db.execute("UPDATE local_credentials SET salt=%s,password_hash=%s WHERE user_id=%s",
                       (salt, digest, user_id))
            db.execute("DELETE FROM auth_sessions WHERE user_id=%s", (user_id,))
        else:
            if replace:
                raise Problem("NotFound", 404)
            user_id = existing_user or uuid4()
            if existing_user:
                if not db.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,)).fetchone():
                    raise Problem("NotFound", 404)
                if db.execute("SELECT 1 FROM local_credentials WHERE user_id=%s", (user_id,)).fetchone():
                    raise Problem("UserAlreadyLinked")
            else:
                db.execute("INSERT INTO users (id,issuer,subject) VALUES (%s,'local',%s)", (user_id, name))
            db.execute("INSERT INTO local_credentials (user_id,username,salt,password_hash) VALUES (%s,%s,%s,%s)",
                       (user_id, name, salt, digest))
        if admin:
            db.execute("UPDATE users SET admin=true WHERE id=%s", (user_id,))
    return user_id


def authenticate(db, token):
    if not token or not re.fullmatch(r"ocn_[A-Za-z0-9_-]{43}", token):
        raise Problem("Unauthenticated", 401)
    row = db.execute("""SELECT u.id,u.admin,c.username FROM auth_sessions s JOIN users u ON u.id=s.user_id
        JOIN local_credentials c ON c.user_id=u.id WHERE s.token_hash=%s
        AND s.expires_at>clock_timestamp()""", (hashlib.sha256(token.encode()).digest(),)).fetchone()
    if not row:
        raise Problem("Unauthenticated", 401)
    return row


def register(db, name, password, address):
    name = username(name)
    password_bytes(password)
    # Commit admission before hashing or creating the account. Failed and
    # concurrent duplicate attempts must consume the same durable budget.
    keys = sorted([(hashlib.sha256(("register/user/" + name).encode()).hexdigest(), 3),
                   (hashlib.sha256(("register/ip/" + address).encode()).hexdigest(), 10)])
    blocked = False
    with db.transaction():
        for key, limit in keys:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("register-limit/" + key,))
            row = db.execute("""INSERT INTO login_limits (key,attempts,window_start)
                VALUES (%s,0,clock_timestamp()) ON CONFLICT (key) DO UPDATE SET
                attempts=CASE WHEN login_limits.window_start < clock_timestamp()-interval '1 hour'
                    THEN 0 ELSE login_limits.attempts END,
                window_start=CASE WHEN login_limits.window_start < clock_timestamp()-interval '1 hour'
                    THEN clock_timestamp() ELSE login_limits.window_start END RETURNING attempts""", (key,)).fetchone()
            blocked |= row["attempts"] >= limit
        if not blocked:
            for key, _ in keys:
                db.execute("UPDATE login_limits SET attempts=attempts+1 WHERE key=%s", (key,))
        db.execute("DELETE FROM login_limits WHERE window_start<clock_timestamp()-interval '1 day'")
    if blocked:
        raise Problem("TooManyRegistrationAttempts", 429)
    with db.transaction():
        # Bound public-registration scrypt memory across API processes.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended('registration-hash',0))")
        if db.execute("SELECT 1 FROM local_credentials WHERE username=%s", (name,)).fetchone():
            raise Problem("UsernameExists")
        user_id = set_password(db, name, password)
    return {"id": user_id, "username": name, "admin": False}


def login(db, name, password, address, ttl):
    try:
        name = username(name)
        encoded = password_bytes(password)
    except Problem:
        raise Problem("Unauthenticated", 401) from None
    keys = sorted([(hashlib.sha256(("user/" + name).encode()).hexdigest(), 5),
                   (hashlib.sha256(("ip/" + address).encode()).hexdigest(), 30)])
    valid = False
    blocked = False
    token = None
    with db.transaction():
        for key, limit in keys:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("login-limit/" + key,))
            attempts = db.execute("""INSERT INTO login_limits (key,attempts,window_start) VALUES (%s,0,clock_timestamp())
                ON CONFLICT (key) DO UPDATE SET attempts=CASE WHEN login_limits.window_start <
                clock_timestamp()-interval '5 minutes' THEN 0 ELSE login_limits.attempts END,
                window_start=CASE WHEN login_limits.window_start < clock_timestamp()-interval '5 minutes'
                THEN clock_timestamp() ELSE login_limits.window_start END RETURNING attempts""", (key,)).fetchone()
            blocked |= attempts["attempts"] >= limit
        if not blocked:
            # This lock also serializes password reset with token creation.
            row = db.execute("SELECT * FROM local_credentials WHERE username=%s FOR UPDATE", (name,)).fetchone()
            digest = derive(encoded, bytes(row["salt"]) if row else DUMMY_SALT)
            valid = row is not None and hmac.compare_digest(digest, bytes(row["password_hash"]))
            if valid:
                token = "ocn_" + secrets.token_urlsafe(32)
                db.execute("""INSERT INTO auth_sessions (token_hash,user_id,expires_at)
                    VALUES (%s,%s,clock_timestamp()+%s * interval '1 second')""",
                    (hashlib.sha256(token.encode()).digest(), row["user_id"], ttl))
                # Successful login resets this user's failures, but not the shared IP counter.
                db.execute("DELETE FROM login_limits WHERE key=%s",
                           (hashlib.sha256(("user/" + name).encode()).hexdigest(),))
            else:
                for key, _ in keys:
                    db.execute("UPDATE login_limits SET attempts=attempts+1 WHERE key=%s", (key,))
        db.execute("DELETE FROM auth_sessions WHERE expires_at<=clock_timestamp()")
        db.execute("DELETE FROM login_limits WHERE window_start<clock_timestamp()-interval '1 day'")
    # Raise after commit so failed attempts cannot roll back the throttle counters.
    if blocked:
        raise Problem("TooManyLoginAttempts", 429)
    if not valid:
        raise Problem("Unauthenticated", 401)
    return {"access_token": token, "token_type": "bearer", "expires_in": ttl}


def logout(db, token):
    db.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (hashlib.sha256(token.encode()).digest(),))
