"""Command line: python -m evalservice {migrate,ingest,serve}

Needs requirements-service.txt and EVALS_DATABASE_URL (see deploy/local).
"""
import argparse
import sys

from . import db, ingest


def _parser():
    parser = argparse.ArgumentParser(prog="evalservice", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply new database migrations")
    ing = commands.add_parser("ingest", help="store report.json and manifest.json from a folder")
    ing.add_argument("reports", help="folder written by python -m evalsuite run")
    ing.add_argument("--cases", default="cases", help="the case folder that produced it")
    ing.add_argument("--dataset", default="cases", help="dataset name to store it under")
    srv = commands.add_parser("serve", help="serve the read-only API and the UI")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8001)
    srv.add_argument("--web", default="web/dist", help="built UI folder, served at /")
    commands.add_parser("openapi", help="print /api/v1/openapi.json (no database needed)")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "openapi":
        import json
        from .app import create_app
        doc = create_app("postgresql://unused", migrate_on_start=False).openapi()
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
                eid, outcome = ingest.store(conn, loaded, args.dataset)
            message = {"stored": "stored", "exists": "already stored",
                       "comparison added": "already stored; comparison added"}[outcome]
            print(f"evaluation {eid}: {message}")
            return 0
    except (db.MigrationError, ingest.IngestError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    import uvicorn
    from .app import create_app
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"warning: listening on {args.host} with no authentication", file=sys.stderr)
    uvicorn.run(create_app(web_dir=args.web), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
