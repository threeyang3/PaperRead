# Obsidian-native automation

PaperFlow 1.6.0 supports Core-owned scheduling independently of
Obsidian Desktop. Core checks due work every 20 seconds, uses Asia/Shanghai
dates, records completed runs durably, and avoids overlapping jobs. New Vaults
created by the first-run wizard keep automation disabled until configured.

On Windows, `paperflow zotero service autostart --vault <vault> --apply`
registers a current-user login task that starts Core without a console window.
Inspect it with the same command without `--apply`. Legacy `schedule` commands
continue to inspect or remove old pipeline tasks.

The Obsidian plugin retains the background tracks below as a compatibility
scheduler. It yields after it verifies a live Core session for this Vault and
confirms that Core owns its schedule. If a worker exits during a job, the
operating system releases its lock so another worker can retry the job.

## Subscription synchronization

When Core owns scheduling, the Obsidian Control Center's subscription track and
`paperflow source schedule` manage the same saved setting. On Windows, the
[PaperFlow tray](installation/windows.md#管理订阅同步) also shows the last and
next run in Beijing time and offers pause, resume, interval changes, and an
immediate sync. Pausing affects future automatic runs. A manual sync can still
run while automatic sync is paused.

If Core is unavailable while configured as the owner, Obsidian's compatibility
track uses the saved pause and interval settings. Change those settings after
Core restarts. With Obsidian configured as the owner, the track uses the plugin's
settings and runs `paperflow source sync --all`. Both schedulers read the enabled
sources from local subscription configuration. Per-source trust can be:

- `metadata-only`;
- `metadata-and-ai`;
- `disabled`.

Every Feed, manifest path, reader/schema version, and SHA256 is validated before
immutable Raw or AI records are copied. Community revisions additionally have
their canonical `content_sha256` recomputed before cache writes. Remote code is never executed and User
Data is never modified. Subscription caches are excluded from public Feed
publishing, so a host does not silently republish another publisher's records.
Feed v2 Community capability is copied only into a read-only cache; legacy
subscriptions default to Raw/AI capabilities.

## Automatic source-host publishing

Unattended publication is off until the user authorizes it in the Control
Center. Once authorized, each scheduled run:

1. requires publishing to be enabled and the configured GitHub repository to
   exactly match the local Feed `origin`;
2. builds a deterministic Feed containing only locally produced Raw and AI
   records;
3. validates the Feed and every checksum;
4. runs the privacy scan;
5. checks the Git working tree and stops without a commit when content is
   unchanged;
6. commits and pushes only the configured branch.

Any failed gate stops the run. Git hooks stay disabled. User Data, PDFs,
rendered notes, paths, logs, databases, and subscription caches are excluded.

The development build checks the active branch and all push URLs before
building. Unattended publication pauses on any staged, modified, untracked
or ignored files in the Feed checkout. Review local work before retrying.
PaperFlow stages only the changed paths it manages.

## Version discovery and safe upgrades

The update track reads the latest non-draft, non-prerelease GitHub Release from
the fixed repository in `updates.repository_url`. When a newer semantic version
exists, PaperFlow can automatically download:

- `paperflow-<version>-py3-none-any.whl`;
- `SHA256SUMS`.

The wheel is staged only when its SHA256 matches the published checksum. Applying
an update always requires a separate user confirmation. The apply transaction:

1. verifies the staged wheel again;
2. creates a Workspace backup;
3. extracts and imports the new runtime in isolation;
4. keeps the previous runtime as rollback material;
5. switches the managed Vault runtime;
6. finalizes formal Workspace migration and versioned Obsidian resources;
7. verifies the migration.

If runtime finalization fails, the previous runtime is restored. Resource
installers also keep their own backups. Obsidian must be restarted after a
successful apply so the newly installed plugin code is loaded.

PaperFlow never downloads an update from an arbitrary UI-provided host: the URL
must identify one normal HTTPS GitHub owner/repository. GitHub Release assets
must use GitHub HTTPS download hosts.

## Scheduling behavior

The daily workflow has first priority, followed by source synchronization,
automatic publishing, and update checks. Only one PaperFlow job runs at a time.
Missed daily work catches up when the active scheduler resumes; interval tracks
become due after their last recorded run. Closing Obsidian stops its compatibility
tracks, while a separately running Core continues its enabled tracks.
