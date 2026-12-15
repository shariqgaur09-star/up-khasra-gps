"""Command-line entry points: ``python -m app.cli seed [--file PATH]``."""

import argparse
import getpass
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory, session_scope
from app.models.enums import RoleName
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.auth_service import AuthService
from app.services.seed_service import SeedService, load_seed_file


def _seed(args: argparse.Namespace) -> int:
    settings = get_settings()
    data = load_seed_file(Path(args.file) if args.file else None)
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            report = SeedService(session).apply(data)
    finally:
        engine.dispose()
    print(
        f"roles created: {report.roles_created}; villages created: {report.villages_created}; "
        f"already present: {report.villages_existing}"
    )
    return 0


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match")
    return first


def _create_user(args: argparse.Namespace) -> int:
    settings = get_settings()
    password = _read_password(args.password_stdin)
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            user = AuthService(session, settings).create_user(
                args.email, args.name, password, [RoleName(r) for r in args.role], SYSTEM_CONTEXT
            )
            user_id = user.id
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"created user {args.email} ({user_id}) with roles {args.role}")
    return 0


def _seed_demo(args: argparse.Namespace) -> int:
    from collections.abc import Iterator
    from contextlib import contextmanager

    from sqlalchemy import select

    from app.devtools.synthetic_demo import DEMO_VILLAGE_CODE, SAMPLE_POINTS, build_demo_village
    from app.models.geography import Village
    from app.services.storage import build_storage

    settings = get_settings()
    if settings.environment == "production":
        print("error: refusing to create synthetic demo data in production", file=sys.stderr)
        return 1
    engine = build_engine(settings)
    factory = build_session_factory(engine)

    @contextmanager
    def scope() -> Iterator[Session]:
        with session_scope(factory) as s:
            yield s

    try:
        with session_scope(factory) as session:
            existing = session.scalar(
                select(Village).where(Village.village_code == DEMO_VILLAGE_CODE)
            )
            if existing is not None and existing.current_published_version_id is not None:
                print(f"{DEMO_VILLAGE_CODE} already published; nothing to do")
            else:
                demo = build_demo_village(session, scope, settings, build_storage(settings))
                print(f"published {demo.village_code} (map version {demo.map_version_id})")
    finally:
        engine.dispose()
    print("SYNTHETIC sample positions (lon, lat):")
    for name, (lon, lat) in SAMPLE_POINTS.items():
        print(f"  {name:24s} lat={lat:.7f} lng={lon:.7f}")
    return 0


_REMOVE_DEMO_SQL = [
    "CREATE TEMP TABLE demo_v AS SELECT id FROM villages WHERE village_code = :code",
    "UPDATE villages SET current_published_version_id = NULL WHERE id IN (SELECT id FROM demo_v)",
    "DELETE FROM khasra_plots WHERE village_id IN (SELECT id FROM demo_v)",
    "DELETE FROM processing_jobs WHERE village_id IN (SELECT id FROM demo_v)",
    "DELETE FROM map_versions WHERE village_map_id IN "
    "(SELECT id FROM village_maps WHERE village_id IN (SELECT id FROM demo_v))",
    "DELETE FROM village_maps WHERE village_id IN (SELECT id FROM demo_v)",
    "DELETE FROM villages WHERE id IN (SELECT id FROM demo_v)",
    "DELETE FROM tehsils t WHERE code = 'SYN' AND NOT EXISTS "
    "(SELECT 1 FROM villages v WHERE v.tehsil_id = t.id)",
    "DELETE FROM districts d WHERE code = 'SYN' AND NOT EXISTS "
    "(SELECT 1 FROM tehsils t WHERE t.district_id = d.id)",
    "DELETE FROM states s WHERE code = 'SYN' AND NOT EXISTS "
    "(SELECT 1 FROM districts d WHERE d.state_id = s.id)",
]


def _remove_demo(args: argparse.Namespace) -> int:
    from sqlalchemy import text

    from app.devtools.synthetic_demo import DEMO_VILLAGE_CODE

    settings = get_settings()
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            for sql in _REMOVE_DEMO_SQL:
                session.execute(text(sql), {"code": DEMO_VILLAGE_CODE})
    finally:
        engine.dispose()
    print(f"removed {DEMO_VILLAGE_CODE} database records (stored files are left in storage)")
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_logging(get_settings().log_level)
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed", help="Idempotently import roles and village metadata")
    seed.add_argument("--file", help="Metadata JSON file (default: bundled initial metadata)")
    seed.set_defaults(func=_seed)
    cu = sub.add_parser("create-user", help="Create a staff user (password via prompt or stdin)")
    cu.add_argument("--email", required=True)
    cu.add_argument("--name", required=True)
    cu.add_argument("--role", action="append", required=True, choices=[r.value for r in RoleName])
    cu.add_argument(
        "--password-stdin", action="store_true", help="Read the password from standard input"
    )
    cu.set_defaults(func=_create_user)
    demo = sub.add_parser(
        "seed-synthetic-demo",
        help="Publish a clearly labelled SYNTHETIC demo village (not in production)",
    )
    demo.set_defaults(func=_seed_demo)
    rm = sub.add_parser("remove-synthetic-demo", help="Delete the SYNTHETIC demo village")
    rm.set_defaults(func=_remove_demo)
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
