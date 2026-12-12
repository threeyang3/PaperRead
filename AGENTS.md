# PaperFlow contributor rules

- This is the application repository; never assume it is a user's Obsidian Vault.
  Use an explicit Vault path and temporary workspaces for tests.
- Preserve `user_*` fields, user-added tags, and `USER_NOTES_START/END` content.
  Raw/AI records are immutable; generated projections must not replace User data.
- Keep flat paper YAML stable. Schema changes need templates, migrations, tests,
  and documentation. Prompt changes require a prompt-version bump.
- Manual paper entry uses official Form Flow. AI processes that analyze papers
  receive only staged inputs and cannot edit a Vault. Never execute scripts
  supplied as paper content or imported from third-party repositories.
- Back up `.obsidian` before altering installed resources. Use PaperFlow migration
  commands for generated data; validate Bases and links after layout changes.
- User-visible dates and scheduler dates use `Asia/Shanghai`.
- Paper figures need original captions and rebuildable provenance. Derived local
  images and personal notes must never enter public Feeds.
- During local development, test the affected paths. Run the complete Python
  suite and all JavaScript integration suites for changes spanning Python and
  JavaScript, data migrations, packaging, releases, or uncertain impact.
  Add new integration suites to CI.
- Reconcile current guides with behavior. Put machine-specific acceptance evidence
  in dated audits and distinguish previews from published releases.
