# Configuration

Configuration precedence, lowest to highest:

1. application defaults;
2. `.paperflow/workspace.yaml`;
3. `.paperflow/workspace.local.yaml`;
4. `PAPERFLOW__SECTION__FIELD` environment variables;
5. explicit CLI overrides.

All resolved values are validated by strict Pydantic models. Unknown fields,
absolute Vault-specific roots, and parent traversal are rejected with the
field, current value, and repair location.

Keep machine choices and private subscription URLs in
`workspace.local.yaml`, which is ignored by Git. Plaintext tokens, passwords,
cookies, secrets, and API keys are rejected by `paperflow config set`.

Use `config show`, `show --resolved`, `validate`, `set`, `unset`,
`export-example`, and `doctor` to inspect and maintain configuration.

`obsidian.scheduler_owner` defaults to `obsidian`. Set it to `core` for
independent daily/Inbox/subscription scheduling while the local Core is
running. Time uses Asia/Shanghai. Core initially uses the existing Obsidian
subscription switch and interval. Once you adjust either setting through the
Obsidian Control Center, Windows PaperFlow tray, or `paperflow source schedule`,
Core remembers that setting for the current workspace. The global automation
switch and each source's enabled setting still apply. Login startup is opt-in
with `zotero service autostart --apply`; it uses the current Python environment
and current Windows user, so reapply it after moving the vault or its venv.

`discovery.enabled` controls arXiv discovery in automatic daily jobs and the
default `paperflow daily` run. The daily workflow still processes queued Inbox
requests and writes a brief. An explicit `--discover` or `--offline` applies
to one CLI run. Discovery uses the profiles in
`90 System/Taxonomy/arxiv-query-profiles.yaml` when present. New workspaces
receive the bundled `embodied-intelligence` profile, which Core also uses
when an older workspace lacks that file.
