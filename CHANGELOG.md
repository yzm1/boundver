# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security

- Restrict the short-lived release review token to the credentialed audit and harden the Bash and PowerShell launchers against executable and startup-file redirection.
- Refresh the pinned Debian security snapshot to pick up the trixie OpenSSL fixes for CVE-2026-107494 and CVE-2026-124709.

## [0.19.0] - 2026-12-02

### Upgrade contract

- Semantic config: `boundver-semantic-config/v3`
- Lock schema: `boundary-lock/v4`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Immutable checkout validation

- Validate HEAD and index selectors against captured Git entries. Working-tree
  validation continues to check live filesystem containment.

### Verification planning

- Add `review --computed-target` for periodic lockfile workflows. The
  reconciled base anchors the comparison and the committed target supplies
  computed routing evidence.
- Add `predict` for proposed paths, including generated inputs, version
  inheritance and downstream consumers.
- Publish v2 plan and computed-review schemas. Existing review output keeps
  its v1 contract by default. Computed and hypothetical plans record their
  evidence class, and computed review keeps lock integrity in a separate
  verification step.
- Support computed-target operation in the GitHub Action and GitLab component.

## [0.18.0] - 2026-11-27

### Upgrade contract

- Semantic config: `boundver-semantic-config/v3`
- Lock schema: `boundary-lock/v4`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Git and checkout reliability

- Allow operators to set `BOUNDVER_GIT_CONFIG_QUERY_TIMEOUT_SECONDS` to a whole
  number from 1 to 300 seconds. The default remains 10 seconds.
- Reuse captured tracked paths during working-tree validation. Git filter
  configuration is still checked before Git operations that require it.
- Distinguish Git timeouts and version-read failures in validation and lock
  generation diagnostics.

### Scale and dependency impact

- Extend synthetic adoption and generation profiling to 250 components. Test
  working-tree validation against the same Git work ceiling at 100 and 250.
- Avoid sorting each component's consumer list during graph traversal. Keep
  sorted results, cycle handling, and separate attribution for each drift root.
- Exercise deep chains, fan-out, changed declarations between review
  endpoints, inherited versions, and bounded preview output at release scale.

## [0.17.1] - 2026-11-27

### Upgrade contract

- Semantic config: `boundver-semantic-config/v3`
- Lock schema: `boundary-lock/v4`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Container and release reliability

- Refresh pinned Python and Debian container inputs, including Debian's fix
  for the `libzstd1` vulnerability CVE-2026-124851.
- Bound the full Git source download and publish the archive only after its
  integrity checks pass.
- Recover container publication from a retained, verified build artifact
  after a release workflow times out.

## [0.17.0] - 2026-11-12

### Upgrade contract

- Semantic config: `boundver-semantic-config/v3`
- Lock schema: `boundary-lock/v4`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

Existing supported locks do not need regeneration merely to upgrade. Adding
new declarations such as `version_source.repo_file` changes the declared
configuration and requires a normal reviewed lock update. Historical inspection
does not migrate incompatible digests or assert deployment provenance.

### Container security

- Build container Git from authenticated upstream Git 2.50.2, including the
  November upstream security fixes, without HTTP client and optional scripting
  dependencies. Pin the archive/signature/key digests and signer fingerprints;
  verify the uncompressed tar signature before extraction. Include original source,
  licences and complete build recipes in the image. Check native executable
  hardening and dependencies, SHA1 collision detection, and byte-identical Git
  packages from two clean source extractions. This is not a general-purpose Git
  image or a claim that the remaining base-image findings are patched; existing
  expiry, review and independent vulnerability-scan gates still apply.
- Correct three stale Debian Git findings only after checking the exact image's
  upstream-fixed source, build recipe, installed executable hashes and package
  identity. Generate temporary, externally image-bound VEX for these three
  fixes only; retain unfiltered and independent fixable-only scans, account for
  every raw finding, and preserve the existing residual-risk expiry. This does
  not accept vulnerable Git or introduce a general CVE suppression switch.
- Narrow the temporary container exception policy to the 11 previously
  accepted CVEs / 47 package pairs still present in the amd64 candidate.
  Remove obsolete curl, Expat and Kerberos entries and unnecessary Perl package
  entries. No new risk is accepted and the November 22 expiry is unchanged;
  both final release platforms must still pass the full scan gates.
- Exclude ignored Ruff and Hypothesis caches from release-surface inventory,
  preventing transient tool-cache changes from blocking readiness checks.
  Changes to actual release inputs still fail closed.

### Added

- Deployment comparison follows component facet overrides and aggregate slice
  gates, even when affected rows are hidden by presentation limits. Reports
  expose effective policies and separate slice changes; unavailable selected
  facets fail closed instead of treating null digests as agreement.

- Component `why` now reports recorded/current version values and explicit
  changed, unchanged or unavailable status, matching slice and generation
  reports without treating version movement as compatibility or deployment proof.

- Added read-only `diff --format upgrade-json` for strict supported v3/v4
  historical record inspection. Reports separate header/config contracts,
  provider identities, component value equality and slice metadata. Equal
  values across incompatible contracts remain incomparable, not migrated or
  verified. Normal verification and migration still refuse old digest contracts.

- Added read-only `generate --dry-run --format changes-json` and
  `diff --format changes-json` reports for component/facet differences, explicit
  version status and slice changes. Summary/row limits preserve counts;
  incompatible declarations or provider contracts are marked incomparable.
  Existing JSON lock/diff output is unchanged. Reports neither publish locks
  nor replace current-lock verification or attest deployment provenance.

- Added `why --slice NAME` with deterministic text/JSON explanations of slice
  drift, contributing members, changed facets and version movement. Summary
  and row limits preserve complete counts. Incompatible declarations/provider
  contracts and unavailable facets fail closed; lock-source provenance remains
  explicitly unavailable rather than inferred from history.

- Added `verify --format scoped-json` to separate requested selection, actual
  computation dependencies, selected fingerprint drift and repository-level
  diagnostics. The existing JSON shape and aggregate gating remain unchanged;
  unknown component selections now produce a structured JSON failure.
  Scoped text output also distinguishes a clean selected fingerprint comparison
  from global integrity failures; `--changed-from` still verifies full integrity.

- Added read-only `compare-deployment --environment NAME --ref LOCAL_REF`,
  with text/JSON output, summary counts and bounded component/slice listings. It
  requires a reconciled reference lock and compatible declarations, computes
  current contracts without refreshing a lock, and never fetches or moves refs.
  Environment labels are operator assertions, not deployment attestations;
  current-lock integrity still requires a separate `verify` command.

- Added opt-in `generate --timeout SECONDS` for a computation deadline before
  controller-managed publication. It supervises an owned worker, validates the
  result and rejects late publication. Commit/output latency is not hard
  wall-time bounded; native custom providers remain trusted, not sandboxed.

- Added opt-in `generate --progress` and `--timing` diagnostics on stderr,
  with bounded phase/component reporting and explicit publication outcomes.
  JSON stdout and persisted lock identities are unchanged. These diagnostics
  do not enforce an execution deadline.

- Added `version_source.repo_file` for an explicit repository-root-relative
  version manifest outside a component. Existing `file` paths remain
  component-relative. Both use the same captured-source, tracking, regular-file,
  bounded-parser and symlink safeguards. Changed-component reporting and
  diagnostics include shared readers and transitive version inheritors without
  treating external version bytes as boundary content or weakening full-lock
  verification. Existing config and fingerprint algorithms are unchanged; using
  the new declaration is an intentional semantic-config change.

- Made declaration coverage useful on large repositories with repeatable
  `--component` and literal `--path-prefix` filters, per-facet summary counts,
  `--summary`, and bounded `--limit` listings. The new
  `boundver-declaration-coverage/v2` output separates completed analysis from
  filtered scope and truncated presentation. Strict gating counts uncovered
  entries even when no uncovered paths fit in the listing. Real work and
  document-size budgets still fail closed; exclusions are not required merely
  to fit an output limit.

- Added `--source head|index|working-tree` to `validate-config` and its
  `check-config` alias. The default remains working-tree. HEAD validation reads
  config, declarations, warnings and derivation receipts from its captured
  commit without writing the shared index, even when another session holds
  `index.lock` or the checkout has unrelated dirty files.
- Added a local 58-component adoption profiling fixture covering separate
  validation, verification and generation, shared derivation inputs, version
  inheritance and tags. Synthetic measurements do not reproduce or claim to
  resolve reported downstream generation latency.

### Changed

- Corrected the merge/re-lock workflow: resolve and explicitly stage reviewed
  source/config and a temporary generated-lock placeholder before full index
  regeneration. Real merge tests show that even a lock-only unmerged index
  prevents coherent working-tree capture. Added shared-checkout guidance for
  validation contention, source inputs and manual atomic relocking; no automatic
  staging, conflict resolution or new wrapper is introduced.

- `why --source head` no longer infers its changed-file base from the commit
  that introduced a lock entry. That commit is not proof of the generating
  source. Fingerprint drift remains available; pass `--base-ref` explicitly
  for a source comparison. This does not attest lock provenance or deployment.
  `explain --source head` likewise requires an explicit `--base-ref`; without
  one it exits 2 rather than guessing an old source from lock history.

- Declaration-only config validation no longer incorrectly requires custom
  providers to have been runtime-registered when runtime validation is disabled.
  Explicit provider-name cross-checks remain enforced; normal validation still
  imports only with operator authorization and checks runtime registration.

- HEAD generation no longer fingerprints the working tree and captures the
  shared index merely to print an advisory warning. Request that extra scan
  explicitly with `--inspect-working-tree`; it retains the existing bounded
  no-fetch/filter/fsmonitor safeguards and never changes generation inputs.
  Source context stays visible, canonical lock bytes are unchanged, and a
  local CLI profile enforces zero default working-tree reads/index captures
  plus measured process/relative-latency budgets. This does not claim to
  resolve all downstream generation latency.

### Fixed

- The release launcher decodes GitHub CLI output as strict UTF-8, independent
  of the Windows ANSI code page. Unicode in API responses no longer crashes
  release checks; invalid UTF-8 still fails closed.

- Refreshed vulnerable automation-tool pins and their wheel-hash evidence,
  including pip's vendored certificate bundle. Hook tooling in the CI profile
  requires Python 3.11+; the CLI, Action and core tests retain Python 3.10.

- Timeout workers use the controller's runtime-version resolver, so source
  checkouts without distribution metadata no longer reject their own worker
  as a different runtime. Genuine runtime mismatches remain fatal.

- Lock publication refuses destinations that alias declared version inputs,
  including repository-root files outside component roots. Direct, timed,
  scoped and API generation cannot overwrite a shared version manifest;
  filesystem aliases receive the same protection.

## [0.16.0] - 2026-10-07

### Upgrade contract

- Semantic config: `boundver-semantic-config/v3`
- Lock schema: `boundary-lock/v4`
- Fingerprint compatibility: `digest-changing`
- Lock regeneration: `required`

### Added

- Added tiered test assurance derived from a 620-obligation review: a bounded
  required PR tier, a scheduled and pre-release exhaustive tier, and a curated
  12-fault mutation catalog covering high-risk Git, hashing, lock, glob,
  provider, and output contracts. The release verifier runs both the complete
  test corpus and mutation gate before packaging.
- Added compatibility identities for components without their own manifest or
  tag. `version_source.component` inherits another configured component's
  resolved version from the same source, with transitive, unknown-target,
  self-reference, and cycle checks. `version_source.constant` records an
  explicit validated SemVer identity. Both declarations participate in the
  semantic config digest.
- Added data-only generated-artifact freshness declarations and
  `boundver record-derivation`. Committed, source-consistent receipts bind a
  logical generator identity to deterministic input and output file-set
  digests. Validation, generation, and verification now fail closed on missing,
  malformed, ambiguous, or stale evidence without executing repository
  commands; staged bootstrap can land a new boundary and receipt without a
  partial lock.
- Added `boundver coverage`, a read-only declaration audit for component
  boundary/behavior selectors and source directories outside every component.
  `coverage.exclusions` records facet-specific omissions with reasons. The
  command is advisory by default, supports `--strict` for CI, emits the
  versioned `boundver-declaration-coverage/v1` result, and does not participate
  in lock or semantic-config digests.
- Added a bounded source-divergence notice when `verify --update` reads its
  config from `head` or `index` while the same working-tree config is
  semantically different, missing, or unreadable. The selected snapshot remains
  the only generation input. `--strict-config-source` turns the notice into a
  fail-closed exit `2`, and the GitHub Action exposes the same opt-in.

### Changed

- Release test phases terminate their owned command groups/trees on timeout or
  cancellation. When descendant termination cannot be proved, including POSIX
  setup-helper timeouts, the disposable checkout is retained for diagnostics
  rather than deleted beneath potentially live children. Complete-suite
  verification prints test names and stops at
  the first failure without changing its deadline or pass criteria.
- Preserved Windows virtualenv context when candidate-verifier tools are
  selected through directory junctions, while retaining POSIX interpreter
  symlinks and repository-traversal rejection.
- Kept bounded failure diagnostics when a release subprocess exits while a
  descendant still holds an output pipe. Release-isolated test fixtures now
  declare their synthetic import paths and checkout permissions explicitly,
  without disabling the launcher's safe-path or no-lazy-fetch guards. Windows
  path fixtures also recognize Git 2.55's updated diagnostics.
- Kept the selected virtualenv interpreter and its tool-directory search path
  during release verification. POSIX Python symlinks no longer lose their
  isolated dependencies; both the launcher and its resolved target must still
  be outside the release repository. Directory aliases and intermediate
  repository-owned links cannot hide a local tool selection. Tool-path tracing
  has explicit component, link-hop, and cumulative link-target limits.
- Raised the minimum supported Git version to 2.32 and added an operation-start
  capability check. Boundver now reports the selected Git version, verifies
  that Git applies the process-local configuration carrying its security
  controls, and refuses repository inspection if either check fails. Partial
  clones are now detected from local Git configuration and require Git 2.45 or
  newer, where lazy object fetching can be disabled.
- Refreshed the deterministic range-review fixture provenance after the v0.16
  config-schema and lock-format migration.
- Gave release-candidate phases separate aggregate watchdogs: two hours for
  the complete test corpus, one hour for the 12-mutant catalog, and 90 minutes
  for packaging, including tool installs, reproducible builds, and installation
  checks. The local launcher and Linux-only release jobs retain cumulative
  headroom; short checks keep five-minute limits.
- Added a Linux-hosted release-verification budget with the same full assurance
  sequence and separate setup/publication headroom inside GitHub's six-hour
  job limit. The longer local profile remains the default.
- Reduced ordinary CI to a Linux Python-version axis and one Python 3.12 job
  each on Windows and macOS. A Linux preflight rejects dependency advisories
  and expired container exceptions before paid runners start. Regression tests
  bound the paid matrix and timeouts; CI artifacts expire after seven days.
- Split the CLI and behavioral references. Command syntax is generated from
  the live argparse parser and checked in CI; the cookbook now contains only
  operational recipes. Added a concise FAQ, public milestone-based roadmap,
  and hosted `llms.txt`. The documentation policy keeps design RFCs on a
  specialist profile and records why a subjective prose linter is not a v0.16
  release gate.
- Moved the planned first semantic-provider release from v0.16.0 to v0.17.0.
  Adding a provider class is additive, so semantic versioning treats it as a
  minor release; the breaking change remains the `custom.*` loader removal that
  SPC-047 schedules for 1.0. Keeping the two apart preserves the SPC-053
  withdrawal option and lets any lock-format migration land while the project
  is still below 1.0. The release gate, review markers, gate scripts, and both
  governed workflows now name v0.17.0.
- Made the semantic-provider RFC normative. The document now states its
  conformance keywords under BCP 14, marks which sections are binding, and
  spells out that a declarative invariant is a requirement rather than a
  description.
- Closed a further red-team round (RTR-004, RTF-055 to RTF-062) against the
  semantic-provider proposal and added controls SPC-046 to SPC-053 for it. A
  provider result now has a third terminal state, `bounded-incomplete`, whose
  hashed omission manifest names every construct a digest contract could not
  resolve, so fail-closed extraction no longer leaves the legacy trusted-native
  loader as the only workable path. The `custom.*` class gains a published
  retirement schedule ending in removal at 1.0, independent of whether the
  proposal is ever accepted. The proposal gains a review-by date, a governance
  continuity record covering owner-account loss rather than compromise,
  conformance vectors that report a runtime defect as a fault instead of as
  boundary drift, role-specific review reasoning, roster hardening for the
  publicly named reviewers, and an adversarial corpus requirement for the gate
  code itself. Implementation and semantic-provider work remain blocked.

### Fixed

- Refreshed the container's immutable Debian package snapshot and upgraded
  inherited runtime packages before installing Git after the prior residual-
  risk exceptions expired. Fixable high/critical findings remain release-
  blocking; only current package-scoped, time-limited no-fix findings may be
  retained.
- Stopped drift diagnostics from claiming a fetch boundary or the diff target
  as a precise introducing commit. Shallow history and same-commit lock
  evidence now use disclosed fallbacks; an impossible current-commit diff is
  reported as not run, and byte-budget exhaustion is no longer mislabeled as
  a corrupt lock.
- Made discovery assign colliding component names in Git's byte order on every
  host. Digest change displays now expand colliding 12-character prefixes so
  an actual change never renders as an identity arrow.
- Made lock-migration refusals and partial-lock update failures name the exact
  regeneration command that can recover. Migration analysis now also marks a
  declaration not comparable when its component root is accepted by v0.10 but
  rejected by the current path contract.
- Aligned the non-Git filesystem fallback's ignore behavior with Git for
  directory-only rules, leading whitespace, quoted `!`/`#` prefixes, escaped
  trailing spaces, invalid UTF-8 bytes, root anchoring, and attempts to
  re-include descendants of excluded directories. Matching remains bounded,
  and common exclusion-only rules now use a linear fast path.
- Made invalid path globs fail closed consistently. The one-shot matcher now
  raises a bounded guardrail error instead of returning an ordinary non-match,
  empty candidates cannot satisfy recursive wildcards, and malformed
  slash-containing `.gitignore` fallback rules are rejected when loaded.
- Prevented repository-controlled diagnostic text from impersonating the
  collector's truncation marker and suppressing later failures.
- Made the Python API's `observations` output list describe only the current
  verification call, including validation and preflight failures.
- Aligned slice gate policy output with verification for every member,
  including malformed direct-API configurations with unknown members.
- Made review-plan size refusal occur before writing a requested summary file,
  preserving the command's no-partial-output guarantee.
- Stopped change summaries from calling unavailable behavior, boundary, or
  compatibility facets unchanged; absent declarations are now named as absent.
- Documented the embedding API's differing source defaults directly on
  `load_config()`, `generate()`, and `verify()`.
- Matched Git's executable-mode rule in working-tree fingerprints: group or
  other execute permission alone no longer creates false drift from mode 100644.
- Corrected a survey obligation that demanded malformed lockfile metadata reach
  provider hooks; non-object metadata remains a fail-closed lockfile error.
- Made range-review text show lock-level project, config-contract, and config-
  digest transitions instead of presenting metadata-only ranges as empty.
- Kept `slice --format json` stdout machine-clean on unknown names by sending
  the available-slices hint to stderr with the usage error.
- Applied `verify --fail-fast` to config and lock preflight reports as well as
  fingerprint evaluation, while retaining the complete set for the verdict.
- Rejected non-empty `boundary.paths` on `leaf` components in both the schema
  and runtime validator instead of silently ignoring the declared files.
- Rejected explicit `--components` values that contain no names instead of
  silently widening a computed empty filter into an all-component operation.
- Treated `--facets` values containing only whitespace and comma separators as
  an implicit empty selection, consistently applying the configured default
  instead of unexpectedly gating every facet.
- Made config-editing guidance describe the values and flags users actually
  need: `add` reports its normalized stored path, post-edit refusals name the
  relevant options, and missing non-JSON configs no longer receive an
  inapplicable `init` hint. `init` now warns when its editable scaffold cannot
  yet pass validation instead of promising that generation is ready.
- Made compare-and-publish rewrites keep their canonical path continuously
  present. `add`, `remove`, and verification-baseline updates now use native
  atomic exchange or replace-with-backup operations, validate the exact
  displaced bytes, restore competing edits (including in-place late writers),
  and retain a named recovery sidecar when the outcome cannot be reconciled.
- Made clean sparse checkouts source-stable. An absent `skip-worktree` path is
  listed and read from its captured index blob in working-tree mode, matching
  Git's own unchanged verdict and the corresponding HEAD/index fingerprints.
- Made structural OpenAPI input budgeting charge both endpoint source bytes
  and canonical entries, eliminating base/target-order-dependent refusals.
- Kept direct impact reports from listing a malformed component self-edge as
  a downstream consumer, even when callers bypass configuration validation.
- Required file-backed version values to be strings across JSON, TOML, YAML,
  and YML, preventing numeric spellings such as `1.10` from becoming `1.1`.
  YAML leading-plus decimal and exponent forms such as `+2.5` and `+1e5` now
  reach the same numeric rejection instead of being accepted as text.
- Rejected a selected lock output when any generated-artifact derivation input
  selector covers it, including resolved, case-folded, and canonically
  equivalent Unicode aliases. Portable spellings are derived from concrete
  source-path ancestors and then evaluated with the original selectors,
  preserving glob character-class semantics even when the lock does not exist
  yet. Prospective spellings are matched one at a time under an aggregate work
  budget, and repeated files beneath the same aliased ancestor reuse one compact
  ancestor key instead of rematching or retaining long output strings.
  Recording the default receipt and generation to a custom `--out` path now
  fail before writing instead of producing a lock that is stale immediately
  because it hashed its own previous bytes.
- Made glob matching fail closed on impossible lone Unicode surrogates while
  retaining support for surrogate-escaped non-UTF-8 filenames supplied by Git.
- Resolved explicit diagnostic base refs to immutable commit IDs before
  diffing, rejected missing refs as usage errors, and validated malformed refs
  before any repository subprocess or input read.
- Kept repository-controlled config text out of JSON, YAML, and TOML parse
  diagnostics. Duplicate-key errors retain structural locations where the
  parser exposes them, while arbitrary parser exception text is not echoed to
  CI logs or embedding callers.
- Normalized oversized and non-finite JSON numeric token failures to
  `StrictJSONError`, matching duplicate-key and structural-limit refusals so
  format consumers can handle every strict-parser rejection consistently.
- Made public `verify()` selection errors fail as API-usage errors. Unknown or
  malformed component/facet lists now raise `ConfigError`, matching the CLI's
  refusal instead of returning a drift string that downstream facet filters
  could accidentally discard.
- Preserved the CLI's commit/stage guidance for missing lockfiles while the
  Python API consistently reports missing locks as `LockfileError`.
- Made public `load_config()` enforce the same slice-facet availability rules
  as full `generate()`. A configuration reported as valid by the embedding API
  can no longer fail generation merely because a slice member cannot supply
  its selected facet.
- Canonicalized the equivalent `major` and `semver_major` compatibility modes
  in the semantic-config digest, and made slice descriptions presentation-only
  metadata. Alias-only and description-only edits no longer report false
  drift; regeneration can still refresh the stored description.
- Made `generate --format json`, the written lockfile, and
  `dump_lockfile(generate(out_path=None))` byte-identical. Structured stdout
  now uses the lockfile serializer's stable field order and storage ceiling.
- Validated recursive `git ls-tree` records against the canonical Git
  mode/object-type pairs for regular files, executable files, symlinks, and
  gitlinks. Unknown modes and impossible mode/type combinations now fail
  closed before they can enter a source snapshot or fingerprint.
- Normalized missing lockfiles at the embeddable API boundary. `verify()` and
  `diff()` now raise the documented `LockfileError` instead of leaking a bare
  `FileNotFoundError`; the original filesystem error remains available as the
  exception cause.
- Made `openapi-canonical` position-aware when removing documentation fields.
  Annotation-looking keys inside `enum`, `const`, `default`, `x-*` extension
  payloads, and named component maps now remain contract-bearing data, while
  arbitrary security-scheme names are preserved only in actual top-level or
  operation-level Security Requirement Objects.
- Made the OpenAPI reference policy position-aware as well. Non-string real
  `$ref` values are diagnosed as malformed, while user-defined properties,
  security-scheme names, extension payloads, and schema data may use the
  literal key `$ref` without being mistaken for a Reference Object.
- Preserved Swagger 2 reusable response and security-definition names even
  when they look like documentation fields. OpenAPI example payloads are now
  consistently opaque to reference validation wherever canonicalization drops
  them as annotations, and Link Object parameter/request-body payloads remain
  contract-bearing data. OpenAPI 3.1 `contentSchema` values are recognized as
  nested Schema Objects, preserving their contract data under the same rules.
- Bounded generated-artifact freshness hashing across the whole operation and
  reused identical selected-set digests. Derivation evidence paths now reject
  filenames the atomic writer cannot create portably.
- Diagnosed stable working-tree symlinks before opening them in the shared
  bounded reader, while retaining identity checks for replacement races.
- Supplied the exact repository as process-local `safe.directory` while reading
  partial-clone and filter configuration, so the hardened Docker image can
  inspect a read-only checkout owned by the host without restoring ambient Git
  configuration. Kept the public Action transport smoke within the current lock
  contract during a lock-schema migration; the historical demo still exercises
  non-empty reconciled ranges.
- Restored the dedicated `VENDORED DRIFT` verdict for readable vendored copies
  whose content differs from their source, with ordinary drift severity.
  Missing or unreadable vendored inputs remain fail-closed digest errors, and
  specialized diagnostics no longer duplicate metadata-mismatch noise.
- Normalized one leading UTF-8 byte-order mark before parsing JSON, TOML, or
  YAML version sources, eliminating parser-dependent compatibility identities.
  Unquoted YAML 1.2 `0o` integer spellings now follow the same bounded numeric
  rejection as JSON and YAML 1.1 alternate-base forms; quoted text is retained.
- Aligned the native lock validator with the published lock schema for optional
  arrays/maps and malformed enum values. Explicit null containers are now
  refused, and list/object values in `boundary_status` or slice `mode` produce
  bounded exit-2 diagnostics instead of uncaught `TypeError` tracebacks.
- Tightened declared-path normalization and the packaged/public schemas to
  reject repeated trailing slashes, control characters, and lone surrogates
  consistently. Runtime-only UTF-8 byte, segment, and wildcard work ceilings
  remain explicit guardrails beyond what JSON Schema can express exactly.
- Bound slice fingerprints to both their selected mode and member-digest map,
  so two modes can no longer share an aggregate identity when their selected
  values are both null. Strict low-level generation now also refuses unknown
  slice members instead of hashing a null placeholder.
- Made component-scoped generation require a complete base lock even when the
  missing component is selected for refresh. A partial update can no longer
  repair an omitted entry and conceal a truncated or foreign base lock.
- Made direct lockfile diff and serialization APIs fail closed on malformed
  entry containers, non-finite numbers, oversized integers, and other values
  their strict readers cannot consume. Malformed input is no longer reported
  as unchanged or emitted as non-standard JSON.
- Enforced repository-relative lockfile and generated-config paths consistently
  across the public API and CLI. Absolute and parent-traversing paths are now
  refused before any read or write, including working-tree verification and
  `init --out`.
- Normalized repository-reader races and other bounded `ValueError` failures at
  the CLI boundary. `status` and `review` now fail with a diagnosed exit 2
  instead of respectively reporting drift at exit 0 or exposing a traceback.
  JSON status output also retains a structured `Verification error` issue when
  verification fails after its config and lock preflight.
- Escaped literal backslashes and Unicode directional controls injectively in
  human output, and defanged GitHub Actions workflow-command prefixes even when
  repository-controlled text follows boundver's own indentation.
- Prevented explicitly enabled custom providers from terminating verification
  with process-control exceptions. Import, construction, attribute access,
  resolution, validation, and structural-review hooks now convert `SystemExit`,
  `KeyboardInterrupt`, `GeneratorExit`, and direct `BaseException` failures into
  bounded fail-closed diagnostics; in particular, `sys.exit(0)` can no longer
  produce a false-successful verification.
- Kept custom-provider diagnostics bounded and non-authoritative. Hostile or
  missing provider names now fall back safely, and `SystemExit`,
  `KeyboardInterrupt`, or `GeneratorExit` raised by an optional explanation
  hook can no longer suppress an already-established drift report or alter its
  exit status.
- Made ambient Git worktree-configuration inspection fail closed on rejected,
  ambiguous, malformed, timed-out, or over-budget answers. A silent Git exit 1
  is now the only result interpreted as “no ambient settings.”
- Stopped promoting global or system `core.filemode` into repository
  inspections. Repository-local mode policy remains authoritative, while a
  user home-directory setting can no longer change working-tree fingerprints.
- Indexed literal generated-artifact selectors and charged their admitted
  matches to the operation-wide selection budget, preventing large valid
  derivation configurations from expanding into an unbounded file cross-product.
- Rejected the superscript Windows device aliases `COM¹` through `COM³` and
  `LPT¹` through `LPT³` in generated outputs, derivation receipts, and release
  archive member names on every platform.
- Pre-normalized declaration-coverage exclusions and charged literal selector
  comparisons to the report-wide work budget, preventing maximum-size valid
  policies from expanding into an unbounded omission/exclusion cross-product.
- Consolidated indexed literal-prefix selection across config expansion,
  built-in providers, derivation checks, and declaration coverage. Literal
  boundary-change and coverage-ownership comparisons now spend the same
  operation-wide budget as wildcard work.
- Made the exhaustive embedding-documentation assertion compare normalized
  repository paths, so it exercises the same reference on Windows and POSIX.
- Refused working-tree config reads through symlinked, reparse-point, or
  non-directory ancestors and revalidated each ancestor after the bounded read.
  Repository output paths now also reject lone Unicode surrogates before any
  host-dependent path construction or filesystem mutation.
- Detected partial-clone signals from effective repository and per-worktree Git
  configuration, including repository-controlled includes, so Git versions
  before 2.45 cannot bypass the no-lazy-fetch safety gate through
  `extensions.worktreeConfig`.
- Bound every local file open to the regular-file identity and metadata checked
  immediately beforehand. An ancestor replacement can no longer redirect a
  bounded read to another file and restore the pathname before final checks.
- Rejected derivation evidence paths covered by their own input or output
  selectors before recording. Literal prefixes and globs can no longer create
  a receipt that makes the same declaration self-referential on its next run.

## [0.15.2] - 2026-09-07

### Upgrade contract

- Semantic config: `boundver-semantic-config/v2`
- Lock schema: `boundary-lock/v3`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Fixed

- Bound the Marketplace approval to the workflow-prepared GitHub Release's
  validated numeric ID and exact `untagged-*` draft URL. The protected
  deployment and job summary now link directly to that draft, the handoff
  explicitly forbids creating a second release, and public-surface verification
  rejects a different release object even when it uses the expected tag.
- Let replacement-release review and the tag-mutation snapshot ignore draft,
  prerelease, and mutable records before enforcing unique eligible release
  tags, while still rejecting reused numeric release IDs and duplicate public
  stable immutable releases. This preserves failed-release evidence without
  letting it become a review anchor or block the replacement tag.
- Run both published demonstrations in the local release-candidate gate and
  refresh the deterministic range-review provenance for the v0.15.2 schema URL.

### Distribution recovery

- The v0.15.1 promotion stopped safely after TestPyPI when a second, empty
  GitHub Release was published instead of the complete workflow-prepared draft.
  The immutable v0.15.1 release and exact Action tag remain as incident records;
  v0.15.1 was not promoted to production PyPI, GHCR, Homebrew, GitLab, or the
  mutable `v0.15` Action alias. Use v0.15.2 for complete distribution coverage.

## [0.15.1] - 2026-09-06

### Upgrade contract

- Semantic config: `boundver-semantic-config/v2`
- Lock schema: `boundary-lock/v3`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Fixed

- Clarified that historical `review` compares reconciled endpoint commits and
  is not the human approval step before a lock update. Source-tree-drift
  failures now name the exact commit, count drifted components, and provide a
  bounded reconciled first-parent checkpoint hint. The hint checks nearest
  ancestors in order, including source-only reconciliations, without treating
  configured endpoint filenames as Git pathspecs. Candidate revalidation stops
  at the first safety guardrail, and repeated custom-provider execution is
  skipped according to the endpoint declaration rather than an unused
  permission flag. Quick-start, Action, GitLab, and pre-commit guidance now
  distinguishes endpoint-reconciled and periodic-lock workflows, exact patch
  tags, and mutable release-line aliases.
- Restored system CA paths for the pinned PyPI publisher and the downstream
  Sigstore provenance checks after neutralizing inherited TLS overrides,
  preventing TUF refreshes from failing with an empty OpenSSL trust store.
- Fixed release-container scanning of retained multi-platform OCI archives.
  Promotion now performs bounded extraction, verifies every content-addressed
  blob, and selects each child manifest explicitly before Trivy scans it. This
  avoids unsupported OCI-tar input and prevents Trivy's ignored local
  `--platform` option from silently scanning the same architecture twice.
  Recovery can also bind wheel and release assets to the original publication
  run while selecting one exact OCI archive from a separately identified later
  recovery run; both histories, verification logs, job attempts, artifact
  associations, expiries, and digests must agree before the archive is reused.
- Restored the reviewed recovery-control checkout after the immutable release
  checkout cleans the workspace, so split-run container recovery can prove the
  earlier control commit is an ancestor of reviewed current `main`.

## [0.15.0] - 2026-09-04

### Upgrade contract

- Semantic config: `boundver-semantic-config/v2`
- Lock schema: `boundary-lock/v3`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Added

- Added a Windows PowerShell release wrapper that obtains the separate,
  repository-scoped review credential through a secure prompt, delegates to
  the existing fail-closed Python launcher, restores the caller's process
  environment, and zeroes the temporary unmanaged token buffer.
- Added `boundver review BASE..TARGET`, with equivalent explicit
  `--base`/`--target` inputs and opt-in merge-base semantics, for historical
  exact/behavior/boundary/compat transitions after endpoint locks have been
  reconciled. The versioned `boundver-review/v1` JSON result binds both
  immutable commit trees and config/lock inputs, records effective facet
  policy, reports conservative base/target consumer-edge provenance, supports
  direct or transitive closure, and maps changed or affected components into
  slices. Absent or ambiguous refs, missing shallow history, incompatible
  contracts, incomplete digests, and unreconciled config/lock graphs fail
  closed. Both immutable endpoints are fully recomputed before comparison;
  custom Python providers retain their explicit trusted-code opt-in.
  Successful review is a read-only query and leaves `verify` as the integrity
  gate.
- Added a reproducible 20-component intrinsic-runtime benchmark with
  per-phase timing, Git-process and source-read attribution, first/repeated
  runs, and enforced Linux CI ceilings for clean HEAD and small staged-change
  verification.
- Added bounded provider-aware structural explanations to historical range
  review. An `openapi-canonical` boundary transition now reports deterministic
  added, removed, and changed RFC 6901 paths from format-neutral canonical
  JSON under the versioned `boundver-structural-diff/v1` provider interface,
  bound to both immutable commit/tree identities, provider versions, and
  boundary digests. Reports expose JSON types but never source values and are
  explicitly structural evidence, not a backward-compatibility verdict. Raw
  and unsupported providers remain byte-opaque. Input, nesting, work, path,
  row, and output ceilings fail closed into a typed incomplete explanation
  with no partial rows while leaving the independently complete facet/impact
  review available.
- Added a deterministic public range-review demonstration and sanitized field
  case study modeled on a 17-component, six-slice monorepo. One command now
  proves implementation-only, behavioral, and OpenAPI-boundary transitions
  before lock reconciliation, then commits the reconciled target and asserts
  equivalent historical text/JSON results, exact endpoint provenance,
  direct/transitive consumers, changed slices, and structural paths. CI binds
  the checked-in terminal capture to fixed fixture commits. Reported field and
  per-run timings are labeled as observations rather than benchmark claims,
  and the case study separates product facts from build-graph,
  schema-compatibility, generated-artifact, and declared-graph limitations.
- Added `boundver review --format plan`, a versioned `boundver-plan/v1`
  downstream-test projection generated from the same immutable endpoint
  capture as the full review. The maintained GitHub Action and GitLab Catalog
  component now accept explicit base/target, merge-base, facet-policy, and
  direct/transitive controls; publish complete result files plus bounded,
  explicitly truncated summaries; expose fail-closed component/slice selection
  arrays; diagnose shallow history with platform-specific remediation; and
  retain exact review artifacts. GitHub source annotations are limited to
  precise target files whose commit matches the checked-out `HEAD`.
- Added one stable, fail-closed `required-pr-gate` over the complete supported
  platform, build, public Action, and public installation CI topology. A
  default-branch `workflow_run` validates the exact source run and current pull
  request without executing pull-request code, binds protected-file inspection
  to the immutable validated base/head comparison, rejects changes to its
  workflow or gate controls, and alone publishes the required commit status. A
  checked-in active `main` ruleset requires that exact GitHub Actions status,
  pull requests, squash-only merges, and resolved conversations while blocking
  deletion and force pushes. Release promotion compares the complete effective
  live policy with the checked-in contract and rejects overlapping active
  rulesets, additive classic branch protection, stale statuses, extra merge
  methods, review-policy drift, and bypass changes.
- Declared and enforced a telemetry-free invariant for the built-in CLI. The
  runtime has no outbound-network or telemetry-client imports, and every Git
  subprocess is restricted to a local-command allowlist with prompts, lazy
  fetches, tracing, hooks, filters, pagers, signature verification, and
  external diff helpers disabled.
  Added a public privacy policy, a visible voluntary adopter Discussion, and
  privacy-preserving Search Console ownership metadata for the documentation
  site; platform-side aggregate counters remain outside the CLI.
- Added a formal, machine-traceable semantic-provider RFC and adversarial
  threat model. The review-ready proposal keeps semantic-provider implementation
  blocked until exact-commit proposal reviews pass, separates future capability-
  confined WebAssembly providers from legacy trusted in-process Python, and
  records mandatory full-source bug, issue, and security gates for the planned
  v0.16.0 semantic-provider promotion. The semantic-provider release gate is
  enforced by the local launcher and tag/publication workflows using fresh
  external reviews bound to the exact release tree;
  self-attested scan booleans or candidate identifiers cannot grant authority.
  Review edits and the earliest proposal/release approval expiry remain bound
  through the final tag-mutation handoff, and GitHub repository/owner numeric
  identities prevent namespace transfer or recreation from inheriting evidence.
- Added weekly, push, and pull-request CodeQL analysis with the extended Python
  security query suite. Release promotion now also requires exact-commit CodeQL
  evidence, no open code/secret/dependency alerts, private vulnerability
  reporting, Dependabot security updates, secret-scanning push protection,
  full-SHA Action enforcement, and a read-only non-approving workflow token.

### Changed

- Refined the Boundver mark without replacing its established B silhouette.
  The B now remains continuously curved through both bowls and its waist, with
  the boundary diamond separated beside it instead of forcing pointed
  terminals into the silhouette. Separate small-size and monochrome
  constructions, SVG masters, transparent raster exports, favicons, lockups,
  archived legacy artwork, and checked light, dark, grayscale, and 16–512px
  usage proofs complete the production set.
- Reworked the README and hosted landing page around the familiar lockfile and
  CI-check category, a short decision path, an early statement of limits, and
  responsive, self-hosted styling. Package, Action, container, Homebrew, and
  release-verifier summaries now share the same product description.
- Published the canonical specification and hashing contract in the searchable
  documentation without copying their source, and added a glossary, security
  model, symptom-led troubleshooting guide, and documentation style guide.
  Every user-facing configuration field now has editor help in both
  byte-identical JSON Schema copies.
- Decoupled v0.15 development and release from semantic-provider proposal
  acceptance. v0.15 contains no semantic-provider implementation and continues
  through the ordinary exact-candidate release controls; the independent
  proposal and release gates remain fail-closed for semantic-provider work and
  the planned v0.16.0 semantic-provider release.
- Raised the supported Python floor to 3.10 so every maintained interpreter can
  install an advisory-free automation toolchain. Refreshed every hash-locked
  Action, CI, and release dependency and made live canonical PyPI vulnerability
  metadata a fail-closed lock-generation, CI, and release preflight.
- Made source scope explicit in ordinary generate, verify, status, explain,
  and why output, with adjacent-source commands when explain finds no changes.
  Source flags remain per-invocation and command defaults and JSON provenance
  are unchanged. Status now separates declared consumer edges from component
  details, while verify and why render typed direct/transitive consumer impact
  in a distinct section.
- Reduced the release-container runtime surface by removing pip, setuptools,
  wheel, and every set-ID bit after installation. CI now exercises the image
  without network access or Linux capabilities, with `no-new-privileges`, a
  read-only root and repository, and no writable temporary filesystem.
  High/critical repository and two-architecture image scans use a
  digest-pinned scanner; temporary no-fix Debian exceptions are package-scoped,
  justified, and expire fail-closed.
- Made automation-tool installation resolve the complete reviewed hash lock
  with pip's dependency solver and no cache reuse. Exact pins, wheel-only
  policy, and checked-in hashes remain mandatory, while incompatible pins now
  fail before automation runs. Updated `pyOpenSSL` to the advisory-free release
  compatible with the locked `cryptography` major version, and made the
  release-only profile reject Python older than its 3.12 toolchain contract
  before contacting the index.

### Security

- Bound the release-review range to the newest lower stable, published,
  immutable GitHub Release that is merged into the candidate and backed by a
  successful, exact-identity publication workflow run from candidate history.
  The run binds the tag, tag commit, compatibility alias (or explicit `none`),
  recovery source, and repository. A standalone, draft, prerelease, mutable,
  missing, malformed,
  unmerged, or manually fabricated SemVer-looking release can no longer shorten
  the commits and pull requests audited before tag creation; the workflow-owned
  review-state handoff uses the same authority.
- Updated the isolated build backend to Setuptools 84.0.0, beyond the
  vulnerable `<83.0.0` range for GHSA-h35f-9h28-mq5c / CVE-2026-59890, and
  refreshed the coordinated test toolchain to Coverage 7.16.0, pytest 9.1.1,
  and Ruff 0.16.5. Generated wheel-only, hash-pinned automation locks remain
  the authority for CI, Action, container, and release installs.

### Fixed

- Kept authenticated Codex security-review no-findings comments independent
  from required code-review evidence in the release audit. Their exact fixed
  shape is now recognized as neutral rather than mistaken for later adverse
  review state; they cannot satisfy or supersede a code review, while malformed,
  marker-mismatched, and finding-bearing comments still fail closed. The
  positive allowlist also recognizes the trusted bot's observed `:rocket:` and
  `:tada:` clean-review suffixes without accepting free-form status text.
  Security evidence now has independent ordering and conflict state, is
  classified before commit-marker filtering, and can be cleared only by a
  later valid security review rather than an unrelated clean code review.
- Aligned the semantic-provider assurance checker with its schema by requiring
  every threat and control to retain its declared non-empty relationships, and
  validating control-kind shapes before aggregating coverage. Hostile malformed
  manifests now produce bounded proposal errors instead of uncaught type errors.
- Corrected the release gate to consume GitHub's documented code-scanning
  analysis shape. Exact-main CodeQL evidence is now bound to the immutable
  `codeql.yml:analyze` workflow identity and Python category instead of a
  nonexistent top-level `language` field, while the checked-in workflow
  contract continues to require the `security-extended` query suite.
- Prevented lock, config, migration, update, and range-review summary writes
  from traversing a symlinked directory, Windows junction, or reparse-point
  ancestor. Temporary-file creation and replacement now stay relative to an
  identity-bound plain parent directory and fail closed if any ancestor or
  destination type changes before publication. Environment-selected temporary
  roots are no longer resolved as trusted prefixes; only inspected, fixed
  macOS system aliases are canonicalized. Missing parent directories are now
  created relative to already-opened directory handles, closing the remaining
  ancestor-swap window before sidecar creation.
- Calendar-validated every GitHub timestamp used by release anchoring, pull
  request review, and evidence ordering. Regex-shaped impossible dates and
  times now fail closed, and fractional timestamps compare canonically.
- Bound release-preflight diagnostics to the fixed TestPyPI and PyPI entries,
  and fixed the public Action smoke test for valid reviews that select no
  configured components.
- Kept trusted runtime-benchmark fixture setup outside the production CLI's
  read-only Git allowlist while preserving the same bounded, telemetry-disabled
  subprocess environment. Benchmark command attribution and the staged-index
  process ceiling now account for the deliberate coherent-snapshot checks.
- Closed fail-late resource-exhaustion paths in JSON/YAML/TOML parsing,
  capped JSON rendering, structural provider diffs, range-review graph unions,
  GitHub Action output export, and release-ruleset glob matching. Structural
  explanations now cap retained canonical endpoint input at 32 MiB and become
  explicitly unavailable on overflow without weakening the underlying review.
  Integer and floating-point tokens now share explicit cross-format lexical
  ceilings before conversion in config, baseline, Action, CI-gate, and release
  metadata readers.
- Prevented standalone, Homebrew-formula, and release-artifact outputs from
  traversing a pre-existing symlink, junction, reparse point, or replaced
  parent. Packaging cleanup now removes only the repository's exact generated
  directories, refuses redirected targets, and is an explicit `--clean`
  operation rather than an unbounded shell deletion.
- Sanitized malformed YAML diagnostics so an offending config source line is
  never copied into CLI or CI output. Action-result JSON now also rejects
  duplicate keys, non-finite numbers, oversized integers, and over-budget
  line/selection encodings before allocating their expanded representation.
- Made every runtime Git subprocess non-interactive, local-object-only, free of
  replacement refs, unable to take optional write locks, and unable to invoke
  repository-local hooks or fsmonitor callbacks. The CLI rejects a `git`
  executable selected from inside the inspected repository, closing Windows
  current-directory executable shadowing. Changed-path diffs additionally
  disable external helpers, text conversion, rename analysis, and submodule
  worktree traversal while retaining changed Gitlinks; missing partial-clone
  objects now fail closed instead of triggering an undeclared fetch.
- Replaced the temporary-file stderr spool used by streaming Git listings and
  blob sessions with a concurrent one-byte-sentinel drain. Corrupt repository
  diagnostics now terminate Git at the fixed diagnostic ceiling instead of
  consuming unbounded temporary-disk space before truncation, and read-only
  verification no longer needs a temporary filesystem.
- Hardened release review and compatibility-alias controls against forged Git
  ancestry through replacement refs, repository-shadowed `git`/`gh`
  executables, alternate GitHub CLI hosts, unbounded command output, and hung
  subprocesses. GitHub recovery, proposal, and alias JSON now receives a
  lexical width/depth preflight before parser allocation, and the final
  ruleset matcher no longer delegates star patterns to Python's backtracking
  `fnmatch` implementation.
- Isolated the externally reviewed semantic-proposal checker in a bounded
  child interpreter with a credential-free environment. GitHub review tokens
  and ambient cloud credentials are no longer present while proposal-owned
  validation code executes.
- Applied the same host-tool boundary to repository hygiene, release-candidate
  verification, reproducible-build timestamp discovery, and the standalone
  compatibility-alias validator. These paths reject repository-local
  executables and disable Git hooks, fsmonitor, replacement refs, lazy fetch,
  optional locks, and interactive credential prompts.
- Rejected redirects on the authenticated GitHub status-writing API client so
  its bearer token cannot be replayed to another origin. Both that gate and
  the composite Action now reject over-wide or over-deep JSON before parser
  allocation while preserving the original complete result artifact.
- Refreshed the exact Python 3.12 slim-trixie image digest and deterministic
  Debian snapshot to the current upstream base while retaining the pinned Git
  package and non-root runtime contract.
- Prevented `review --format plan --summary-file` from overwriting either
  endpoint's config or lock through relative, absolute, normalized, resolved,
  or existing-file aliases. Structural tree validation now also keeps only
  nesting-proportional traversal state, so a wide canonical document cannot
  allocate unbudgeted sibling work before the aggregate work limit rejects it.
  The executable consumer-impact demo and its documentation now assert the
  typed component/external rendering introduced by the source-context UX.
- Made no-op `migrate-lock` runs genuinely non-mutating: current normalized
  locks retain their exact bytes, mode, modification time, and file identity.
  Actual current-schema cleanup is reported truthfully, dry-run follows the
  same decision, and output limits are enforced before any real write.
- Rejected impossible `git_tag_prefix` declarations during dependency-free
  config validation and direct generation, before any Git lookup. The schema
  now documents a bounded literal Git-ref grammar while retaining valid
  Unicode and slash-separated prefixes; valid prefixes with no reachable tag
  remain a distinct source-history diagnostic.
- Made the exported `boundver.load_config` API honor its validation contract.
  It now validates working-tree, head, or index input before returning; maps
  missing files, parse/source failures, and semantic invalidity to exported
  `ConfigError`; and statically checks custom-provider declarations without
  importing or instantiating repository code.
- Bounded configuration, generation, and verification diagnostics before
  rendering to 256 entries and 256 KiB of UTF-8 text, with an 8 KiB per-item
  ceiling. Long repository identifiers are shortened before interpolation,
  diagnostic production stops at the budget, and one deterministic
  `DIAGNOSTICS TRUNCATED` sentinel keeps human, JSON, and GitHub Action results
  explicitly failed instead of exhausting memory or silently omitting errors.
- Rejected explicit slices with an empty `components` array in the public and
  packaged schemas, dependency-free validation, direct generation and
  verification APIs, and config mutation commands. Existing empty slices now
  receive guidance to add a configured component or remove the vacuous gate;
  valid explicit and `closure_of` fingerprints are unchanged.
- Rejected configured component names containing commas or surrounding
  whitespace so every valid name remains addressable through scoped CLI,
  GitHub Action, and GitLab Catalog filters. Validation now gives an actionable
  rename diagnostic across component keys, consumer edges, and slices;
  discovery refuses to emit an unaddressable derived name. `boundver add`
  retains its comma-separated `--paths` input and adds repeatable
  `--boundary-path` values for losslessly declaring filenames that contain a
  comma.
- Made discovery in an unborn repository with an empty index ask Git for its
  bounded non-ignored bootstrap corpus. Root and nested ignore files, negation,
  global excludes, ignored directories, and embedded repositories now follow
  the installed Git exactly; provider inference uses that same filtered set.
  Operational Git failures inside a real repository fail closed, while the
  separate bounded non-Git filesystem approximation is explicitly warned.
- Added a 10-million-step operation-wide glob work budget across built-in
  provider resolution, boundary/behavior validation expansion, and change
  diagnostics. Normalized patterns compile once per operation, every candidate
  transition is charged, matching and non-matching declaration/file
  cross-products fail closed with one actionable error, and literal paths keep
  their direct fast path. The existing per-match limit and accepted selector
  semantics/digests are unchanged.
- Reused one bounded, operation-scoped `git cat-file --batch` transport for
  immutable component hashing, provider extraction, behavior, versions, and
  vendored-copy checks. Full verification no longer starts Git once per
  component or file; snapshot identity, per-read and aggregate byte budgets,
  deterministic digests, and fail-closed protocol validation are unchanged.
- Replaced filter-capable working-tree Git comparisons with bounded raw file
  reads, preserved intent-to-add paths and sparse-checkout skip-worktree state
  in captured index membership, and charged repository scan budgets against
  bytes read before line-ending normalization. Dirty-component,
  changed-component, explain, migration, and working-tree fingerprint views
  now agree without executing repository code or misreporting sparse paths as
  deletions.
- Bounded every generated config and lockfile to the same 10 MiB UTF-8
  contract enforced by its loader. Full and scoped generation, verification
  updates, migration, init/add/remove, and the public Python API now reject an
  oversized result before atomic publication and leave an existing target
  byte-for-byte unchanged.
- Escaped repository-controlled control characters and leading GitHub workflow
  command markers in every human-readable CLI value and in the composite
  Action's line-oriented outputs. Normal Unicode remains readable, trusted TTY
  styling is applied only after escaping, and machine JSON retains exact data.
- Rejected lock outputs that alias the selected config or sit inside component
  and vendored-copy roots, including hard-link, symlink, junction, and parent-
  traversal spellings, before generation or update can mutate repository data.
- Allowed custom-provider declarations with a mix of explicit expected names
  and names resolved from provider instances at trusted load time. Static
  cross-reference checks now run only when the explicit-name set is complete;
  authoritative runtime registration still fails closed on missing or
  mismatched providers.
- Reused the uniquely identified, digest-verified retained OCI artifact when a
  release resumes after container publication, instead of rebuilding an
  immutable image and treating wall-clock build drift as a registry conflict.
  Future container builds also remove volatile Debian logs/cache and compile
  Python bytecode under `SOURCE_DATE_EPOCH` in both image stages.
- Allowed failed release runs to resume from their exact retained source
  artifacts after later container jobs add their own strictly named artifacts;
  unknown, stale, malformed, or cross-run artifacts remain fatal. Disabled the
  optional Docker diagnostic build-record upload for future release runs.
- Ran the recovery-control review audit from its checked-out Git repository so
  resumed workflows can validate current `main` before the release checkout
  exists.
- Rejected `:` in every repository-relative verification-baseline component,
  preventing an NTFS alternate data stream from masquerading as a tracked
  `.json` baseline during reads, creation, or reviewed replacement.
- Bounded semantic-proposal checker pipe shutdown with one shared deadline.
  A checker descendant can no longer keep inherited output handles open and
  hold the review gate past its declared subprocess budget.
- Rejected control characters, NTFS stream syntax, Windows reserved names,
  trailing dot/space components, and Unicode-normalization or case-folding
  collisions in wheel, source-distribution, and standalone-archive release
  validation. Canonicalization and TestPyPI verification now enforce the same
  portable member-name contract before extraction or publication.
- Replaced CI's inline JUnit failure printer with a bounded, stable-file,
  UTF-8-only reporter. Pytest-controlled names, messages, and bodies can no
  longer inject GitHub runner commands, terminal controls, DTD expansions, or
  unbounded diagnostics into a failed workflow. Streaming XML element, depth,
  attribute, and testcase budgets avoid retaining one attacker-sized tree.
- Neutralized every active repository/worktree Git clean, smudge, and process
  filter before runtime Git inspection. A prepared local Git config can no
  longer make `status`, working-tree diffs, or related ordinary operations
  execute repository-selected commands without the explicit custom-provider
  trust opt-in; filter-name discovery is bounded and fails closed. Submodule
  worktrees are now treated as opaque Gitlinks, closing the same execution path
  through a nested repository's local filter configuration while preserving
  detection of a changed checked-out Gitlink.
- Restored trusted runtime-benchmark repository initialization after Git
  worktree hardening and made process attribution skip the fixed worktree
  options, so the release performance gate once again measures actual Git
  subcommands and enforces its committed process ceilings.
- Removed case-variant duplicate proxy keys from release-workflow environments,
  which GitHub Actions rejects even though ordinary YAML parsers accept them.
  Workflow maintenance tests now enforce GitHub's case-insensitive `env` key
  uniqueness before a workflow reaches hosted validation.
- Made safe release-output preparation canonicalize only the existing working-
  directory or Python temporary-directory prefix. This permits macOS's stable
  `/var` to `/private/var` system alias while continuing to reject every
  symlink, junction, or reparse point in the output-specific suffix.

## [0.14.1] - 2026-08-26

### Upgrade contract

- Semantic config: `boundver-semantic-config/v2`
- Lock schema: `boundary-lock/v3`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Changed

- Established a Boundver-specific boundary-change visual identity with
  tangent-continuous logo geometry, uniform accent clearance, an optically
  corrected small mark, responsive and monochrome exports, aligned
  README/social/Marketplace presentation, a transparent project-avatar asset,
  and GitLab Catalog metadata.

### Fixed

- Replaced regex-backed wildcard evaluation with deterministic, budgeted
  matching for component selectors, migration analysis, and non-Git
  `.gitignore` fallback; unborn repositories now ask the installed Git for a
  bounded, version-exact non-ignored file listing. Wildcard segments also have
  explicit size and complexity limits, and shell character-class normalization
  is stable across supported Python versions. Embedded Git repositories are
  treated as opaque and excluded from unborn-repository fingerprints instead
  of being misclassified as hashable files.
- Prevented malformed YAML diagnostics from copying source lines into CLI logs
  or GitHub Action outputs while retaining the parser type and location.
- Disabled implicit network retrieval during optional JSON Schema validation
  and raised the `schema` extra's minimum to `jsonschema>=4.18` for the explicit
  offline registry API.
- Made `verify --changed-from` render its resolved `changed_components`
  scheduling hint in ordinary text output, including an explicit zero result,
  while continuing to validate full lock integrity.
- Corrected the recorded 0.12.0 release date to match its immutable tagged
  commit and public release.
- Accepted the remaining clean status flourishes already observed from the
  trusted Codex review app while retaining a positive verdict allowlist.
- Corrected the GitLab CI/CD Catalog component address to its public
  `boundver-project/boundver` namespace.
- Trusted the exact GitLab checkout directory before invoking Git so the Catalog
  container works with GitLab Runner's mounted repository ownership.

## [0.14.0] - 2026-08-25

### Upgrade contract

- Semantic config: `boundver-semantic-config/v2`
- Lock schema: `boundary-lock/v3`
- Fingerprint compatibility: `digest-neutral`
- Lock regeneration: `not-required`

### Added

- `verify --format json` reports the exact config and lock snapshot provenance
  used by the operation instead of leaving CI to infer those inputs.
- `verify --format json` provides typed `consumer_impact` rows for direct or
  transitive fan-out, separating configured components from external consumer
  terminals; the composite Action publishes the same data as an output.
- `discover` accepts repeatable `--exclude PATH` prefixes while retaining its
  Git-tracked default and bounded non-Git fallback.
- Release notes from 0.14 onward carry a machine-checked upgrade contract
  naming the semantic-config contract, lock schema, fingerprint compatibility,
  and lock-regeneration requirement.

### Changed

- `why` and `explain` infer their default changed-file base from the commit that
  introduced the component's current lock entry instead of assuming the
  previous commit or the latest unrelated partial lock update.
- `why` and `status` now honor effective per-component facet policy in their
  drift classification; non-gating observations remain visible without a
  regeneration recommendation or non-zero diagnostic result.
- Cross-cutting source, facet, partial-lock, generated-artifact, exit-code,
  and upgrade guidance now has one reference page; task-focused guides link to
  that contract instead of maintaining divergent copies.
- Reusable release-recovery validation now lives in a directly tested helper
  instead of large inline workflow programs, while reviewed control code and
  immutable candidate code remain separate trust boundaries.
- Config I/O and discovery, lockfile validation, canonical providers, bounded
  file reads, and CLI parser construction are split into focused modules behind
  compatibility facades, reducing maintenance hotspots without changing the
  public API.

### Fixed

- Exit-code-aware CI guidance now preserves every non-zero verification result
  after handling infrastructure exit `2`, so drift exits `3` through `5` cannot
  be accidentally converted to success.
- The credentialed Action-alias handoff byte-binds its imported
  `release_workflow.py` helper to the reviewed publication commit.
- The release review audit recognizes the trusted Codex app's observed
  `Nice work!`, `Another round soon, please!`, and `Bravo.` clean-verdict
  suffixes through the existing positive allowlist.
- Composite Action payload outputs now have conservative UTF-16-aware bounds,
  explicitly report truncation or unavailable results, retain complete or
  diagnostic JSON at `result-file`, and never expose a partial
  `consumer-impact` closure for CI routing. Portable temporary-result allocation
  supports repeated Action invocations in one Linux, macOS, or Windows job.
- Successful textual Git output now uses the filesystem codec with
  `surrogateescape` instead of the preferred process locale, preserving
  non-ASCII refs and otherwise undecodable bytes without weakening strict
  ASCII validation of object IDs and status fields.
- GitHub Release draft creation now retries bounded authenticated-list
  visibility before failing, then binds reconciliation to the returned numeric
  release ID; terminal failures include the canonical release URL for safe
  recovery.
- Release-note extraction normalizes CRLF/CR transport before writing artifacts
  and rejects an upgrade contract followed only by the `No changes yet.`
  placeholder.
- Facet guidance now states that `leaf` suppresses only the boundary identity;
  versioned or behavior-declared leaves can still gate `compat` or `behavior`.
- `validate-config` now preflights optional built-in provider dependencies and
  names `boundver[yaml]` when explicit `openapi-canonical` YAML selectors cannot
  load PyYAML; ambiguous selectors defer the check until their files resolve,
  so JSON-only directories remain dependency-free. Raw OpenAPI providers remain
  dependency-free.
- `status` validates config structure before constructing facet-policy output,
  keeping malformed component or slice shapes on the controlled diagnostic
  path instead of raising a traceback.
- Consumer-graph validation now enforces the published machine-output bounds
  for component count, repository-wide external terminals, and identifier
  length, so direct or transitive impact remains complete and schema-valid.
- Semantic-contract mismatches now identify whether the lock is newer or older
  than the running installation and give direction-specific upgrade guidance.
- `boundary-lock/v3` uses its immutable v0.13.0 canonical schema URL across
  future digest-neutral releases, avoiding annotation-only lock churn.
- Action compatibility aliases now use an explicit, environment-gated local
  maintainer handoff followed by independent exact-tag verification, because
  GitHub's built-in Actions token cannot update refs that expose workflow-file
  changes. The handoff remains monotonic, ancestral, and force-with-lease.
- Exact-artifact release recovery now binds the retained distribution and
  GitHub Release asset pair to its producing verification attempt, tolerating
  GitHub's duplicated successful-job history after a failed-workflow rerun
  while still rejecting ambiguous jobs or artifact pairs.
- Release-surface verification now expects the published package summary from
  the canonical project metadata, with a CI parity test covering the registry
  name, summary, Python requirement, and project URLs to prevent stale release
  controls from blocking exact-artifact recovery.

## [0.13.0] - 2026-08-23

### Added

- Presentation-only component `note` metadata for migration context, ownership
  guidance, and rationale without semantic-config digest churn, following the
  released v0.12 treatment of component `ecosystem` and boundary `note`.
- Verification baselines with create-only `--write-baseline`, read-only
  `--baseline`, and shrink-only `--update-baseline` workflows so established
  drift can be reviewed once while CI rejects new debt. The composite Action
  exposes only the read-only baseline gate.
- `discover --diff-config` reports discovered roots missing from configuration
  and configured roots absent from discovery; `migrate-lock --explain` audits
  0.10 whole-path glob behavior against current segment-aware selection before
  regeneration.
- A strict, hash-locked GitHub Pages documentation site, runnable
  consumer-impact demo, comparison guide, and distribution guide.
- Protected multi-platform GHCR publication with a read-only OCI build,
  retained digest handoff, anonymous-pull verification, immutable OCI labels,
  and GitHub artifact attestation.
- A deterministic Homebrew formula renderer backed by a self-contained,
  YAML-capable standalone archive, and a typed GitLab CI/CD Catalog component
  that binds each component release to the matching GHCR version.

### Changed

- Strict `validate-config` and generation now reject unavailable slice facets
  and empty explicit built-in path selections before lock computation, while
  `--allow-partial` remains the explicit escape hatch for intentional null
  slice inputs. Source-option help now names `head` as the default snapshot.
- Migration and CI guidance now distinguishes required lock regeneration from
  digest-neutral facet/slice results when selected content is unchanged,
  documents the raw `json-file-raw` to `path-hash` transition, and requires
  persistent developer, hook, and container environments to upgrade and assert
  their exact pinned boundver version.
- Public positioning now describes boundver narrowly as declared contract-drift
  classification and downstream-impact routing, with explicit relationships to
  build-graph, schema-compatibility, and release-automation tools.

### Fixed

- Compatibility-alias mutation now always executes from the immutable release
  tag while recovery loads reviewed publication controls from current `main`,
  keeping the secretless `GITHUB_TOKEN` workflow-tree authorization exact.
  Recovery fails before dispatch when a pre-v0.13 immutable tag lacks the child
  workflow and its approved alias still needs to move.
- Windows test cleanup retries only transient sharing violations for freshly
  closed temporary Git repositories, while persistent or unrelated permission
  errors still fail the supported-platform gate.
- Verification no longer recommends `--update` for unavailable facets that
  configuration cannot produce, explains when the lock remains untouched, and
  tells first-time `--source head` users to commit a generated lock or verify
  the working tree.
- The release review audit recognizes standard GitHub App bot logins and the
  current authenticated Codex clean-verdict wording without relaxing its
  exact-commit or positive-allowlist requirements.
- Read-only lock diffs now accept canonical `boundary-lock/v3` semantic-config/v1
  and v2 inputs and report the contract transition, while incompatible lock
  schemas or unknown contracts still produce one bounded diagnostic.
- Verification preflight identifies a semantic-contract/version mismatch,
  including the running boundver version and regeneration guidance, instead of
  calling a well-formed historical lock malformed.
- Index snapshot failures retain bounded, terminal-safe Git or OS detail from
  `git write-tree`/`ls-tree`, making intermittent capture failures diagnosable.
- CLI help and `--version` now use the stable `boundver` program name on
  Python 3.14 instead of exposing the interpreter and script path.

## [0.12.0] - 2026-08-23

This release advances the semantic configuration digest contract to v2.
Regenerate lockfiles after upgrading; v1 semantic digests cannot be relabelled.

### Breaking changes

- Locks now use `boundver-semantic-config/v2`. Component `ecosystem` and
  boundary `note` are explicitly presentation-only, while every
  contract-affecting field remains bound into the digest. Existing
  `boundary-lock/v3` locks carrying semantic-config/v1 must be regenerated;
  their digests cannot be relabelled.
- Raw and implicit built-in providers advance to v3, `json-canonical` advances
  to v3, and `openapi-canonical` advances to v4 for their bounded, stricter
  selection and validation contracts. Existing provider metadata must be
  regenerated even when selected artifact bytes are unchanged.

### Added

- A fail-closed `publish_release.py resume` recovery path can resume one
  completed failed publication from its exact tagged commit and original
  retained artifacts. It validates the source run, successful verification
  job, the job log's exact tag/SHA/compatibility-alias policy, artifact names,
  SHA-256 identities, expiry, and run association before dispatching the
  protected publication workflow once from current `main`; it never changes
  the approved alias policy, moves the release tag, or rebuilds and replaces
  the candidate.
- Standard GitHub-hosted macOS Intel and arm64 CI jobs; cross-platform
  composite-Action and pre-commit contracts on Linux, Windows, and macOS; an
  undefined-name and unused-code gate; Dependabot maintenance for
  Actions/Python pins; and coverage for every published pre-commit hook.

### Changed

- Git, filesystem, and provider hashing now stream and deduplicate inputs under
  explicit entry, path, transport, diagnostic, and aggregate memory limits;
  concurrent file/symlink changes fail closed, and glob complexity is bounded.
- Release candidates use one shared verifier and binary-only SHA-256 wheel
  locks for the complete Action, CI, and release toolchains. Python startup is
  isolated, and candidate tooling receives a minimal disposable environment.
- Local and protected release checks bound subprocess output, paginated API
  responses, tracked-file traversal, remote metadata, and compressed archive
  members before allocation; their JSON and TOML parsing is independent of
  Python's process-wide integer conversion setting.
- The runtime image pins its multi-platform Python base digest, Debian snapshot,
  and Git package, builds reproducibly from the hash-locked wheelhouse, and
  installs the final environment without network access.
- Repeated source-mode, Action, exit-code, and v2-upgrade guidance now links to
  the authoritative specification, cookbook, and migration procedure.
- Machine-readable schemas changed after a release identify the development
  contract on `main`; generated configs and locks remain pinned to the latest
  immutable release schema until the next release-preparation commit.

### Fixed

- The release-review audit accepts authenticated exact-commit Codex review
  evidence once every finding thread is resolved, lets one later exact verdict
  supersede earlier feedback, and still rejects adverse latest verdicts,
  equal-time ambiguity, unresolved threads, stale commits, and spoofing.
- The public `path-hash` v3 provider is registered as a built-in and documented
  as the format-neutral raw provider for arbitrary declared artifacts.
- Local and protected workflow dispatches bind deduplication to the exact tag,
  release/control commit, compatibility-alias policy, and recovery run. The
  local launcher discovers an accepted exact run even when the CLI response is
  ambiguous, and paginated draft/public Release discovery binds subsequent
  reads to the immutable numeric Release ID.
- Windows release checks resolve Git-for-Windows Bash instead of the WSL
  launcher, and credentialed review checks run from trusted control code with
  an explicit fine-grained read-only token and invoking Python interpreter.
- Windows release smoke environments use bounded short temporary paths so
  deeply nested build-tool files remain installable without weakening the
  isolated packaging checks or requiring legacy path-limit configuration.
- Publication recovery can continue after the exact GitHub Release has already
  become public and immutable, but only after reconciling its metadata and
  retained asset bytes. Public-surface verification runs reviewed control code
  from the recovery commit and treats LF, CRLF, and CR as equivalent transport
  spellings in otherwise exact release notes. A conflicting public Release is
  rejected before any TestPyPI or PyPI mutation.
- Changed-component selection now honors `--source`, immutable Git snapshots,
  both sides of cross-component renames, and repository-root components.
- Strict generation and filtered verification reject incomplete custom-provider
  results and vendored errors anywhere in a lock; malformed extension results
  are contained as controlled provider failures.
- JSON/YAML integers, symlink targets, canonical metadata, and version parsing
  behave deterministically across supported Python versions and platforms;
  deep JSON diagnostics and Windows reparse-point traversal fail closed under
  explicit depth, node, path, and byte ceilings.
- Lock diffs report project/config changes and slice metadata-only changes;
  malformed configs no longer produce tracebacks in `add`, `remove`, or
  `explain`.
- Human CLI output is safe on redirected Windows code pages, atomic rewrites
  preserve existing POSIX permissions, and positional names after `--` are no
  longer mistaken for global verbosity flags.
- Local release verification prefers Git-for-Windows Bash over the incompatible
  WSL launcher while retaining normal Bash discovery on other platforms.
- Trusted Codex release-review evidence must bind the exact reviewed commit;
  standard suggestion reviews count only after all threads are resolved, while
  a later exact verdict supersedes earlier feedback. Evidence is accepted only
  from a PR merged into this repository's `main`, and the mutation boundary
  requires identical timestamped review-state snapshots before and after the
  semantic audit and immediately before push.
- Registry OIDC jobs execute no repository code, and repository mutations use
  isolated reviewed control code; compatibility-alias mutation additionally
  binds an exact publication-control workflow to an immutable release checkout.
  Production PyPI retries reuse the complete exact artifact with duplicate
  tolerance, followed by byte-for-byte public verification, so a partial upload
  cannot make a failed-job retry unsafe.
## [0.11.0] - 2026-08-14

This release changes the meaning of stored fingerprints and requires a fresh
lockfile. It is a minor release rather than a patch to the immutable `v0.10.0`
release.

### Breaking changes

- Lockfiles use `boundary-lock/v3`. File entries now bind Git mode and object
  type as well as path and content, so executable-bit and regular-file/symlink
  transitions cannot remain invisible.
- v1 and v2 fingerprints cannot be relabelled or mechanically migrated. Run a
  full `boundver generate` from the intended source snapshot after upgrading.
- Declared path patterns now have conventional, case-sensitive path semantics:
  `*`, `?`, and character classes match within one path segment, while a whole
  `**` segment matches zero or more directories. This corrects v0.10 behavior
  in which `*` crossed `/` and `**` did not match the zero-directory case.
- Raw path and canonical provider versions are advanced where their selection,
  parsing, or hash identity changed. Regeneration is required even when current
  contract bytes are unchanged.

### Added

- A semantic configuration digest in every v3 lock. It binds effective
  defaults, components, provider declarations and options, path selectors,
  version sources, vendored copies, typed consumers, component gate policies,
  and slices.
- One shared glob engine for boundary providers, behavior paths, config
  diagnostics, and explain output. Raw and canonical JSON/OpenAPI providers
  accept the same literal and glob declarations.
- Snapshot-level Git identity: `head` captures one commit and `index` captures
  one tree for the complete operation. Tag-derived versions are selected only
  from tags reachable from the captured commit.
- Typed impact graphs: `consumers` defines validated configured-component
  edges, `external_consumers` defines opaque terminals, and `--transitive` on
  `verify`/`why` reports the downstream closure without changing direct output
  by default.
- `closure_of` slice membership, resolved as the seed plus its deterministic,
  cycle-safe downstream component closure.
- Per-component `verify_facets`, with precedence CLI override, component,
  defaults; selecting a configured/CLI facet that is unavailable returns usage
  exit `2`, while the policy-free fallback gates available facets.
- Machine-readable `why --format json` and `slice --format json` output.
  (`status --format json` already existed in 0.10.)
- Focused first-principles, provider-hardening, hashing-v3, and distribution
  contract tests for the corrected invariants.
- A fail-closed maintainer entry point, `scripts/publish_release.py`: `check`
  inventories and verifies every local and public release surface without
  mutation, while explicitly confirmed `start` can dispatch only the protected
  tag-creation workflow with an exact tag, SHA, and compatibility-alias policy.
- A repository-hygiene gate rejects generated caches, unresolved merges,
  case-colliding paths, unsafe executable modes, CRLF/trailing-whitespace drift,
  and conflict markers before CI packaging or release dispatch.

### Changed

- A configured behavior fingerprint cryptographically includes its boundary
  fingerprint. A boundary change therefore always changes behavior, even when
  `behavior.paths` was declared incorrectly.
- `consumers` remains a validated foreign-key graph of direct downstream
  configured components. External systems now use the separate
  `external_consumers` field, resolving the contradiction between v0.10's
  validator and examples without sacrificing typo detection.
- `generate --allow-partial` now relaxes only intentional null slice inputs.
  Missing declarations and provider, version, behavior, exact, or vendored-copy
  computation errors remain fatal.
- `head` and `index` bind configuration and the verification lock to the same
  captured source as component artifacts. Index workflows must stage changed
  source/derived output/config, generate, then stage the lock before verify.
- Component-scoped generation and `verify --components ... --update` recompute
  the current lock, refuse to preserve stale unselected entries, replace each
  selected component as one coherent entry, and recompute all slices.
  `--facets` remains a reporting and gate policy, not a field-level update mask.
- Root-manifest discovery maps a single-package repository to one unambiguous
  tracked package directory or conventional `src`, `lib`, or `app` directory.
  `init --discover` now exits without writing a config when no safe component
  root can be inferred.
- Base-install validation rejects unknown and malformed fields without relying
  on the optional `jsonschema` package, and installed validation prefers the
  schema bundled with boundver over a repository-local file.
- Release candidates are rebuilt and tested before tagging; every contributing
  PR needs current exact-commit review evidence with no blocking state,
  unresolved threads, or pending review requests. The normal gate requires a
  non-author human approval from a collaborator with push access; an
  owner-authored PR in this personal repository may use a trusted Codex review
  whose numeric account ID and latest PR head or merge commit are verified.
  Publication accepts only an explicit immutable version tag and SHA, and
  GitHub release notes come from the matching changelog section. Action,
  Docker, pre-commit, wheel, sdist, and standalone-archive packaging checks now
  exercise their installed forms.
- PyPI publication is gated by a real TestPyPI rehearsal using Trusted
  Publishing. Every stage downloads one immutable numeric artifact ID; exact
  filenames, sizes, SHA-256 values, and CDN bytes are checked, and the
  hash-pinned TestPyPI wheel is installed with index/dependency resolution
  disabled before the same wheel and sdist can reach production PyPI.
- Release builds use the tagged commit timestamp, a fixed build toolchain, and
  canonical archive metadata. Wheel, sdist, and standalone bytes must match a
  second clean build before any candidate artifact can be uploaded;
  retained artifact IDs make failed-job retries reuse that accepted candidate.
- The complete GitHub Release is prepared as a draft with wheel, sdist,
  versioned standalone archive, and `SHA256SUMS` before the owner publishes it
  to Marketplace. Production PyPI then receives the same identified
  distributions, provenance and public bytes are verified, and only the
  compatible `v0.11` Action alias advances; the breaking release leaves `v0`
  on the 0.10 line.
- Release mutation is serialized repository-wide, exact-tag dispatches are
  bound to their ref and SHA, ambiguous dispatch responses are deduplicated,
  partial drafts resume only byte-identical missing assets, and compatibility
  aliases cannot move backward or race an unexpected current target.
- The source distribution now contains only runtime and user-facing source,
  specifications, examples, and community documents; repository tests,
  automation, and maintainer-only audit material remain in GitHub. The runtime
  container uses a multi-stage wheel build so those repository files are not
  retained in image layers.

### Fixed

- Missing or divergent vendored copies are fatal during strict generation and
  cannot be blessed into a lockfile.
- Structured issue classification prevents component names or message text from
  spoofing verification severity, including under `--fail-fast`.
- JSON canonicalization rejects duplicate keys and non-finite numbers and no
  longer claims RFC 8785 conformance.
- JSON config, lock, provider, and version parsing applies the same bounded
  integer contract on every supported Python version, including Python 3.9.
- `why --format json` reports each staged working-tree path once instead of
  duplicating paths present in both the HEAD and cached diffs.
- The release-review audit materializes GitHub review and comment records
  before nested API lookups, so a Windows GitHub CLI invoked from WSL cannot
  consume later exact-commit evidence from the audit loop.
- OpenAPI canonicalization rejects malformed roots, unsafe or external
  references, ambiguous YAML constructs, and invalid map keys; it retains
  extension fields as contract data and handles response keys consistently.
- Empty, absolute, traversing, backslash-separated, and otherwise ambiguous
  declared paths fail consistently across configuration, hashing, and explain
  operations.
- Working-tree normalization is made explicit with repository line-ending
  attributes, avoiding CRLF-only dirty-tree noise in this project.

### Known limitations

- Generated boundary artifacts still have no first-class freshness relation to
  their source or generator. Run a deterministic generator `--check` before
  boundver and stage derivation source/output/config/lock coherently. An
  executable repository-configured `derived_from` command was not added because
  trust, tool identity, and snapshot materialization need a separate design.
- Compatibility fingerprints still require a file or reachable
  `git_tag_prefix` version source. Sibling-derived and constant identities are
  roadmap options; configured/CLI `compat` selection now fails instead of
  comparing null values successfully.

## [0.10.0] - 2026-08-12

`v0.10.0` is immutable. This section describes what the release actually added
relative to `v0.9.1`; it does not attribute later corrections to that release.

### Breaking changes

- Lockfiles moved to `boundary-lock/v2` and had to be regenerated from repository
  content because the v1 hash frame was ambiguous. `migrate-lock` refused the
  conversion and did not relabel old digest bytes.
- Git-backed source modes became tracked-file-only after a repository's first
  commit.
- Verification introduced facet-specific exit codes: `1` for exact/metadata,
  `3` for behavior, `4` for boundary, and `5` for compatibility drift; `2`
  remained an input or usage error.
- The root GitHub Action changed from the free-form `command`, `args`, and
  `version` interface to structured verify-only inputs and outputs.
- Repository configuration alone could no longer authorize Python imports for
  custom providers; trusted callers had to opt in explicitly.
- The supported Python floor moved from 3.8 to 3.9.

### Added

- Facet-scoped verification with `verify --facets` and
  `defaults.verify_facets`; non-selected fingerprint drift was reported as an
  observation.
- `verify --update`, severity-aware reporting, and direct-consumer reporting
  for boundary and compatibility drift.
- `consumers` metadata on components.
- Git-aware hardening for existing manifest discovery, including tracked-file
  enumeration and duplicate-directory suppression.
- Provider identity/version metadata, isolated provider registries, custom
  provider hooks, and stricter provider result validation.
- Installed-package schemas, packaging smoke checks, public project metadata,
  support/security/community files, and a single documented Marketplace Action.

### Changed

- Generation and verification added stricter config, lock, metadata, digest,
  removed-component, removed-slice, and changed-ref checks.
- Partial generation required a valid v2 base, reconciled component removals,
  and recomputed slice entries.
- Config mutation commands refused YAML/TOML output instead of serializing JSON
  into those files.
- Pre-commit verification moved from `head` to `index`; the unsafe automatic Git
  merge-driver workflow was replaced with an explicit post-merge regeneration
  workflow.
- Action input handling, JSON output, packaging membership, and publication
  automation were hardened.

### Fixed

- Hash framing, NUL-delimited Git filename handling, missing/malformed Git
  objects, source-aware version extraction, byte-accurate symlinks, and bounded
  file reads received fail-closed handling.
- Each individual declared path/pattern that matched nothing became fatal
  (0.9.1 already failed when the overall selection was empty). Malformed
  config/lock roots, invalid changed refs, self-referential lock paths, unsafe
  traversal, and stale provider metadata also failed closed.
- Canonical OpenAPI processing preserved more user-named keys that resembled
  annotation fields.

### Known issues discovered after release

- The documented glob grammar did not match v0.10: `*` crossed directory
  separators and `**` did not have conventional zero-or-more-directory
  behavior. Canonical providers did not share one selector implementation.
- v2 file hashes did not bind Git mode/type, so executable-bit changes and some
  regular-file/symlink transitions could verify clean.
- The lock did not bind all semantic configuration choices, and behavior only
  relied on a path-coverage warning instead of including the boundary digest.
- Strict generation could write a lock for a missing or divergent vendored copy
  that immediately failed verification.
- `consumers` validation treated every name as a configured-component foreign
  key, while examples also placed external downstream systems in the field.
  Unknown-name rejection itself worked; the model and documentation conflicted.
- `--allow-partial` could emit a null-containing lock that normal verification
  rejected, and an explicit compatibility gate could pass vacuously for a
  component with no version source.
- Impact output stopped at immediate consumers, verification policy was global,
  and slices could not derive membership from the consumer graph.
- `head`/`index` artifact reads could be combined with working-tree config or
  lock content instead of one source-bound control snapshot.
- There was no first-class derived-artifact freshness check; a stale generated
  contract could retain its recorded boundary digest.
- Component-scoped `verify --update` could regenerate outside the requested
  scope instead of refusing stale unselected entries.
- Canonical JSON/OpenAPI parsing accepted inputs or discarded contract data in
  several edge cases, and root-manifest-only discovery could produce no usable
  component.
- The release tag gate checked the main SHA and package version, but did not
  reject unresolved review threads. A high-priority vendored-copy review on
  PR #10 remained unresolved after merge and before tagging.

## [0.9.1] - 2026-05-03

### Fixed

- Anchored the TOML regex fallback to reject trailing invalid data on Python
  versions without `tomllib`.
- Read working-tree symlinks with `os.readlink()`, matching Git blob storage.
- Restored Python 3.8 compatibility in test-helper annotations.
- Used `source=head` in CI examples to avoid checkout line-ending differences.

### Added

- Boundary extraction status (`ok`, `partial`, or `error`) in generated
  component entries.
- Initial `LICENSE` and `CONTRIBUTING.md` governance files and status tests.

## [0.9.0] - 2026-05-03

### Added

- Initial public release with Git-backed component fingerprints for exact,
  behavior, boundary, and compatibility facets.
- JSON/YAML/TOML configuration, component slices, built-in raw and canonical
  providers, version sources, discovery, generation, verification, diff/status,
  GitHub Action, Docker, pre-commit, PyPI, and standalone archive entry points.

[Unreleased]: https://github.com/yzm1/boundver/compare/v0.19.0...HEAD
[0.19.0]: https://github.com/yzm1/boundver/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/yzm1/boundver/compare/v0.17.1...v0.18.0
[0.17.1]: https://github.com/yzm1/boundver/compare/v0.17.0...v0.17.1
[0.17.0]: https://github.com/yzm1/boundver/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/yzm1/boundver/compare/v0.15.2...v0.16.0
[0.15.2]: https://github.com/yzm1/boundver/compare/v0.15.1...v0.15.2
[0.15.1]: https://github.com/yzm1/boundver/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/yzm1/boundver/compare/v0.14.1...v0.15.0
[0.14.1]: https://github.com/yzm1/boundver/compare/v0.14.0...v0.14.1
[0.14.0]: https://github.com/yzm1/boundver/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/yzm1/boundver/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/yzm1/boundver/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/yzm1/boundver/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/yzm1/boundver/releases/tag/v0.10.0
[0.9.1]: https://github.com/yzm1/boundver/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/yzm1/boundver/releases/tag/v0.9.0
