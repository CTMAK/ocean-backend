from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.execute("""
    CREATE TABLE resource_shares (
        id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects,
        user_id uuid NOT NULL REFERENCES users,
        role text NOT NULL CHECK (role IN ('reader','editor')),
        target_kind text NOT NULL CHECK (target_kind IN ('directory','file')),
        path text NOT NULL CHECK (path<>''),
        joined_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        UNIQUE (project_id,user_id,target_kind,path)
    );
    CREATE INDEX resource_shares_user ON resource_shares (user_id,project_id);
    ALTER TABLE project_invites ADD COLUMN target_kind text NOT NULL DEFAULT 'project'
        CHECK (target_kind IN ('project','directory','file'));
    ALTER TABLE project_invites ADD COLUMN path text NOT NULL DEFAULT '';
    ALTER TABLE project_invites ADD CONSTRAINT invitation_scope
        CHECK ((target_kind='project') = (path=''));
    """)


def downgrade():
    op.execute("""ALTER TABLE project_invites DROP CONSTRAINT invitation_scope;
        ALTER TABLE project_invites DROP COLUMN path, DROP COLUMN target_kind;
        DROP TABLE resource_shares;""")
