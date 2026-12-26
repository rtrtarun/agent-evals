"""Command line: python -m evalservice {migrate,ingest,serve,openapi,audit-verify,retention,
                                        grant-service-admin,rotate-secret-key,service-login,
                                        worker,import-traces}

Needs requirements-service.txt and EVALS_DATABASE_URL (see deploy/local). These commands
run on the database host as its owner; they are the operator's tools, not an HTTP route.
serve may instead use the evals_service login (service-login sets its password), which
cannot migrate or leave the service's roles (security review SR-1). worker runs queued jobs
(M3.0) and may use that login too; it also runs the alert evaluator every minute (M4.4). import-traces stores traces as redacted draft cases
(M3.2): from an OTLP JSON or run export file, or from the tenant's Langfuse project.
"""
import argparse
import sys

from . import (alerts, audit, config, db, exports, imports, ingest, jobs, judging, retention,
               online, scoped, siem, synth, tenants, vault)
from .auth.guard import LOOPBACK


def _parser():
    parser = argparse.ArgumentParser(prog="evalservice", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply new database migrations")
    ing = commands.add_parser("ingest", help="store report.json and manifest.json from a folder")
    ing.add_argument("reports", help="folder written by python -m evalsuite run")
    ing.add_argument("--cases", default="cases", help="the case folder that produced it")
    ing.add_argument("--dataset", default="cases", help="dataset name to store it under")
    ing.add_argument("--tenant", default="local", help="tenant to store it in (default local)")
    srv = commands.add_parser("serve", help="serve the API and the UI")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8001)
    srv.add_argument("--web", default="web/dist", help="built UI folder, served at /")
    srv.add_argument("--auth", choices=("oidc", "local"),
                     help="sign-in (default: oidc if EVALS_OIDC_ISSUER is set, else local)")
    commands.add_parser("openapi", help="print /api/v1/openapi.json (no database needed)")
    ver = commands.add_parser("audit-verify", help="walk a tenant's audit chain (PL3.R4)")
    ver.add_argument("--tenant", default="local")
    ret = commands.add_parser("retention", help="delete runs over 1 year and audit over 7 (D6)")
    ret.add_argument("--dry-run", action="store_true", help="count, delete nothing")
    adm = commands.add_parser("grant-service-admin",
                              help="let a signed-in person create and delete tenants")
    adm.add_argument("email")
    adm.add_argument("--revoke", action="store_true")
    commands.add_parser("rotate-secret-key",
                        help="re-encrypt tenant secrets with the first EVALS_SECRET_KEY")
    commands.add_parser("service-login",
                        help="let evals_service log in with EVALS_SERVICE_PASSWORD (SR-1)")
    wrk = commands.add_parser("worker", help="run queued jobs, each once (M3.0)")
    wrk.add_argument("--once", action="store_true", help="run the ready jobs, then stop")
    wrk.add_argument("--poll", type=float, default=5.0, help="seconds between empty polls")
    wrk.add_argument("--tick-every", type=float, default=60.0,
                     help="seconds between the online poll (M4.8) and alert evaluator (M4.4) "
                          "cycles; 0 turns both off")
    imp = commands.add_parser("import-traces", help="store traces as redacted drafts (PL21)")
    imp.add_argument("--tenant", default="local", help="tenant to store them in (default local)")
    where = imp.add_mutually_exclusive_group(required=True)
    where.add_argument("--otlp", metavar="FILE", help="an OTLP JSON export")
    where.add_argument("--run-export", metavar="FILE",
                       help="a run export (agent-evals.run-export/1)")
    where.add_argument("--langfuse", action="store_true", help="the tenant's Langfuse project")
    imp.add_argument("--tag", help="only traces with this tag; required for Langfuse (D7)")
    imp.add_argument("--since", help="Langfuse: 7d, 24h or an ISO 8601 time")
    imp.add_argument("--until", help="Langfuse: an ISO 8601 time")
    imp.add_argument("--score-name", help="Langfuse: only traces with this numeric score...")
    imp.add_argument("--score-min", type=float, help="...at least this")
    imp.add_argument("--score-max", type=float, help="...at most this (low feedback)")
    imp.add_argument("--limit", type=int, default=100, help="most traces to import")
    imp.add_argument("--cluster", metavar="KEY", help="Langfuse: only traces whose online "
                     "score fell in this failure cluster (PL28.R4)")
    imp.add_argument("--share", type=float, metavar="F", help="keep about this share of the "
                     "traces read, the same ones every time, such as 0.05 (PL21.R7)")
    imp.add_argument("--new-tools", action="store_true", help="keep traces that call a tool "
                     "the checks do not know (PL21.R7); with --share, either keeps a trace")
    return parser


def _log_to_stderr(logging):
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logging.getLogger("evalservice").addHandler(handler)
    logging.getLogger("evalservice").setLevel(logging.INFO)


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "openapi":
        import json
        from .app import create_app
        doc = create_app("postgresql://unused", migrate_on_start=False,
                         settings=config.Settings(database_url="postgresql://unused")).openapi()
        sys.stdout.flush()
        sys.stdout.buffer.write((json.dumps(doc, indent=2) + "\n").encode("utf-8"))
        return 0
    try:
        if args.command == "migrate":
            done = db.migrate()
            print(f"applied {', '.join(done)}" if done else "database is up to date")
            return 0
        if args.command == "ingest":
            db.migrate()
            loaded = ingest.load(args.reports, args.cases)
            for note in loaded["notes"]:
                print(f"warning: {note}", file=sys.stderr)
            with db.connect() as conn:
                eid, outcome = ingest.store(conn, loaded, args.dataset,
                                            ctx=scoped.cli(args.tenant))
            message = {"stored": "stored", "exists": "already stored",
                       "comparison added": "already stored; comparison added"}[outcome]
            print(f"evaluation {eid}: {message}")
            return 0
        if args.command == "audit-verify":
            with db.connect() as conn:
                found = audit.verify(conn, scoped.cli(args.tenant))
            if found["valid"]:
                print(f"tenant {args.tenant}: {found['checked']} audit rows, chain intact"
                      + (f" (starts at {found['first_seq']} after retention)"
                         if (found["first_seq"] or 1) > 1 else ""))
                return 0
            print(f"tenant {args.tenant}: chain broken at row {found['broken']['seq']}: "
                  f"{found['broken']['reason']}", file=sys.stderr)
            return 1
        if args.command == "retention":
            with db.connect() as conn:
                counts = retention.run(conn, dry_run=args.dry_run)
            verb = "due" if args.dry_run else "deleted"
            print(", ".join(f"{table} {n} {verb}" for table, n in counts.items()))
            return 0
        if args.command == "grant-service-admin":
            import psycopg
            with psycopg.connect(db.database_url()) as owner:
                changed = tenants.grant_service_admin(owner, args.email, not args.revoke)
            if not changed:
                print(f"error: no signed-in user {args.email}", file=sys.stderr)
                return 2
            print(f"{args.email}: service admin {'removed' if args.revoke else 'granted'}")
            return 0
        if args.command == "service-login":
            import os
            db.migrate()
            db.set_service_password(None, os.environ.get("EVALS_SERVICE_PASSWORD") or "")
            print("evals_service can log in; serve with EVALS_DATABASE_URL="
                  "postgresql://evals_service:PASSWORD@HOST:PORT/DB")
            return 0
        if args.command == "worker":
            import logging
            _log_to_stderr(logging)
            db.start()   # migrate as the owner; as evals_service, refuse an old schema
            settings = config.from_env()
            imports.install(settings)
            synth.install(settings)
            judging.install(settings)
            alerts.install(settings)
            online.install(settings)
            exports.install(settings)
            from . import tracing
            tracing.setup("agent-evals-worker")   # only if an OTLP endpoint is set (PL7)
            if not jobs.HANDLERS:
                print("worker: no job kinds are handled yet", file=sys.stderr)

            def tick(conn):   # the online poll first, so its alerts see this cycle's scores
                tenants.measure_storage(conn)   # PL1.R5: once an hour
                online.poll_all(conn, settings)
                alerts.evaluate_all(conn)
                siem.forward_all(conn, settings)   # PL3.R5: only when EVALS_SIEM_URL is set

            with db.connect() as conn:
                ran = jobs.work(conn, once=args.once, poll=args.poll,
                                tick=tick if args.tick_every > 0 else None,
                                every=args.tick_every)
            print(f"ran {ran} jobs")
            return 0
        if args.command == "import-traces":
            import logging
            _log_to_stderr(logging)
            db.migrate()
            with db.connect() as conn:
                counts = imports.cli(conn, scoped.cli(args.tenant), args, config.from_env())
            print(", ".join(f"{n} {name}" for name, n in counts.items()))
            if counts["held"]:
                print(f"warning: {imports.held_message(counts)}", file=sys.stderr)
                return 1
            return 0
        if args.command == "rotate-secret-key":
            with db.connect() as conn:
                count = tenants.rotate_secrets(conn, config.from_env())
            print(f"re-encrypted {count} tenant secrets with the first key")
            return 0
        settings = config.from_env(auth=args.auth)
    except (db.MigrationError, ingest.IngestError, ValueError,   # SourceError is a ValueError
            vault.SecretsOff, vault.SecretUnreadable) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if settings.auth == "local" and args.host not in LOOPBACK:
        print(f"error: local mode signs everyone in as admin; it serves 127.0.0.1 only, "
              f"not {args.host}. Set EVALS_OIDC_ISSUER for sign-in.", file=sys.stderr)
        return 2
    import logging
    import uvicorn
    from .app import create_app
    _log_to_stderr(logging)   # refused requests, one JSON line each (SR-4)
    print(f"sign-in: {settings.auth}", file=sys.stderr)
    from . import tracing
    if tracing.setup("agent-evals-service"):   # only if an OTLP endpoint is set (PL7)
        print("tracing: OTLP export on", file=sys.stderr)
    uvicorn.run(create_app(web_dir=args.web, settings=settings), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
