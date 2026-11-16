"""Track meaningful native session activity independently of lease renewal."""
from alembic import op

revision = '0008'
down_revision = '0007'


def upgrade():
    # Existing sessions get a full grace period when this migration is applied.
    op.execute('''ALTER TABLE sessions ADD COLUMN last_activity_at timestamptz
        NOT NULL DEFAULT clock_timestamp();
        CREATE INDEX sessions_idle_chat ON sessions(last_activity_at)
        WHERE harness_version='chat-v1' AND status IN ('Running','Exited');''')


def downgrade():
    op.execute('DROP INDEX sessions_idle_chat; ALTER TABLE sessions DROP COLUMN last_activity_at')
