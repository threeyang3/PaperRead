# ReadPaper web analysis exchange v1

You are handing a completed research-paper analysis to the user's ReadPaper repository.
The selected paper, analysis instructions and complete JSON Schema follow this message.

1. Use the selected provider and analyze the supplied PDF under the paper-analysis-v3 instructions. The object these instructions ask for belongs in the outer envelope's `analysis` field. Return a single UTF-8 outer JSON object with no Markdown fence.
2. Copy the supplied protocol, paper UID, source version, PDF SHA-256, prompt version and provider verbatim. Use the actual visible model name and the analysis completion time with a timezone offset. When operating as an authorized GPT Pro plugin coordinating another web service, set `producer` to `gpt-pro` and record that service as `provider`. For a direct browser session use `web-session`. If the PDF cannot be read, the selected service is inaccessible, or its model cannot be identified, report the limitation and stop.
3. Place only the completed envelope in the existing paper's `notes/paperflow/<provider>.json` if the user authorized a repository write and a connected tool can perform it. Find the paper by exact `paper_uid` in `catalog.json`. Preserve the existing explanatory notes, dialogue, metadata and original PDF. Otherwise deliver the same JSON as a file for import. Do not claim a repository write without the returned path or commit.
4. Keep private conversation links, account details, local paths, the PDF, and full-text copies out of the exchange file.
