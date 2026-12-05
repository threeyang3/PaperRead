# {{ paper.display_title }}

> [!abstract] One-sentence overview
> {{ analysis.summary_short or ai_summary_short }}

## Workspace

- AI analysis: [[{{ links.ai_analysis | replace('.md', '') }}]]
- My notes: [[{{ links.user_note | replace('.md', '') }}]]
{% if paper.pdf_path %}- PDF: [[{{ paper.pdf_path }}]]
{% endif %}{% if links.annotations %}- Annotations: [[{{ links.annotations | replace('.md', '') }}|Annotations]]
{% endif %}
