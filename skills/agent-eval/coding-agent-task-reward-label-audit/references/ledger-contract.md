# Reward-label ledger contract

The release manifest is a compact, execution-linked decision record. Raw logs and patches remain in the private campaign directory. Validation requires the separately frozen `campaign.json`; its exact bytes bind collection metadata, original task pins, and every planned trial's ID, kind, and expected outcome.

## Frozen campaign

The campaign contains `schema_version`, `campaign_id`, `collection`, `collection_revision`, `licenses`, and a complete `tasks` list. Each task freezes `task_id`, `base_commit`, original `statement_sha256` and `grader_sha256`, control patch and image digests, and `planned_trials`. Every planned trial contains a unique `trial_id`, its fixed `kind`, fixed expected outcome, and assigned `patch_sha256`. Predeclare IDs and kinds before candidate generation, then bind generated candidate bytes to those IDs and freeze this final file before grading. The release manifest's `campaign_sha256` binds its exact bytes.

## Top level

- `schema_version`: integer `1`.
- `campaign_sha256`: SHA-256 of the separately supplied frozen campaign file.
- `collection`: non-empty collection name.
- `collection_revision`: immutable revision or content digest.
- `licenses`: non-empty list of reviewed code, task-data, image, and generated-artifact terms.
- `tasks`: non-empty list of task records with unique IDs.

## Task record

Each task contains:

- `task_id`, `base_commit`, `statement_sha256`, `gold_patch_sha256`, `empty_patch_sha256`, `image_digest`, and `grader_sha256`;
- both `pre_repair_grader_sha256` and `pre_repair_statement_sha256` for `repair`; they bind the original campaign pins while current task digests bind the repaired release;
- `decision`: `keep`, `repair`, or `quarantine`;
- `planned_trial_ids`: unique frozen IDs;
- `trials`: exactly one terminal record per planned ID;
- `findings`: records with `finding_id`, `kind` (`false_negative`, `false_positive`, `infrastructure`, `leakage`, or `other`), and `status` (`resolved`, `open`, or `contested`);
- `post_repair_verified`: boolean, required true for `repair`.

## Trial record

- `trial_id`: matches one frozen ID.
- `kind`: `empty`, `gold`, `correct_alternative`, or `wrong_candidate`.
- `expected`: `pass` or `fail`.
- `attempts`: at least three clean attempts for `keep` or `repair`. A quarantined trial may use an empty attempt list when execution never started; the frozen trial record still remains present.

Every attempt contains:

- `outcome`: `pass`, `fail`, `unresolved`, or `infra_error`;
- `patch_sha256`, `statement_sha256`, `image_digest`, `grader_sha256`, `command_sha256`, and `log_sha256` as lowercase SHA-256 values;
- `evidence_path`: campaign-relative path without traversal;
- `duration_ms`: finite non-negative number.

The expected outcome is fixed by kind: `empty` and `wrong_candidate` must fail; `gold` and `correct_alternative` must pass. Trial ID, kind, expected outcome, and patch digest must match the frozen campaign. Every attempt, including quarantined evidence, binds to the task's current statement digest; every releasable attempt also binds to the current grader. Each attempt uses a canonical non-root path, and both its path and log digest are unique across the entire campaign. For each releasable task, attempts in one trial use one patch digest, empty and gold trials use their task pins, a correct alternative differs from gold, and patch digests are disjoint across trial kinds. Retries stay inside the trial; do not mint a new planned ID to hide a failure.

## Decision rules

`keep` and `repair` require:

- at least one stable `empty` trial expected to fail;
- at least one stable `gold` trial expected to pass;
- at least one stable accepted `correct_alternative`;
- at least one stable rejected `wrong_candidate`;
- no unresolved or infrastructure attempt;
- all findings resolved.

`repair` additionally requires `post_repair_verified: true`, original statement and grader digests equal to the frozen campaign, evidence that at least one current digest changed, and release attempts bound to the current statement and grader. `quarantine` may preserve unresolved evidence from multiple grader versions, but it does not enter the release set.

The bundled validator checks structure, finite values, SHA-256 shapes, path safety, exact planned/observed trial coverage, stable outcomes, and decision invariants. It proves manifest consistency, not that the referenced executions were honest; independently verify image identities and log bytes before release.
