from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.execute("""
    CREATE TABLE project_members (
        project_id uuid REFERENCES projects, user_id uuid REFERENCES users,
        role text NOT NULL CHECK (role IN ('reader', 'editor')),
        joined_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (project_id, user_id)
    );
    CREATE INDEX project_members_user ON project_members (user_id, project_id);
    CREATE TABLE project_invites (
        id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects,
        role text NOT NULL CHECK (role IN ('reader', 'editor')),
        expires_at timestamptz NOT NULL, accepted_by uuid REFERENCES users,
        revoked boolean NOT NULL DEFAULT false
    );
    CREATE INDEX project_invites_project ON project_invites (project_id, id);
    CREATE TABLE sharing_requests (
        actor_id uuid REFERENCES users, scope text, key text, fingerprint bytea NOT NULL,
        result jsonb NOT NULL, PRIMARY KEY (actor_id, scope, key)
    );
    """)


def downgrade():
    op.execute("DROP TABLE sharing_requests, project_invites, project_members")
