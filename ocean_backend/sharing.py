import hmac
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .commands import accessible_project
from .core import Problem


def once(db, secrets, actor, scope, key, data, action):
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
               (f"sharing/{actor}/{scope}/{key}",))
    fingerprint = secrets.fingerprint(data)
    prior = db.execute("""SELECT fingerprint,result FROM sharing_requests
        WHERE actor_id=%s AND scope=%s AND key=%s""", (actor, scope, key)).fetchone()
    if prior:
        if not hmac.compare_digest(prior["fingerprint"], fingerprint):
            raise Problem("IdempotencyConflict")
        return prior["result"]
    result = action()
    db.execute("INSERT INTO sharing_requests VALUES (%s,%s,%s,%s,%s)",
               (actor, scope, key, fingerprint, Jsonb(result)))
    return result


def token_for(secrets, invite_id):
    identifier = str(invite_id)
    return identifier + "." + secrets.fingerprint({"project_invite": identifier}).hex()


def invite_id_for(secrets, token):
    try:
        invite_id = UUID(token.partition(".")[0])
    except ValueError:
        raise Problem("InvitationUnavailable", 404) from None
    if not hmac.compare_digest(token_for(secrets, invite_id).encode(), token.encode("utf-8", "surrogatepass")):
        raise Problem("InvitationUnavailable", 404)
    return invite_id


def create_invite(db, secrets, actor, project_id, key, role, ttl_hours):
    with db.transaction():
        accessible_project(db, actor, project_id, lock=True, roles={"owner"})

        def create():
            identifier = uuid4()
            db.execute("""INSERT INTO project_invites (id,project_id,role,expires_at)
                VALUES (%s,%s,%s,clock_timestamp() + %s * interval '1 hour')""",
                (identifier, project_id, role, ttl_hours))
            return {"id": str(identifier)}

        result = once(db, secrets, actor, f"invites/{project_id}", key, (role, ttl_hours), create)
        row = db.execute("SELECT id,role,expires_at FROM project_invites WHERE id=%s", (result["id"],)).fetchone()
        return {**row, "token": token_for(secrets, row["id"])}


def accept_invite(db, secrets, actor, key, token):
    invite_id = invite_id_for(secrets, token)
    with db.transaction():
        binding = db.execute("SELECT project_id FROM project_invites WHERE id=%s", (invite_id,)).fetchone()
        if not binding:
            raise Problem("InvitationUnavailable", 404)
        project_id = binding["project_id"]
        project = db.execute("SELECT owner_id FROM projects WHERE id=%s FOR UPDATE", (project_id,)).fetchone()
        if project["owner_id"] == actor:
            raise Problem("AlreadyProjectMember")

        def accept():
            invitation = db.execute("""SELECT role FROM project_invites WHERE id=%s AND NOT revoked
                AND accepted_by IS NULL AND expires_at > clock_timestamp()""", (invite_id,)).fetchone()
            if not invitation:
                raise Problem("InvitationUnavailable", 404)
            member = db.execute("""INSERT INTO project_members (project_id,user_id,role) VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING""", (project_id, actor, invitation["role"]))
            if not member.rowcount:
                raise Problem("AlreadyProjectMember")
            db.execute("UPDATE project_invites SET accepted_by=%s WHERE id=%s", (actor, invite_id))
            return {"project_id": str(project_id)}

        result = once(db, secrets, actor, "accept_invite", key, str(invite_id), accept)
        member = accessible_project(db, actor, project_id)
        return {**result, "role": member["role"]}


def manage(db, secrets, actor, project_id, key, action, target, role=None):
    with db.transaction():
        accessible_project(db, actor, project_id, lock=True, roles={"owner"})

        def apply():
            if action == "revoke_invite":
                changed = db.execute("""UPDATE project_invites SET revoked=true
                    WHERE project_id=%s AND id=%s AND accepted_by IS NULL""", (project_id, target))
            elif action == "change_role":
                changed = db.execute("UPDATE project_members SET role=%s WHERE project_id=%s AND user_id=%s",
                                     (role, project_id, target))
            else:
                changed = db.execute("DELETE FROM project_members WHERE project_id=%s AND user_id=%s",
                                     (project_id, target))
            if not changed.rowcount:
                raise Problem("NotFound", 404)
            return {}

        return once(db, secrets, actor, f"sharing/{project_id}", key, (action, str(target), role), apply)
