# Verification plan evidence

This design covers [computed-target review](https://github.com/yzm1/boundver/issues/131),
[hypothetical path impact](https://github.com/yzm1/boundver/issues/76), and
[the shared planning contract](https://github.com/yzm1/boundver/issues/208).

## Consumer contract

Keep the current review and plan defaults and their v1 schemas. Consumers opt
into a new plan version with an explicit evidence class. The version and
evidence class are mandatory discriminators. A consumer that supports only
v1 must reject the new version.

| Evidence class | Source and claim |
| --- | --- |
| Reconciled | Both immutable endpoints passed the existing reconciliation checks. The plan routes tests for the observed range. |
| Computed | The base passed reconciliation. The target was recomputed from one captured immutable tree. Its stored lock status and identity are reported separately. |
| Hypothetical | A captured declaration snapshot was evaluated against proposed repository-relative paths. The plan reports possible effects, including for paths that do not yet exist. |

The plan carries source identities, effective routing policy, selected
components and slices, explanations for selection, and completeness.
A complete empty selection is valid. Invalid configuration, missing source
objects required by the analysis, or a guardrail that prevents complete
selection must fail without publishing a usable partial matrix. Presentation
limits may shorten human output while preserving machine selection and its
counts.

## Computed-target review

Resolve the base and target once and use the captured objects throughout.
With merge-base selection, the effective base is the reconciled anchor.
Validate the target config normally and generate its lock state in memory.
Use the computed graph and fingerprints for review, including both endpoint
graphs when relationships change. Bind the target config object, stored lock
object and status (or explicit absence), generated state digest, and provider
identities to the result. A stale stored lock confers no authority over the
computed result.

Default review keeps its existing endpoint checks. Computed evidence is
routing-only and cannot satisfy the separate lock integrity gate. The CLI,
GitHub Action and GitLab component must offer equivalent explicit selection
and fail closed for unsupported or incomplete results.

## Hypothetical paths

Treat input as data. Normalize and bound repository-relative paths before
matching them against the captured declarations, including roots, facet
selectors, version inputs and derivations. Follow generated outputs through
chained derivations and inherited version inputs within the same work budget.
Route possible impact through declared consumer and slice relationships. Report which declaration matched
and preserve per-root reasons. A path match predicts scope without proving
that a fingerprint will change.

## Acceptance

Use an immutable periodic-lock fixture with an unreconciled target at least
90 commits from the anchor, plus the public heterogeneous fixture. Check
expected selected and excluded tests, output determinism, scope changes
between endpoints, incomplete evidence, and compatibility of existing v1
consumers. Keep analysis offline and read-only.

The computed-target CLI form is
`boundver review BASE..TARGET --computed-target --format plan`. The GitHub
Action and GitLab component expose a `computed-target` input for review
operations. On GitHub, consume the routing outputs only when
`selection-complete` is true and the reported schema is the expected version.

The computed artifacts have offline-validatable
[review](https://github.com/yzm1/boundver/blob/main/spec/cli-output.review-v2.schema.json) and
[plan](https://github.com/yzm1/boundver/blob/main/spec/cli-output.plan-v2.schema.json) schemas.

Use `boundver predict --format json path/to/new-file` for hypothetical
routing against the committed HEAD declarations. Give both old and new paths
for a rename. Use `--paths-file -` to read one UTF-8 path per line from stdin.
Git ignore rules describe checkout tracking. They do not suppress a proposed
path that might be added explicitly.

Use `boundver review BASE..TARGET --format plan --plan-version 2` to receive
explicit reconciled evidence. Review without that option retains the v1
contract. Consumers can use `selection.test_components` and
`selection.test_slices` across v2 evidence classes after checking completeness
and accepting the evidence class.
