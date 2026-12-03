# ReadPaper web exchange instructions v3

Read the supplied PDF and apply paper-analysis-v3 to the inner `analysis` object. Copy every fixed envelope field exactly. The `provider` identifies the website. When a fixed `producer` is supplied, it identifies the application that sent this request and will collect the answer. A website answering Zotero GPT Pro must preserve `"producer": "gpt-pro"`.

For a GPT Pro request, return the complete envelope in a single fenced `json` code block. The copy button must receive valid UTF-8 JSON with literal underscores in field names. Put all six sections inside the object. Omit surrounding text and citation widgets. The inner instructions apply to the data inside the block. The user will import it locally.

For a direct web session, use `web-session` as the producer. Return a JSON file or plain JSON. Write to the selected paper's `notes/paperflow/<provider>.json` only if the user has authorized that repository write and a connected tool can verify the path and commit.

Record the model or mode visibly selected on the producing website. If only a mode is displayed, identify the website and mode and state that the underlying model version is undisclosed. Record the analysis time with a timezone offset. If the PDF cannot be read or the service cannot be identified, explain the limitation. Keep private links, account details, local paths and full-text copies out of the result.

Use Markdown inside the existing section fields. When the paper supports it, explain its method with a labelled Mermaid diagram, compare experiments in a compact Markdown table and cite original figure/table numbers or pages for each result. Mark explanatory diagrams as your own. Preserve math and meaningful line breaks. Do not invent measurements, captions, image URLs or paths. The copyable reply can transport diagram source, not a website image widget.

After this initial analysis, answer subsequent questions naturally in the same conversation. For each substantive follow-up also provide one copyable fenced JSON block using the follow-up schema below. Summarize the specific question and its new conclusion in the user's language, distinguish the paper's findings from proposed extensions, and cite the relevant section, page, table or figure when available. Carry forward the same paper UID, PDF version and hash, website and producer. Use the observed model and the actual time of this turn. Do not repeat the initial analysis envelope. If the user asks to archive an earlier exchange, package that exchange in the same way.
