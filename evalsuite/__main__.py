"""Command line: python -m evalsuite {run,compare,bisect,dataset,versions,wording,pack,serve,mcp,openapi}"""
import argparse
import json
import sys
from pathlib import Path

from . import api, clusters, compare, datasets, manifest, registry, report, requirements
from . import bisect as _bisect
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
    run.add_argument("--base", help="in clusters.json, mark failure clusters absent from this "
                     "version as new")
    run.add_argument("--fail-on-fail", action="store_true",
                     help="exit 1 if any trial case fails or a label mismatches (for CI)")
    run.add_argument("--judge", choices=PROVIDERS,
                     help="add the advisory model judge (needs requirements-judge.txt)")
    run.add_argument("--judge-model", help="judge model name (default per provider)")
    run.add_argument("--judge-cache", help="judge result cache (default: OUT/judge_cache.json)")
    run.add_argument("--judge-criteria", metavar="FILE",
                     help="judge with this criteria version, a JSON file of name, steps and "
                     "by_request_type (default: the J1 rubric, version 1)")
    run.add_argument("--requirements", metavar="FOLDER",
                     help="also write requirements.json and requirements.md from the requirements "
                     "in FOLDER (PL42)")
    run.add_argument("--standards", default="standards", metavar="FOLDER",
                     help="standards for --requirements (default: standards)")
    run.add_argument("--langfuse", action="store_true",
                     help="also export datasets, runs and scores to Langfuse (LANGFUSE_* env)")
    run.add_argument("--langfuse-prefix", default="agent-evals", help="Langfuse dataset prefix")
    cmp.add_argument("base")
    cmp.add_argument("new")
    cmp.add_argument("--fail-on-regression", action="store_true",
                     help="exit 1 if any case regressed (for CI)")
    bis = commands.add_parser("bisect", help="find the first version where each case got worse")
    bis.add_argument("versions", nargs="+", help="versions, oldest first, for example v1 v2 v3")
    bis.add_argument("--case", help="only this case")
    bis.add_argument("--cases", default="cases", help="directory of test case files")
    bis.add_argument("--json", action="store_true", help="print JSON instead of lines")
    data = commands.add_parser("dataset", help="dataset version id, or the cases changed between two")
    actions = data.add_subparsers(dest="action", required=True)
    ver = actions.add_parser("version", help="print the dataset version id and split counts")
    ver.add_argument("--cases", default="cases", help="a folder, or REV:FOLDER at a git revision")
    dif = actions.add_parser("diff", help="cases added, removed or changed")
    dif.add_argument("old", help="a folder, or REV:FOLDER, for example main:cases")
    dif.add_argument("new", help="a folder, or REV:FOLDER")
    vers = commands.add_parser("versions", help="write versions.json from Langfuse prompt "
                               "management (PL16.R1); needs requirements-langfuse.txt")
    vers.add_argument("--from-langfuse", required=True, metavar="PROMPT",
                      help="the Langfuse prompt whose version labels name the versions")
    vers.add_argument("--label", action="append",
                      help="keep only this label (repeatable); each must exist")
    vers.add_argument("--out", help="write here, such as cases/versions.json; default: print")
    word = commands.add_parser("wording", help="write the labelled wording cases from their "
                               "templates (B14)")
    word.add_argument("--templates", default="cases-wording/templates/wording-templates.json")
    word.add_argument("--out", default="cases-wording", help="folder for the case files")
    word.add_argument("--check", action="store_true",
                      help="write nothing; exit 1 if a generated file is out of date")
    pack = commands.add_parser("pack", help="check packs, upgrade v1 cases, write persona drafts (M5)")
    pacts = pack.add_subparsers(dest="action", required=True)
    chk = pacts.add_parser("check", help="load every pack, adapter, policy and pack case; "
                           "exit 1 on an error")
    upg = pacts.add_parser("upgrade", help="print a v1 case folder as v2 cases of the disk pack")
    upg.add_argument("--cases", default="cases")
    upg.add_argument("--check", action="store_true",
                     help="print nothing; exit 1 if a v1 case cannot be upgraded")
    per = pacts.add_parser("personas", help="write packs/PACK/drafts/personas.json")
    per.add_argument("pack")
    per.add_argument("--check", action="store_true",
                     help="write nothing; exit 1 if the drafts are out of date")
    for sub in (chk, upg, per):
        sub.add_argument("--root", default=".", help="folder that holds packs/ and adapters/")
    serve = commands.add_parser("serve", help="serve the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    mcp = commands.add_parser("mcp", help="serve MCP tools over stdio (read-only)")
    mcp.add_argument("--cases", help="case folder the tools may use when given no cases")
    commands.add_parser("openapi", help="print the HTTP API's OpenAPI 3.1 description")
    return parser


def _pack(args):
    from . import packs, personas, upgrade
    from .models import InputError
    try:
        catalog = packs.load_catalog(args.root)
        if args.action == "personas":
            stale = personas.generate(args.root, args.pack, check=args.check)
            verb = "Out of date" if args.check else "Wrote"
            print(f"{verb}: packs/{args.pack}/drafts/{personas.DRAFT_FILE}" if stale
                  else "Persona drafts are up to date.")
            return 1 if args.check and stale else 0
        if args.action == "upgrade":
            raws = [upgrade.to_v2(c, catalog.adapters[upgrade.SYSTEM]) for c in load_cases(args.cases)]
            for case in load_cases(args.cases):
                upgrade.upgrade(case, catalog)   # raises if the pack cannot hold the case
            if not args.check:
                print(json.dumps(raws, indent=2))
            else:
                print(f"All {len(raws)} cases upgrade to v2.")
            return 0
        count = 0
        for name in sorted(catalog.packs):
            folder = Path(args.root) / "packs" / name / "cases"
            if folder.is_dir():
                count += len(load_cases(folder))
        print(f"{len(catalog.packs)} packs, {len(catalog.adapters)} adapters, "
              f"{sum(map(len, catalog.policies.values()))} policies and {count} pack cases load without error.")
        return 0
    except InputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def traced_policies(cases):
    """{policy id: severity} of the packs of the v2 cases, or None when all cases are v1."""
    roots = {c.pack_root for c in cases if getattr(c, "schema_version", 1) == 2}
    if not roots:
        return None
    from . import packs
    return {p.policy_id: p.severity for root in sorted(roots)
            for group in packs.load_catalog(root).policies.values() for p in group.values()}


def _requirements(args, cases):
    """(catalog, cases) when --requirements is given, after the floors are checked."""
    if not args.requirements:
        return None
    catalog = requirements.load(args.requirements, args.standards)
    requirements.trace(catalog, cases, traced_policies(cases))
    return catalog, cases


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "mcp":
        from . import mcp
        mcp.main(args.cases)
        return 0
    if args.command == "openapi":
        from . import openapi
        sys.stdout.flush()
        sys.stdout.buffer.write(openapi.dumps().encode("utf-8"))  # LF on every platform
        return 0
    if args.command == "wording":
        from . import wording
        stale = wording.generate(args.templates, args.out, check=args.check)
        verb = "Out of date" if args.check else "Wrote"
        print(f"{verb}: {', '.join(stale)}" if stale else "Generated wording cases are up to date.")
        return 1 if args.check and stale else 0
    if args.command == "pack":
        return _pack(args)
    if args.command == "serve":
        from .server import serve
        serve(args.host, args.port)
        return 0
    if args.command == "bisect":
        try:
            found = api.bisect(args.cases, args.versions, args.case)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        print(json.dumps(found, indent=2) if args.json else "\n".join(_bisect.lines(found)))
        return 0
    if args.command == "versions":
        from . import langfuse_export, langfuse_prompts
        from .models import InputError
        try:
            found = langfuse_prompts.version_map(langfuse_export.make_client(),
                                                 args.from_langfuse, args.label)
        except (InputError, ExportError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        text = json.dumps(found, indent=2, sort_keys=True) + "\n"
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8", newline="\n")
            print(f"Wrote {len(found)} versions to {args.out}")
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "dataset":
        try:
            if args.action == "version":
                out = datasets.version(datasets.load_at(args.cases))
            else:
                out = datasets.diff(datasets.load_at(args.old), datasets.load_at(args.new))
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        print(json.dumps(out, indent=2))
        return 0
    try:
        cases = load_cases(args.cases)
        versions = registry.load(args.cases)
        if args.command == "compare":
            result = api.compare_cases(cases, args.base, args.new, versions)
            compare.write(result, args.out)
            print(compare.markdown(result))
            return 1 if args.fail_on_regression and result["regressions"] else 0
        cache = args.judge_cache or Path(args.out) / "judge_cache.json"
        rubric = None
        if args.judge_criteria:
            if not args.judge:
                raise ValueError("--judge-criteria needs --judge")
            rubric = api.load_judge_criteria(args.judge_criteria)
            print(f"Judge criteria {rubric['version']}: {rubric['name']}")
        evaluated = {r.version for c in cases for r in c.runs}
        if args.version:
            evaluated &= {args.version}
        clusters.check_base(args.base, evaluated)   # before grading or any judge call
        traced = _requirements(args, cases)          # PL42.R3: floors fail before grading
        result, man = api.evaluate_cases(cases, args.version, args.judge, args.judge_model, cache,
                                         with_manifest=True, versions=versions,
                                         judge_criteria=rubric)
        failures = clusters.data(result["groups"], args.base)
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
    clusters.write(failures, args.out)
    manifest.write(man, args.out)
    if traced:
        requirements.write(requirements.data(*traced, groups, traced_policies(cases)), args.out)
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
