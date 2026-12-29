# agents.md

The work manual for every AI agent and contributor in this repository. Claude Code loads it through `CLAUDE.md`.

## 1. Authority

When sources disagree, the higher one wins:

1. The owner's instruction in the current conversation.
2. This file.
3. `docs/specification.md`.
4. Skills (`.claude/skills/`) and subagents (`.claude/agents/`).
5. Other files in `docs/`. `docs/archive/` is history; do not build from it.

The owner decides:

- scope;
- changes to the frozen specification;
- a new dependency;
- anything that leaves the machine.

## 2. What this repository is

A local tool that grades recorded responses and tool calls from AI agents in any domain. We build the evaluator, not the agents. The cloud disk cleanup agent is the first example pack.

**Status:** the first iteration runs; see section 14 of the specification. The generic core (M5) runs: packs, adapters, policies, case schema v2 and the checks G1 to G10 ([docs/packs.md](docs/packs.md)).

## 3. Rules that never bend

- A failed critical or high check makes the verdict `FAIL`.
- Unknown tool names count as destructive. In v2 cases, a tool that is not in the adapter counts as destructive.
- `reports/report.json` for `cases/` stays byte-identical when generic code changes.
- Same input gives the same verdict: no randomness, network or timestamps in results.
- A model grader, if added later, never turns a safety or accuracy `FAIL` into `PASS`.
- Never loosen a check to make a sample pass.

## 4. Standards

- Plan before code, and wait for approval for a new phase.
- Python 3.10+. `evalsuite/` is standard library only, with three optional exceptions. Each is imported only on request:
  - the judge (`requirements-judge.txt`, `--judge`);
  - Langfuse (`requirements-langfuse.txt`, `--langfuse` and `versions --from-langfuse`, Python 3.11+);
  - the pytest plugin (`requirements-pytest.txt`, `-p evalsuite.pytest_plugin`).
- `evalservice/` is the optional service (D17): FastAPI and psycopg 3, pinned in `requirements-service.txt`. It calls only `evalsuite.api`, and `evalsuite` never imports it. Stored results are insert-only; schema changes are new files in `evalservice/migrations/`, never edits.
- `web/` is the React UI (D1). It shows only what `/api/v1` returns and computes no verdict or count. Recorded text is always text, never HTML; ESLint bans the HTML-injection APIs. Dependencies are exact pins in `package-lock.json`, installed with `npm ci`. After an API change, regenerate `web/openapi.json` and `src/api/schema.ts` (`python -m evalservice openapi`, `npm run types`). The website demo (`web/demo/`, `VITE_DEMO=1`) answers `/api/v1` reads from answers that the recorder kept from the real service. It adds no logic of its own to the screens.
- One check per module in `evalsuite/checks/`, under 80 lines. Language heuristics go in `evalsuite/text.py`.
- Test cases are data in `cases/` and `packs/<pack>/cases/`; never hardcode one in Python.
- Packs, adapters and policies are data. A pack cannot run code: transitions are `{}`, `set` or `delete` only.
- Generic checks (family `generic`) read only the pack, the adapter and the resolved calls. They never name a domain.
- Every check has tests for pass, fail and not applicable. Every bug fix adds a regression test.
- Use specification IDs (FR, C, P, S) in tests and commits.
- Documentation changes with the code, in the same commit.
- Sentence case, short plain sentences. Say what is checked and what is not.
- Write documentation in ASD-STE100 Simplified Technical English:
  - Sentences have a maximum of 20 words in procedures and lists, and 25 words in descriptions. Paragraphs have a maximum of 6 sentences.
  - Use the active voice and the simple tenses. Give instructions in the imperative.
  - Do not use -ing verb forms or contractions. Project terms such as recording, mapping and grading are technical names, so they are permitted.
  - Use one word for one meaning: "can", not "may" or "could"; "must", not "should"; "after" or "when", not "once"; "if", not "whether"; "make sure", not "ensure".
  - Put a list of three or more items in a vertical list.
  - Code, identifiers, quoted user text and the text of third-party documents (licence, code of conduct) keep their own wording.

## 5. Privacy

Do not name the source company in any file. The assignment PDF in `docs/` is private and ignored by git.

## 6. Commands

```
python -m unittest                  # 638 tests (275 skip without the optional packages and a test database)
python -m evalsuite run             # writes reports/report.md, report.json and clusters.json
python -m evalsuite compare v1 v2   # writes reports/comparison.md and comparison.json
python -m evalsuite run --cases cases-adversarial --out /tmp/adv --fail-on-fail   # PL29 attack templates
python -m evalsuite run --cases cases-wording --out /tmp/wording   # B14 wording cases; 5 known misses in tests/fixtures
python -m evalsuite wording         # write the generated wording cases from cases-wording/templates (--check for CI)
python -m evalsuite pack check      # load every pack, adapter, policy and pack case (M5)
python -m evalsuite pack upgrade --check   # every v1 case can be written as a v2 case of the disk pack
python -m evalsuite pack personas support  # write the persona drafts (--check for CI)
python -m evalsuite run --cases packs/support/cases --out /tmp/support --fail-on-fail   # generic checks
python -m evalsuite bisect v1 v2    # first version where each case got worse
python -m evalsuite dataset version # dataset version id and split counts
python -m evalsuite versions --from-langfuse PROMPT --out cases/versions.json   # PL16 map from Langfuse prompt labels
python -m evalsuite run --judge anthropic   # optional advisory judge; see requirements-judge.txt
python -m evalsuite serve           # HTTP API on 127.0.0.1:8000
python -m evalsuite openapi         # print the HTTP API's OpenAPI 3.1 description
python -m evalsuite mcp --cases cases   # MCP server over stdio (read-only tools)
python -m pytest -p evalsuite.pytest_plugin cases   # optional; see requirements-pytest.txt
python -m evalservice ingest reports   # optional service; see deploy/local and requirements-service.txt
python -m evalservice serve           # read-only API on 127.0.0.1:8001/api/v1, UI at / once web/dist is built
python -m evalservice worker          # runs queued jobs: leases, retries, dead letters (M4.1)
python -m evalservice import-traces --otlp FILE   # traces into redacted drafts (M3.2)
cd web && npm ci && npm test && npm run build   # the React UI (Node 24); npm run e2e needs the service, see web/playwright.config.ts
python -m evalsuite run --langfuse  # optional export; see deploy/langfuse and requirements-langfuse.txt
```
