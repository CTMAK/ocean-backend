"""Add local credentials without changing existing user and ownership UUIDs."""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.execute("""
        CREATE TABLE local_credentials (
            user_id uuid PRIMARY KEY REFERENCES users,
            username text NOT NULL UNIQUE CHECK (username = lower(username)),
            salt bytea NOT NULL CHECK (octet_length(salt)=16),
            password_hash bytea NOT NULL CHECK (octet_length(password_hash)=32)
        );
        CREATE TABLE auth_sessions (
            token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash)=32),
            user_id uuid NOT NULL REFERENCES local_credentials(user_id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX auth_sessions_user ON auth_sessions (user_id);
        CREATE INDEX auth_sessions_expiry ON auth_sessions (expires_at);
        CREATE TABLE login_limits (
            key text PRIMARY KEY, attempts integer NOT NULL CHECK (attempts>=0),
            window_start timestamptz NOT NULL
        );
        CREATE INDEX login_limits_window ON login_limits (window_start);
    """)


def downgrade():
    op.execute("DROP TABLE login_limits, auth_sessions, local_credentials")
