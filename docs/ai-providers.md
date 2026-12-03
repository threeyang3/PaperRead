# AI providers

PaperFlow supports `codex`, `claude`, `chatgpt-web`, `openai-api`, and deterministic `mock` providers behind
one interface: availability, model listing, config validation, analysis, and
provenance.

For browser analysis, use Zotero GPT Pro with ChatGPT, DeepSeek or Gemini in
Edge. Copy the prompt from the current paper in Obsidian, run it in GPT Pro,
and import its copied JSON reply or choose a result file. The reader verifies
the paper, version and PDF digest locally. [Producer and consumer guide](web-analysis-exchange.md)

Profiles independently select provider, model, timeout, reasoning effort,
fallback, Feed reuse, and reanalysis policy for triage, full analysis, fallback
analysis, and reanalysis. An empty model means the user's CLI default.

For Codex, PaperFlow passes a bounded `model_reasoning_effort` override using
the CLI `--config key=value` interface. Supported values are `low`, `medium`,
`high`, `xhigh`, and `max`; an empty value preserves the CLI default. Claude does not
use this Codex-specific setting.

PaperFlow probes `--version` and analysis help before use, filters extra
arguments through an allowlist, forces restricted/read-only operation, and
never opens, copies, or rewrites Codex/Claude credential files or global
configuration. Only staged metadata and selected paper text are given to an AI
process.

The legacy CLI `chatgpt-web` workflow supports a handoff to an existing signed-in Edge session attached
to Codex desktop. The explicit preparation command stages the PDF and `paper-analysis-v3`
prompt after you explicitly approve the upload.

```text
paperflow paper analyze arxiv:2504.16054 --edge-prepare --allow-pdf-upload --vault <vault>
paperflow paper analyze arxiv:2504.16054 --edge-result <result.json> --vault <vault>
```

Between these calls, the Codex desktop Edge extension uploads the staged copy
and captures the completed ChatGPT response and observed model. PaperFlow
validates the result before writing the analysis and its provenance. A fresh
job that returns different content creates a separate revision, even when
the model and PDF match. Replaying a completed job keeps the current reading.
See the
[workflow and privacy guide](ChatGPT网页分析与隐私.md) for the result format.

For explicitly invoked CLI workflows, the legacy `chatgpt-web` provider also supports the Vault-external dedicated Edge
profile with Playwright. The Obsidian client and the desktop Zotero Core delegate browser analysis to GPT Pro. The legacy CLI route uses its saved upload consent and pauses
when sign-in, CAPTCHA, or the model menu needs attention.

Tool access is a fixed safety contract rather than an arbitrary user setting:
Codex runs with `--sandbox read-only`, while Claude runs with `--tools ""`.

Claude receives a structured-output schema without the declarative Draft
`$schema` URI because Claude Code 2.1.206 rejects that metadata key. PaperFlow
does not weaken validation: the returned value is still checked against the
complete on-disk Draft 2020-12 schema before it can be persisted.

The real-provider acceptance test used the locally configured Xiaomi endpoint
and explicit `mimo-v2.5` model to import and analyze π0 (`2410.24164`), FAST
(`2501.09747`), and π0.5 (`2504.16054`). Every persisted analysis records
`provider=claude`, `model=mimo-v2.5`, prompt version, source hash, and profile.

## Optional direct API provider (no local Agent CLI)

Select `openai-api` in an AI profile to use HTTPS Chat Completions directly
(for compatible OpenAI/DeepSeek endpoints). The default CLI profiles remain
unchanged for backwards compatibility. Configure a workspace provider:

```yaml
ai:
  providers:
    openai-api:
      executable: ""
      model: "YOUR_SUPPORTED_MODEL"
      base_url: "https://api.openai.com/v1"
      api_key_env: "PAPERFLOW_OPENAI_API_KEY"
      max_output_tokens: 8192
      extra_args: []
  profiles:
    full_analysis:
      provider: "openai-api"
      model: "YOUR_SUPPORTED_MODEL"
```

Set `PAPERFLOW_OPENAI_API_KEY` in the **process environment**; never put a
literal token in a Vault YAML file, a plugin preference, or Git. For another
provider, set its HTTPS Chat Completions base URL and choose a supported model.
The same provider can be selected for the `triage` profile, removing the
discovery screening dependency on Codex CLI as well.

In the Obsidian Control Center, select **OpenAI-compatible API** under **Analyze an
imported paper** for a single run. To make it the default for paper imports, select
**Full analysis** under **Configure an execution Agent**, select the API provider,
enter the model, and save. Use **Test profile** to check configuration and key
availability without sending paper content.

Requests follow no redirects, read an environment key, bound response size,
and validate structured JSON against PaperFlow's schema before persistence.
They currently send *text extracted from the PDF*, not page images; scanned
figures and missing sections require a separate verification workflow.
Prompt/metadata/text are transmitted to the configured API host: confirm data
handling and pricing first. This is an **opt-in backend**, not yet a native
Zotero/Obsidian API chat UI or a cloud scheduler. Native-client and live-key
tests are required before declaring a CLI-free release complete.

For standalone Zotero Core, put `analysis.provider: openai-api` and
`analysis.providers.openai-api` with the same base_url/model/env settings in
`config.yaml`. Core still runs locally in this mode; you no longer need an
Agent CLI.
