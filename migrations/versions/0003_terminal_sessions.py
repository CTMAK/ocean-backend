"""Session catalogue metadata; ownership continues through project.owner_id."""
from alembic import op

revision = '0003'
down_revision = '0002'


def upgrade():
    op.execute("""
        ALTER TABLE sessions ADD COLUMN title text NOT NULL DEFAULT 'Новая сессия'
            CHECK (char_length(title) BETWEEN 1 AND 200);
        ALTER TABLE sessions ADD COLUMN created_at timestamptz NOT NULL DEFAULT clock_timestamp();
        ALTER TABLE sessions ADD COLUMN last_attached_at timestamptz;
        ALTER TABLE sessions ADD COLUMN stopped_at timestamptz;
        CREATE INDEX sessions_project_created ON sessions (project_id,created_at,id);
    """)


def downgrade():
    op.execute("""DROP INDEX sessions_project_created;
        ALTER TABLE sessions DROP COLUMN stopped_at, DROP COLUMN last_attached_at,
            DROP COLUMN created_at, DROP COLUMN title;
    """)
