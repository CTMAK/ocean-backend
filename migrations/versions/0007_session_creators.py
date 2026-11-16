from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade():
    op.execute("""
    ALTER TABLE sessions ADD COLUMN created_by uuid REFERENCES users;
    UPDATE sessions s SET created_by=p.owner_id FROM projects p WHERE p.id=s.project_id;
    ALTER TABLE chat_turns ADD COLUMN actor_id uuid REFERENCES users;
    UPDATE chat_turns t SET actor_id=s.created_by FROM sessions s WHERE s.id=t.session_id;
    """)


def downgrade():
    op.execute("ALTER TABLE chat_turns DROP COLUMN actor_id; ALTER TABLE sessions DROP COLUMN created_by")
