from .core import Problem


def inside(path, root):
    return not root or path == root or path.startswith(root + "/")


def grants(project):
    return project["access"]


def permits(project, path, *, write=False, directory=False, ancestors=False):
    if project["role"] == "owner":
        return True
    for grant in grants(project):
        if write and grant["role"] != "editor":
            continue
        kind, root = grant["kind"], grant["path"]
        if kind == "project" or kind == "directory" and inside(path, root):
            return True
        if not directory and kind == "file" and path == root:
            return True
        if ancestors and not write and inside(root, path):
            return True
    return False


def require_path(project, path, **options):
    if not permits(project, path, **options):
        # Disclose a permissions error only for a resource already visible to the actor.
        if options.get("write") and permits(project, path):
            raise Problem("Forbidden", 403)
        raise Problem("NotFound", 404)


# Apply before LIMIT for cursor pagination. Literal prefix comparison treats %/_ as names.
SESSION_SCOPE_SQL = """EXISTS (SELECT 1 FROM jsonb_array_elements(%s::jsonb) g
    WHERE g->>'kind'='project' OR (g->>'kind'='directory' AND
    (scope=g->>'path' OR starts_with(scope,(g->>'path')||'/'))))"""
EDITOR_SESSION_SCOPE_SQL = """EXISTS (SELECT 1 FROM jsonb_array_elements(%s::jsonb) g
    WHERE g->>'role'='editor' AND (g->>'kind'='project' OR (g->>'kind'='directory' AND
    (scope=g->>'path' OR starts_with(scope,(g->>'path')||'/')))))"""
