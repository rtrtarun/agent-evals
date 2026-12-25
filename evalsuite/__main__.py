"""Command line: python -m evalsuite {run,compare,serve}"""
import argparse
import sys
from pathlib import Path

from . import api, compare, manifest, report
from .judge import JudgeError
from .langfuse_export import ExportError
from .models import load_cases

PROVIDERS = ("anthropic", "openai", "ollama")


def _parser():
    parser = argparse.ArgumentParser(prog="evalsuite", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="evaluate the cases and write report.md/json")
    cmp = commands.add_parser("compare", help="compare two versions and write comparison.md/json")
    for sub in (run, cmp):
        sub.add_argument("--cases", default="cases", help="directory of test case files")
        sub.add_argument("--out", default="reports", help="output directory")
    run.add_argument("--version", help="evaluate only this version")
    run.add_argument("--fail-on-fail", action="store_true",
                     help="exit 1 if any trial case fails or a label mismatches (for CI)")
    run.add_argument("--judge", choices=PROVIDERS,
                     help="add the advisory model judge (needs requirements-judge.txt)")
    run.add_argument("--judge-model", help="judge model name (default per provider)")
    run.add_argument("--judge-cache", help="judge result cache (default: OUT/judge_cache.json)")
    run.add_argument("--langfuse", action="store_true",
                     help="also export datasets, runs and scores to Langfuse (LANGFUSE_* env)")
    run.add_argument("--langfuse-prefix", default="agent-evals", help="Langfuse dataset prefix")
    cmp.add_argument("base")
    cmp.add_argument("new")
    cmp.add_argument("--fail-on-regression", action="store_true",
                     help="exit 1 if any case regressed (for CI)")
    serve = commands.add_parser("serve", help="serve the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "serve":
        from .server import serve
        serve(args.host, args.port)
        return 0
    try:
        cases = load_cases(args.cases)
        if args.command == "compare":
            result = api.compare_cases(cases, args.base, args.new)
            compare.write(result, args.out)
            print(compare.markdown(result))
            return 1 if args.fail_on_regression and result["regressions"] else 0
        cache = args.judge_cache or Path(args.out) / "judge_cache.json"
        result, man = api.evaluate_cases(cases, args.version, args.judge, args.judge_model, cache,
                                         with_manifest=True)
        if args.langfuse:
            sent = api.export_langfuse(cases, result, prefix=args.langfuse_prefix)
            for dataset, runs in sent.items():
                print(f"Langfuse {dataset}: sent {', '.join(runs['sent']) or 'nothing'}; "
                      f"already there {', '.join(runs['skipped']) or 'nothing'}")
    except (ValueError, JudgeError, ExportError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    groups = result["groups"]
    report.write(groups, args.out)
    manifest.write(man, args.out)
    if man["dirty"]:
        print("warning: uncommitted changes; manifest.json is marked dirty", file=sys.stderr)
    print(report.console(groups))
    for m in result["label_mismatches"]:
        print("label mismatch:", m["case_id"], m["version"], m["run_id"], m["label"], m["verdict"])
    print(f"Reports written to {args.out}/")
    failed = result["label_mismatches"] or any(g["verdict"] == "FAIL" for g in groups)
    return 1 if args.fail_on_fail and failed else 0


if __name__ == "__main__":
    sys.exit(main())
