import argparse
import json
import getpass
from uuid import UUID
import signal
import threading
from pathlib import Path

from .commands import configure_registry
from .config import Settings
from .core import connect
from .auth import set_password, username


def main():
    parser = argparse.ArgumentParser(prog="python -m ocean_backend.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker")
    commands.add_parser("admin").add_argument("username")
    create = commands.add_parser("user-create")
    create.add_argument("username")
    create.add_argument("--existing-user", type=UUID, help="Link to existing owner UUID")
    create.add_argument("--admin", action="store_true")
    commands.add_parser("password").add_argument("username")
    commands.add_parser("registry").add_argument("specification", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings.load()
        with connect(settings.dsn) as db:
            if args.command in {"user-create", "password"}:
                password = getpass.getpass("Password: ")
                if password != getpass.getpass("Confirm password: "):
                    raise ValueError("Password confirmation differs")
                user_id = set_password(db, args.username, password,
                    existing_user=getattr(args, "existing_user", None),
                    admin=getattr(args, "admin", False), replace=args.command == "password")
                print(user_id)
            elif args.command == "admin":
                result = db.execute("""UPDATE users SET admin=true WHERE id=(
                    SELECT user_id FROM local_credentials WHERE username=%s)""", (username(args.username),))
                if not result.rowcount:
                    raise ValueError("Unknown user")
            elif args.command == "registry":
                configure_registry(db, settings, json.loads(args.specification.read_text(encoding="utf-8")))
            else:
                from .worker import run

                stop = threading.Event()
                signal.signal(signal.SIGINT, lambda *_: stop.set())
                signal.signal(signal.SIGTERM, lambda *_: stop.set())
                run(db, settings, stop)
    except Exception:
        parser.exit(1, "Ocean command failed. Check configuration, schema and service diagnostics.\n")


if __name__ == "__main__":
    main()
