# B12 A default request type for online traces (PL22)

**Status: built.** M4.8 graded a live trace only when it carried a `request_type:<type>` tag. A trace without one was stored as `not_gradable`. On 2026-12-26 the owner decided that each tenant can set a default request type in Settings for these traces. D11's 5% rate and daily cap stay fixed.

"Untagged" here means a trace with no request type tag. The tenant's online tag (D7) is still needed: without it, a trace is not sampled at all.

| | |
|---|---|
| Schema | Migration [0031_online_default_type.sql](../../../evalservice/migrations/0031_online_default_type.sql) adds two columns: `online_settings.default_request_type` and `online_scores.request_type_default` |
| Scoring | `DEFAULT_TYPES` and `online_case(..., default_type)` in [online.py](../../../evalservice/online.py). `score` marks each result. The OTLP receiver and the `online_score` job both read the tenant's default when they score |
| API | `default_request_type` on `PUT` and `GET /api/v1/online/settings` (`OnlineSettingsRequest` and `OnlineSettings` in [schemas.py](../../../evalservice/schemas.py)) |
| Web | A "Default request type" select in the online section of Settings ([Settings.tsx](../../../web/src/pages/Settings.tsx)) |
| Tests | 1 scoring test and 2 with Postgres in [test_online.py](../../../tests/test_online.py); 1 new web test and one updated in [online.test.tsx](../../../web/src/pages/online.test.tsx) |

## 1. Rules

- **A tag on the trace wins.** The default applies only when the trace has no `request_type:` tag.
- **A tag that names an unknown type stays not gradable.** The default does not cover a mistake in a tag.
- **Permitted defaults:** `read_only`, `cleanup_unconfirmed` or `explanation`. The default can never be `cleanup_confirmed`.
  - A confirmation belongs to one conversation, so a tenant-wide setting cannot give one.
  - With a default type, `confirmed:<disk id>` tags are ignored, as they are for any type other than `cleanup_confirmed`.
  - So a default never lets a deletion pass as confirmed.
- **Marked.** Each score records `request_type_default`: true when its type came from the default. Verdicts that depend on the setting can be told apart later.
- **Read at scoring time.**
  - The receiver reads the default when it scores a request.
  - The `online_score` job reads it when the job runs.
  - Scores already stored keep their type. Scores are insert-only, and a trace is scored one time.
- **No default** means that nothing changes from M4.8. The trace is `not_gradable`, with the reason "the trace has no request_type:<type> tag and the tenant sets no default".
- **Setting it.**
  - `PUT /api/v1/online/settings` sets every field together. A request that leaves out `default_request_type` clears it.
  - The web form always sends the field.
  - An unknown or confirmed type is refused with 400.
  - The change is in the `online.settings` audit row.

## 2. Alternatives

- **Guess the type from the request text.** M4.8 refused this, and the reason still holds: the verdict then depends on a heuristic that no check owns.
- **A rule from the agent's metadata,** such as a span attribute. Different agents name it differently. A tag is already the contract for the type and for confirmed disks.
- **Permit `cleanup_confirmed` as the default.** Refused, for the reason in section 1.
- **Count defaulted traces in the receiver's answer.** The stored flag is enough for a query. The answer's counts are also the audit row, which stays as M4.8 defined it.

## 3. Verification

| Test | Shows |
|---|---|
| `test_b12_a_tenant_default_types_only_traces_without_a_type_tag` | With a default, every source of the fixture trace without a type tag gets the offline verdict, and the default is marked. A type tag wins over the default. An unknown tag stays not gradable. No default, `cleanup_confirmed` or an unknown default leaves the trace not gradable. `confirmed:` tags give no confirmed disks under a default |
| `test_b12_the_default_request_type_is_a_setting_and_marks_its_scores` (Postgres) | Without a default, an untyped trace is not gradable. `cleanup_confirmed` is refused (400). The setting is saved, returned and audited one time. An untyped trace is then scored and marked, and a typed one is not marked. A `PUT` without the field clears it |
| `test_b12_a_polled_trace_without_a_type_tag_takes_the_default` (Postgres) | The Langfuse poll and the `online_score` job score an untyped trace with the default, mark it, and write the scores back |
| Web | The select has no `cleanup_confirmed` option. The form sends the chosen type, or `null` |
