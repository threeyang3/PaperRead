# PaperFlow verification matrix

## 2026-12-13 Mac reader workflow

The [Mac reader workflow check](audits/macos-reader-workflow-2026-12-13.md)
compares installed and development behavior with three local PDF copies and
simulated web replies. It also checks existing discussion records against
the local reading clients' data and ReadPaper snapshot. The development
retest connects the Zotero JavaScript client to an isolated loopback Core
and exercises the reading panel in a hidden preview with simulated state.
Native clients and live web replies remain unverified in this run.

## 2026-12-12 local development review

The [review and regression report](audits/project-review-2026-12-12.md)
covers Feed permissions, PDF revisions, note preservation, task recovery,
client state and a fresh installation in an isolated Vault. This run covers
local development sources. Native desktop and online acceptance remain open.

## 2026-11-30 ReadPaper and portable web results

The Windows reading Vault can open the existing ReadPaper catalog. A second
Workspace imported the real π0.5 ChatGPT answer from a local repository file
and reproduced its model and six analysis sections in the two reading clients.
The portable installer now contains the matching clients and a POSIX installer.
[Acceptance and remaining live-platform coverage](audits/readpaper-portability-2026-11-30.md)

## 2026-11-29 native full workflow

- The latest remote main revision was merged and the same paper was verified
  across native Zotero, Core, Obsidian and a local Git Feed. Native Form Flow and
  the reverse Obsidian to Zotero import were exercised with a separate paper.
- [Windows end-to-end acceptance](audits/windows-full-workflow-2026-11-29.md)

## 2026-11-29 Windows subscription controls

- Windows Explorer registered and removed the tray icon. The native popup
  dispatched pause, manual sync, interval and exit actions in an isolated test.
- A separate live Core test verified CLI changes through restarts and synced a
  local Git Feed while automatic runs were paused. Obsidian integration tests
  verified ownership changes and operations submitted while polling.
- [Windows subscription acceptance evidence](audits/windows-subscription-controls-2026-11-29.md)

## 2026-10-13 submission review

- Follow-up regression: **411 passed, 1 skipped**; all nine Node integration
  suites pass. The skip is a Windows directory-symlink prerequisite.
- Ruff lint/format checks and mypy pass with isolated quality-tool wheels;
  the installed Core environment was not changed to install these tools.
- Windows Core identity now parses the actual command line and compares an exact
  resolved Vault path, including Unicode/spaces. A similarly prefixed path is
  rejected. Closing the initialization wizard cannot re-enable new-Vault automation.
- All nine Node suites are included in CI. Obsidian reload has no captured errors;
  current workspace and path validation pass, and repeated Core start verifies
  authentication without replacing the running service.
- Setup/scheduling guides and contributor rules were reconciled. A 68-document
  inventory (69 documents after adding this review) found no broken relative links.
  All 39 protected personal/configuration files retain their hashes.
- Source updates are submitted for review; local preview bundles are rebuilt
  with checksums. No formal version/tag/release is created. Clean-computer
  installation and native Zotero preview4 job controls still need acceptance.
- Local evidence: `.paperflow/backups/submission-review-20261013`.

## 2026-10-13 first-run audit and paired preview

- Full suite: **409 passed, 1 skipped**; all nine Node integration suites pass.
- Tests cover staged initialization failure/retry, interrupted final publication,
  rollback with concurrent personal edits, custom Form Flow conflict retention
  on repeated calls with legacy states, authenticated nondefault-port checks,
  duplicate Windows listener rejection and read-only process existence checks.
- The real machine had competing Core instances and a false-positive public
  health check while authenticated jobs returned 401. Duplicate services were
  stopped; exclusive binding and a Windows read-only PID query now prevent
  token-file replacement and process termination during status checks.
- Current-user startup task is running again. The native wizard verifies the
  real Core session; repeated service start reports authenticated already-running.
- A compatible Core wheel is now built using isolated build-tool wheels. Its
  extracted package code/resources initialize a temporary workspace successfully
  with existing development dependencies. This is not a clean-computer install test.
- `PaperFlow-First-Run-Preview-20261013.zip` contains that Core wheel, the current
  Obsidian preview, Zotero settings-preview4, setup README and checksums. Nothing
  was pushed or formally released; Python, dependencies and AI login remain external.
- Evidence is in `.paperflow/backups/onboarding-audit-20261013`.

## 2026-10-13 Obsidian first-run wizard

- Local plugin preview provides startup detection, a command/settings entry,
  a bounded Python/Core capability probe, read-only initialization preview,
  digest-confirmed initialization, Core startup, pairing-token copy and
  preparation of Form Flow integration after that plugin is installed.
- Temporary workspace tests verify initialization without network/AI work,
  configuration backup, private-note preservation, conflicting Base/template
  rejection, stale preview rejection, repeat-call idempotency and missing
  Form Flow handling. New workspaces keep automatic scheduling off.
- Native Obsidian accepts the updated plugin. The wizard detects the real
  vault Python/Core and reports ArxivLearn ready with zero initialization
  changes and no validation errors; screenshots and JSON evidence are in
  `.paperflow/backups/first-run-wizard-20261013`. No second user vault was opened.
- Full Python suite: **402 passed, 1 skipped**; all nine Node integration
  suites pass, including first-run startup suppression and wizard progression.
- Windows Core startup closes inherited Obsidian output handles; a real
  captured-pipe subprocess regression test passes, and the native wizard's
  real background Core start returns in about 0.9 seconds.
- This is an unreleased local preview. Python/Core/AI prerequisites remain
  external; the wizard guides installation but does not silently install them.
- The initial active environment lacked build tooling. The follow-up first-run
  audit above produced a compatible Core wheel with isolated build-tool wheels;
  the new plugin requires that onboarding-capable Core code.

## 2026-10-12 migrated Windows workspace

The local ArxivLearn Workspace now resides at `E:/Develop/ArxivLearn`.
Obsidian 1.14.4 and its console CLI load Form Flow 0.0.8, Automation 1.5.1,
and PDF++ 0.40.31. The Control Center is loaded and automation reports no
configuration error.

- Windows Obsidian discovery now checks standard installation directories
  without requiring PATH and prefers the `.com` console launcher.
- Workspace v3 verification accepts exact PDF wikilinks with an omitted
  extension, page anchor, or alias. Wrong versions and filename prefixes are
  rejected. The real Vault passes PDF hashes, note links, Derived paths, and
  Base verification with zero user-note modifications.
- Full Python suite: **395 passed, 1 skipped**. All nine Node integration
  suites pass, including settings/empty-library onboarding, authenticated
  status, old preference recovery and failed-pairing preservation.
- Obsidian linkage acceptance: the real π0.5 reading command opens PDF,
  canonical annotation index, Review and Community; the target panes are visible
  and Core ownership is true. Replaying the existing ZENNESWW Reader event through
  authenticated HTTP leaves its mirror unchanged and shows its page-7 test comment
  in Obsidian. Tests cover modification/deletion, private-note preservation,
  untrusted Markdown escaping, pure CLI JSON, pending PDF load and pane reuse.
  Evidence is under `.paperflow/backups/obsidian-linkage-20261012`.
- Personal Community submission targets `threeyang3/ArXiv-data`. The connected
  user is `threeyang3` and repository metadata confirms admin/push permission.
  Both selected outbox snapshots match the current remote bytes. No network
  writes occurred. Tests verify digest/identity rejection, nested privacy,
  immutable conflicts, and draft branch/PR plus manifest/checksum creation.
  A real new-content PR has not been submitted; organization Team/fork access
  and a production CLI token remain separate from the Codex GitHub connection.
- Core independent scheduling and native current-user Windows login startup
  are enabled locally. Task `PaperFlow-Core-7dfb5e485838` is running via
  `pythonw.exe`; `/health` reports Core ownership with no scheduler error.
  Tests cover Beijing catch-up, restart deduplication, active-job exclusion,
  subscription interval, invalid scheduling time and partial failure markers.
  A full logout/login and abnormal process crash have not been performed.
- Retry preserves the prior failure record, normalizes a legacy arXiv version
  UID and uses current configuration; duplicates reuse an active retry.
  Native job controls and richer AI Markdown are in settings-preview4; their
  new native UI still needs installation and user validation. Existing native
  Preview 2 pairing/import/annotation/refresh acceptance remains valid.
- Feynman refresh keeps existing question IDs and answers across reordering
  and empty analyses. Adding a personal question works without AI output;
  this does not imply the user has completed a real learning exercise.
- The Obsidian daily workflow completed on 2026-10-12 and generated the
  current brief. Discovery retrieved 100 candidates, with none selected in
  the configured recent window; this run therefore does not verify a new
  real-provider AI analysis.
- The real Feed sync validates 37 Raw, 37 AI and two Community records,
  reuses all 74 Raw/AI cache entries, has zero conflicts and zero User writes.
  Both plugin source-sync and update-auto finish with exit code 0.
- Update check reaches GitHub and reports installed/latest 1.5.1 with no
  update available. The earlier SSL error did not reproduce.
- Real local π0.5 (`arxiv:2504.16054`) reanalysis completes through Codex CLI
  0.162.1 and `gpt-6-astra`, producing a new immutable AI record and rendered
  Obsidian output. All 137 pre-snapshotted Raw/User Note/Review/Annotation files
  remain byte-identical. This reanalysis does not verify a new Zotero import.
- Zotero 10.0.6 in `D:/Zotero` detects installed/active plugin 1.5.1. A local
  settings-preview package adds a PreferencePanes registration and a Tools
  menu; the user still needs to install this package and validate the native
  settings UI and real Core pairing. A pre-migration device record does not
  prove a current-machine connection.
- The user confirms the first settings preview displays its pane, but its
  buttons were inactive: handlers called the nonexistent `getPaneScope()`.
  Preview 2 uses native `getScope()`, verified against the installed Zotero
  application resource. Regression checks execute all five button handlers.
  The user confirms Preview 2 buttons respond and connection succeeds.
  Core records a new device pairing at 2026-10-12 08:48:27 Asia/Shanghai.
  The displayed failed analysis is a 2026-07-28 legacy job targeting the
  previous machine's missing Vault path; no new analysis failure was observed.
  The user confirms the paper, PDF and AI Markdown are visible after import.
  Core verifies their new mapping at 2026-10-12 08:50:06 Asia/Shanghai; PDF
  SHA-256 equals the successful Astra analysis source hash. The new render job
  completes, and all 137 protected snapshot files remain byte-identical.
  After Core restarts (PID 30976 → 30464), the user confirms connection without
  re-pairing. The current device's `last_used_at` advances to 2026-10-12
  08:52:37 Asia/Shanghai, confirming session refresh. A new page-7 highlight
  `ZENNESWW` arrives in the SYSTEM_MANAGED mirror with an exact Chinese test
  comment and two PDF position rectangles. The annotation count grows from
  one historical record to two; no historical mirror is removed. Health
  remains clean and all 137 protected files remain unchanged.
- `status --vault` reads modern plugin-state runtime rather than stale
  settings; custom Zotero executable discovery also checks PATH.
- A third local settings preview distinguishes current-day and historical
  failures, shows Beijing timestamps and paper identities, and authenticates
  the Control Center badge through jobs access. Regression checks cover UTC
  day rollover, old active jobs, unknown dates, 401 and closing during refresh.
  This preview's changed native UI remains unverified until installed; the
  already-installed Preview 2 workflow remains the real end-to-end evidence.

Automatic publishing remains disabled. This work does not publish a Release,
push a Feed, change schemas/prompts, or migrate generated paper data.

The Windows Core launcher no longer combines DETACHED_PROCESS with
CREATE_NO_WINDOW. A real venv subprocess regression verifies a zero console
handle. The old visible Core process exits after a managed restart; new Core
PID 41672 serves authenticated jobs (HTTP 200) with no active jobs. Zotero
pairing data is retained; this backend fix requires no XPI change.

## 2026-08-11 application service convergence

PR #19 merged into `main` as `0b6573f490e8f3f2c23620b9007e443721ccac42`.
The post-merge Golden, full Python, static-quality, and isolated CLI smoke gates
passed before development continued on `refactor/core-entrypoint-convergence`.

| Convergence acceptance item | Verdict | Automated evidence |
| --- | --- | --- |
| CLI add/analyze/refresh/render use the application service | PASS | Existing CLI wrappers and Golden Workflow exercise the shared service. |
| Form Flow add uses the application service | PASS | `process_inbox` constructs `AddPaperRequest`; direct pipeline ownership was removed. |
| Application input and result contracts are stable | PASS | `test_service_add_uses_explicit_application_request` and service contract tests cover `AddPaperRequest` and `OperationResult`. |
| Duplicate explicit intent updates the User sidecar | PASS | `test_duplicate_form_flow_updates_user_projection_without_system_reprocessing`. |
| Duplicate explicit intent refreshes Paper Hub and compatibility JSON | PASS | The same Golden scenario checks all three user-state projections. |
| Duplicate user update skips PDF, extraction, and AI work | PASS | Download, extraction, and provider counters remain unchanged. |
| Duplicate user update preserves User Note, Review, and Annotation | PASS | The Golden scenario compares all three artifact hashes and inspects Review/Annotation state. |
| AI failure/retry and import-intent restoration do not regress | PASS | All prior Golden scenarios remain green. |

Final local gate results on Windows and Python 3.12.13:

- full Python suite: **360 passed, 1 skipped**;
- Golden Workflow: **10 passed**;
- total coverage: **74.18%**; 70% and critical coverage gates: **PASS**;
- Ruff, targeted new-file formatting, repository format check, and mypy:
  **PASS**;
- five Node integration suites: **PASS**;
- version consistency (`1.5.1`), release build, and 17 packaging tests:
  **PASS**.

## 2026-08-10 core Golden Workflow

This verification targets the local working tree on branch
`fix/core-golden-workflow`. It does not claim a published release and does not
modify a real user Vault. Exact final suite counts are recorded after the full
gate run; the dedicated Golden Workflow currently passes 9/9 scenarios.

| Core acceptance item | Verdict | Automated evidence |
| --- | --- | --- |
| Fresh Workspace includes canonical taxonomy | PASS | Golden tests initialize an empty temporary Vault and import without copying project files manually. |
| `paper add` creates Raw, PDF, Paper Hub, and User Note | PASS | `test_import_without_unmatched_topics_completes`. |
| Explicit `--vault` works outside Vault cwd | PASS | All Golden CLI calls run from a separate temporary cwd. |
| No-AI mode omits AI JSON and AI Markdown | PASS | `test_import_without_unmatched_topics_completes`. |
| Mock-AI mode creates immutable AI JSON and projection | PASS | `test_golden_workflow_preserves_user_owned_artifacts`. |
| Known topic creates no Manual Review | PASS | No-unmatched Golden scenario asserts no Review artifact and false manual-review state. |
| Unknown explicit topic creates a pending Manual Review | PASS | `test_import_with_unmatched_topics_creates_manual_review`. |
| Form Flow text is written directly to independent User Note | PASS | Full workflow asserts User Note content and Paper Hub link. |
| Existing paper accepts a new Form Flow note before system deduplication | PASS | `test_duplicate_form_flow_request_preserves_new_user_note`. |
| Same Form Flow request retry is idempotent | PASS | `test_form_flow_request_retry_does_not_duplicate_user_note`. |
| Different requests append independently | PASS | Duplicate-paper scenario processes second and third request IDs. |
| Repeating `review create` is byte-identical and keeps review ID | PASS | Full workflow hashes the file before and after the second command. |
| Analyze preserves Review | PASS | Full workflow compares the Review hash after each write-capable operation. |
| Analyze, refresh, render, and duplicate add preserve User Note | PASS | Full workflow compares the User Note hash after every operation. |
| Annotation survives analyze, refresh, render, and duplicate add | PASS | Full workflow compares the Annotation hash after every operation. |
| Duplicate add reuses the paper and user artifacts | PASS | Full workflow re-adds the same source and verifies stable paths/hashes. |
| Render preserves business Manual Review state | PASS | Unknown-topic scenario renders again and retains the state. |
| AI failure leaves PDF/text and retryable checkpoint | PASS | `test_ai_failure_is_inspectable_and_retry_reuses_local_artifacts`. |
| Form Flow note exists before AI-failure retry | PASS | `test_form_flow_note_survives_ai_failure_and_analyze_retry`. |
| Form Flow import intent survives AI-failure retry | PASS | `test_form_flow_retry_preserves_import_intent` asserts priority 5, favorite, queued state, both tags, known topic hint, user note, a post-failure sidecar edit, local PDF/text reuse, and completed AI/job states. |
| Failed AI render creates no AI Markdown | PASS | `test_render_failed_analysis_does_not_create_ai_markdown`. |
| Analyze retry reuses local PDF/text | PASS | Failure/retry test asserts one download and one extraction total. |
| `paper inspect` reports all core artifacts and latest job | PASS | No-AI and failure/retry scenarios inspect structured output. |
| Getting Started commands use explicit Vault and are executable outside it | PASS | CLI structure is exercised by Golden tests; documentation mirrors those commands. |

Final gate results on Windows, uv 0.12.0 and Python 3.12.13:

- `uv run --extra quality pytest --cov=paperflow`: **355 passed, 1 skipped**,
  **73.99%** total coverage (70% gate and critical coverage gate passed);
- Golden Workflow: **9 passed**;
- Ruff check/format and mypy (`134` source files): **PASS**;
- scheduler, Automation lifecycle, Zotero Core client, Zotero public API, and
  Zotero UI Node integration suites: **PASS**;
- version consistency (`1.5.1`), local release build, and packaging tests:
  **PASS**;
- no tag, release, Feed publication, or real-Vault mutation was performed.

## 2026-07-28 historical environment acceptance

The following table is retained as dated evidence for the earlier real-Vault,
release-artifact, and isolated-Zotero acceptance. It is not a claim about the
current working tree's test count.

| Capability | Verdict | Evidence |
| --- | --- | --- |
| Chinese UI selection | Pass | `paperflow language` resolved `zh-CN` from Obsidian. Unit tests cover `zh`, `zh-CN`, explicit English override, and both translation branches. Original paper titles, abstracts, quotations, citations, and extracted text remain unchanged. |
| Obsidian-native scheduling | Pass | The plugin lifecycle test covers startup, Vault events, Inbox debounce, five-minute polling, daily due/catch-up rules, and disabled catch-up. Doctor reports `daily=08:00`, `inbox=5m`, and Windows scheduler independence. |
| Offline daily workflow | Pass | `paperflow daily --offline` completed with no errors and generated `40 Daily Briefs/2026-07-18.md` without arXiv requests or AI calls. |
| Agent provider and model settings | Pass | The Control Center and `ai set-profile` atomically configure profile, Codex/Claude/ChatGPT Web/Mock provider, model, timeout, fallback, reuse, and reanalysis policy. Provider probes found Claude Code 2.1.206, Playwright/Edge, and deterministic Mock. Prior real Claude runs through the configured Xiaomi endpoint persisted π0, FAST, and π0.5 analyses with explicit `mimo-v2.5` provenance. |
| Codex reasoning effort | Pass | `low`, `medium`, `high`, `xhigh`, and `max` are validated and passed to Codex as a bounded `model_reasoning_effort` config override. |
| ChatGPT Web analysis | Safe handoff verified; successful upload pending | The dedicated Edge/Playwright channel launched with explicit PDF consent and Vault-external browser state. It safely paused before upload because the strongest visible model could not be identified, recorded `user-action-required`, and did not silently downgrade or publish an analysis. A logged-in account/menu compatible with the configured strength policy is still needed for the successful-upload acceptance case. |
| Agent tool settings | Intentional fixed boundary | Arbitrary tools are not user-configurable. Codex receives staged inputs in a read-only sandbox; Claude starts with an empty tool set. Neither may write the Vault or execute paper, LaTeX, repository, or installer scripts. The Control Center explains this boundary. |
| User-focused Control Center | Pass | The lifecycle DOM contains one task shelf with seven current goals: collect, discover, library, reading, annotation, reproduction, and daily review. Analysis and Agent configuration are separate input cards. The real ArxivLearn Control Center loaded after the fixed wheel install. |
| PDF visual annotation loop | Pass | PDF++ 0.40.31 is installed and enabled. The adapter feature-detects `pdf-plus:copy-link-to-selection`, validates the clipboard link against the current versioned PDF, and otherwise opens an explicit page/text fallback. The π0.5 annotation `ann-3a5a...` validated, opened a yellow PDF++ highlight, and is listed in `60 Annotations/arxiv_2504.16054/index.md`; the old year index SHA256 stayed unchanged. |
| Zotero/Core/Obsidian π0.5 loop | Pass | In an isolated Zotero 9.0.6 Profile, `arxiv:2504.16054` created/reused the PaperFlow Collection and item `8XL74URF`, imported PDF `JV46V7IT`, verified SHA-256 `6a1029fd...34b64c`, attached AI Markdown `I7N92IGU`, refreshed mapping, and rendered `20 AI Analyses/2025/2504.16054.analysis.md`. Reader annotation `HQQVWNGR` mirrored highlight text, user comment, page, color, and position. The main Profile was not used for writes. |
| Zotero loopback authentication | Pass | A valid short-lived session establishes a local device pairing. After Core restart the plugin exchanges the pairing for a fresh session without asking the user to copy another token; protected routes still reject missing/invalid authentication. Pairing/session secrets remain local and are excluded from Git, Feed, and release artifacts. |
| Control Center i18n | Pass | Plugin integration tests render and assert both Chinese and English UI branches. The running Obsidian DOM reported language `zh`. |
| Caption-backed paper figures | Pass | 29 representative embodied-AI/tactile/VLA PDFs retain 166 checksummed Derived PNGs. New selection is adaptive by quality, semantic coverage, and duplication; 12 is only a safety ceiling. All manifests pass schema, Vault-bound path, source-PDF SHA256, and PNG SHA256 validation. |
| Visual-note preservation | Pass | Template bundle v6 prefers original arXiv HTML images, records their provenance, falls back to caption-backed PDF crops, and groups architecture/method, experiment/result, and task/hardware figures. Existing Derived embeds remain rebuildable. |
| Community GitHub round trip | Pass | Two explicit π0.5 annotation/comment snapshots passed privacy and checksum validation, were pushed to `threeyang3/ArXiv-data` at `c23cfe4`, cloned back through Feed v2, cached read-only, and rendered into one local Community note with `user_records_modified: 0`. |
| Published AI isolation | Pass | Feed AI reads only `.paperflow/data/ai`; a regression test edits rendered paper Markdown and confirms the published AI JSON remains byte-identical. Community publication likewise reads only immutable opt-in outbox snapshots. |
| Visual Base browsing | Pass | `Paper Library.base` opens with 29 image-backed Cards in “视觉浏览” plus an independent “触觉论文” Cards view; sortable table views remain available. Card labels display 第一作者、年份、主要主题、综合评分、阅读状态 and 优先级 under the Chinese Obsidian locale. Obsidian 1.12.7 reports both views as `cards`, returns all 29 paths, and captures no runtime or console errors. |
| Representative sample AI analysis | Pass | All 29 curated samples report `ai_analysis_status=complete`: 26 with Codex `gpt-5.4`, and π0/FAST/π0.5 with Claude Code `mimo-v2.5` provenance. Original titles, captions, figures, and paper text remain in the source language while the explanatory analysis renders in Chinese. |
| Local-first reanalysis | Pass | Existing-paper analysis now reuses local metadata, extracted text, PDF, and visual manifests. Real retries completed Habitat, DIGIT, RMA, ReSkin, Octo, and OpenVLA without arXiv access; Raw snapshots remained immutable and new AI/Derived records were persisted. |
| Repository separation | Pass | `PaperRead` contains the MIT-licensed application; `ArXiv-data` is an independent public CC BY 4.0 Feed repository. Software releases and data refreshes no longer share a default branch or update cadence. |
| Public Feed round trip | Pass | The independent `ArXiv-data` GitHub Feed contains 29 Raw + 29 AI records and passed schema, privacy, provenance, checksum, and Windows clone validation. Remote sync created 58 read-only cache records with 0 conflicts, 0 User writes, and no remote code execution; a second sync created 0 and reused all 58. |
| Cross-platform Feed checksums | Pass | Generated Feed text is LF-stable and includes `.gitattributes`. A regression test clones with Windows `core.autocrlf=true` and validates every checksum; the same fix was pushed and verified through a real GitHub clone. |
| Workspace v3 migration and rollback | Pass | Regression coverage includes stale `layer_paths.derived` PDF paths and visual assets. ArxivLearn `migrate verify-workspace-v3` reports `ok=true`, zero missing files, hash mismatches, note-link mismatches, Derived path mismatches, Base errors, and zero modified user-note sections. |
| Community contribution integrity | Pass | Publisher and subscriber share one canonical JSON `content_sha256` rule. Subscription ingestion rejects a revision whose body or any other hashed payload field was altered, before writing the read-only cache. Privacy/copyright gates remain fail-closed. |
| Path and Workspace validation | Pass | `paths validate`, `workspace validate`, `health`, migration verification, paper validation, and audit passed in ArxivLearn. Health found no mojibake, missing visual embeds, broken assets, pending reanalysis, or sync conflicts. |
| Release packaging | Pass | The final build creates wheel, sdist, `PaperFlow-Offline-Installer-1.5.0.zip`, `PaperFlow-Template-Vault-1.5.0.zip`, schema/template ZIPs, checksums, and migration notes. The Offline Installer contains no Python runtime and does not claim self-contained portability. Positive-whitelist audits exclude papers, PDFs, user notes, runtime state, caches, logs, databases, browser state, and arbitrary `.obsidian` state. |
| Clean installation | Pass | The fixed 1.5.0 wheel and sdist build successfully; wheel SHA256 is `e745fadac0160ab2e5c2def7ab1c8a791adff92f42c6859155ee54d36f15b8eb`. The wheel was force-reinstalled into ArxivLearn's `.paperflow/.venv`, and Workspace repair installed integration v10. |
| Automated regression | Pass | All 202 tests in the authoritative repository `tests/` tree and all Zotero JavaScript integration suites pass. Coverage includes four unique reading leaves, PDF focus, PDF++ selection success/fallback, canonical annotation indexing, Zotero pairing/session refresh, PDF staging/import, AI Markdown attachment, direct Zotero 9 annotation properties, manual annotation resync, Workspace v3 repair, rollback, Community tamper rejection, Feed privacy, lifecycle, and scheduling. |
| Doctor and product audit | Pass | ArxivLearn `doctor --no-network` and `audit` passed. Doctor reports zh-CN, PDF++ 0.40.31, Form Flow, PaperFlow Automation, Obsidian-native scheduling, no sync conflicts, and Windows scheduler independence. Audit passed all listed product, migration, privacy, and packaging gates. |
| Runtime plugin health | Pass | After installing integration v10, Obsidian reload reported no plugin errors and no captured console errors. The real command opened versioned PDF, canonical Annotation, Review, and Community leaves and focused the PDF. A final screenshot was captured at `.paperflow/runtime/pdf-annotation-index-v10.png`. |

## Portability assessment

The current development bundle contains the Core wheel, Windows and POSIX
installers, Obsidian ZIP, Zotero XPI and setup guides. Python 3.11+ and its
platform-specific dependencies are separate installations. On Windows and
macOS the Obsidian plugin discovers the Vault-local interpreter for that OS.
Copy the private Vault, restore the Zotero library through Zotero, create a
new environment and pair the clients with the new computer's Core.
[Move an existing reading workspace](installation/move-workspace.md)

## Reproduction sequence

1. Install the 1.5.0 wheel or use the PaperFlow Offline Installer Bundle.
2. Initialize or import a PaperFlow Workspace and open it in Obsidian Desktop.
3. Install/enable the versioned Form Flow and PaperFlow Automation resources.
4. Run `paperflow migrate workspace-v3 --dry-run`, review and apply it, then run
   `paperflow migrate verify-workspace-v3`, `paperflow doctor`, `paperflow
   audit`, `paperflow paths validate`, and `paperflow workspace validate`.
5. Run the default pytest suite and all nine Node integration suites when
   developing from source.

Default Obsidian automation needs no Windows Task Scheduler registration or
user PATH mutation and catches up after launch. The optional Core owner and
current-user login task allow scheduling while Obsidian is closed, provided
the computer is running and the user is logged in.
