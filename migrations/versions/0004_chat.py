"""Durable chat turns, encrypted events, attachment metadata and agent connections."""
from alembic import op

revision = '0004'
down_revision = '0003'


def upgrade():
    op.execute('''
        CREATE TABLE chat_streams (
            session_id uuid PRIMARY KEY REFERENCES sessions, source_sequence bigint NOT NULL DEFAULT 0,
            local_sequence bigint NOT NULL DEFAULT 0, native_alive boolean NOT NULL DEFAULT true,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp());
        CREATE TABLE chat_events (
            session_id uuid NOT NULL REFERENCES sessions, sequence bigint NOT NULL,
            source_sequence bigint, kind text NOT NULL, event_secret bytea NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(session_id,sequence), UNIQUE(session_id,source_sequence));
        CREATE TABLE chat_turns (
            session_id uuid NOT NULL REFERENCES sessions, id uuid NOT NULL, fingerprint bytea NOT NULL,
            body_secret bytea NOT NULL, status text NOT NULL DEFAULT 'Queued', error_code text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(session_id,id));
        CREATE UNIQUE INDEX chat_one_active_turn ON chat_turns(session_id)
            WHERE status IN ('Queued','Sending','Running','Cancelling','OutcomeUnknown');
        CREATE TABLE chat_attachments (
            session_id uuid NOT NULL REFERENCES sessions, id uuid NOT NULL, filename text NOT NULL,
            media_type text NOT NULL, size bigint NOT NULL, checksum text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(session_id,id));
        CREATE TABLE agent_connections (
            user_id uuid NOT NULL REFERENCES users, agent_type text NOT NULL,
            connected boolean NOT NULL DEFAULT false, updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(user_id,agent_type));
    ''')


def downgrade():
    op.execute('DROP TABLE agent_connections, chat_attachments, chat_turns, chat_events, chat_streams')
