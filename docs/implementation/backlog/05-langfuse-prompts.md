# B5 Version map from Langfuse prompts (PL16.R1)

**Status: built.** `python -m evalsuite versions --from-langfuse PROMPT` reads the labels on a Langfuse prompt's versions and writes them as `versions.json`. PL16.R1 lets the map come from the case set or from Langfuse prompt management. M3.6 built the first; this builds the second.

| | |
|---|---|
| Code | [evalsuite/langfuse_prompts.py](../../../evalsuite/langfuse_prompts.py) (`version_map`), the `versions` command in [__main__.py](../../../evalsuite/__main__.py), the client from `langfuse_export.make_client` |
| Dependencies | none new: `requirements-langfuse.txt`, as for `--langfuse`. The module imports no SDK; the command loads it through `make_client` |
| Tests | [tests/test_langfuse_prompts.py](../../../tests/test_langfuse_prompts.py): 9 with a fake client, 3 for the command, 1 through the pinned SDK's prompt client on an httpx mock transport |
| Plan | [m4-operations.md, carried over from M3](../../milestones/m4-operations.md) |

## 1. Why

Teams that keep their prompts in Langfuse already label versions there, for example `production` or `v2`. If you write the same names into `versions.json` by hand, the two can become different. The command copies the labels instead.

## 2. High-level design

```mermaid
flowchart LR
    L["Langfuse prompt management<br/>prompt 'disk-cleanup'<br/>version 3: labels v2, production"] -->|"GET /api/public/v2/prompts<br/>GET .../prompts/{name}?version=n"| C["versions --from-langfuse"]
    C --> R["registry.parse"]
    R --> F["cases/versions.json"]
    F --> RUN["run, compare, ingest<br/>(offline, as in M3.6)"]
```

The map is read one time, by a person, into the file. Runs, comparisons, ingest and the service read the file as before. So a run never calls the network, and the same files still give the same results (agents.md section 3).

## 3. Low-level design

- **Mapping.** Each label on each version becomes a version name. Its entry is `{"prompt_version": "<prompt>@<version>", "model": config.model}`.
  - `latest` is skipped. Langfuse moves it to the newest version by itself, so it never names a fixed version.
  - Labels are unique in a prompt in Langfuse, so one name never maps two ways.
- **The model.** It comes from the version's `config.model`, the field Langfuse documents for model parameters. A labelled version without a non-empty string there is an error that names the version and the label. The command never guesses a model.
- **`--label`** keeps only the named labels, and each one must exist. Without it, every label but `latest` is written.
- **Bounds.** The prompt list is read page by page until the prompt is found. A prompt with more than 200 versions is refused before any version fetch. Because of this, one command makes a bounded number of calls.
- **Output.** The result goes through `registry.parse`, the same check as a hand-written file. It is written as JSON with sorted keys and an indent of 2. Without `--out` it is printed.
- **Errors.** These errors exit with code 2 and one line on stderr:
  - an absent SDK;
  - a failed auth check;
  - an unknown prompt;
  - an absent label or an absent model.

  Errors from the SDK during the reads are not caught, so they show in full.
- **Credentials.** `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`, as for `run --langfuse`.

## 4. Alternatives

- **Read Langfuse at run time.** Rejected: the run then depends on the network and on labels that can move. Because of this, the same cases can give different manifests. That breaks the rule that the same input gives the same result.
- **A version name per Langfuse version number.** Rejected: version numbers are not the names teams compare (`v1`, `v2`), and the map grows with every save.
- **A service route.** Not built: the map lives in the case set, which is a git folder. A person runs the command and opens a pull request, as with any other case change.

## 5. Verification

| Check | Result |
|---|---|
| `tests/test_langfuse_prompts.py` | 13 OK; with system Python 12 OK and 1 skip (no SDK) |
| The pinned SDK's prompt client | lists prompts, then gets each version with `GET`, on a mock transport; the map matches |
| Report determinism | `reports/report.json` byte-identical to main: the run path is unchanged |
| Full suite | 521 tests, 2 skipped with every package and the database. With system Python, 239 skip |

## 6. Changes for users

- `python -m evalsuite versions --from-langfuse PROMPT --out cases/versions.json` writes the map. Add `--label v1 --label v2` to write only those names.
- Put the model id in each labelled prompt version's config as `model`.

## 7. Limits

- Not run against a live Langfuse server. The test uses the pinned SDK on a mock transport.
- One prompt per command. A case set whose versions span several prompts needs the file merged by hand.
- The file is a snapshot. A label move in Langfuse changes nothing until the command runs again.
