# ReadPaper web exchange instructions v2

Read the supplied PDF and apply paper-analysis-v3 to the inner `analysis` object. Copy every fixed envelope field exactly. The `provider` identifies the website. When a fixed `producer` is supplied, it identifies the application that sent this request and will collect the answer. A website answering Zotero GPT Pro must preserve `"producer": "gpt-pro"`.

For a GPT Pro request, return the complete envelope in a single fenced `json` code block. The copy button must receive valid UTF-8 JSON with literal underscores in field names. Put all six sections inside the object. Omit surrounding text and citation widgets. The inner instructions apply to the data inside the block. The user will import it locally.

For a direct web session, use `web-session` as the producer. Return a JSON file or plain JSON. Write to the selected paper's `notes/paperflow/<provider>.json` only if the user has authorized that repository write and a connected tool can verify the path and commit.

Record the model or mode visibly selected on the producing website. If only a mode is displayed, identify the website and mode and state that the underlying model version is undisclosed. Record the analysis time with a timezone offset. If the PDF cannot be read or the service cannot be identified, explain the limitation. Keep private links, account details, local paths and full-text copies out of the result.
