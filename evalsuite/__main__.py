"""Command line: python -m evalsuite {run,compare}"""
import argparse
import sys
from pathlib import Path

from . import compare, engine, judge, report
from .models import InputError, load_cases

PROVIDERS = ("anthropic", "openai", "ollama")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="evalsuite", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "compare"):
        sub = commands.add_parser(name)
        sub.add_argument("--cases", default="cases", help="directory of test case files")
        sub.add_argument("--out", default="reports", help="output directory")
        if name == "run":
            sub.add_argument("--version", help="evaluate only this version")
            sub.add_argument("--fail-on-fail", action="store_true",
                             help="exit 1 if any trial case fails or a label mismatches (for CI)")
            sub.add_argument("--judge", choices=PROVIDERS,
                             help="add the advisory model judge (needs requirements-judge.txt)")
            sub.add_argument("--judge-model", help="judge model name (default per provider)")
            sub.add_argument("--judge-cache",
                             help="judge result cache (default: OUT/judge_cache.json)")
        else:
            sub.add_argument("base")
            sub.add_argument("new")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases)
        if args.command == "compare":
            result = compare.compare(engine.evaluate(cases), args.base, args.new)
            compare.write(result, args.out)
            print(compare.markdown(result))
            return 0
        groups = engine.evaluate(cases, args.version)
        if not groups:
            raise InputError(f"no runs for version {args.version!r}")
        if args.judge:
            cache = judge.Cache(args.judge_cache or Path(args.out) / "judge_cache.json")
            judge.apply(cases, groups, judge.DeepEvalJudge(args.judge, args.judge_model), cache)
    except (ValueError, judge.JudgeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    report.write(groups, args.out)
    print(report.console(groups))
    mismatches = engine.label_mismatches(groups)
    for mismatch in mismatches:
        print("label mismatch:", *mismatch)
    print(f"Reports written to {args.out}/")
    failed = mismatches or any(g["verdict"] == "FAIL" for g in groups)
    return 1 if args.fail_on_fail and failed else 0


if __name__ == "__main__":
    sys.exit(main())
