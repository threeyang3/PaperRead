{% from 'reading.md' import overview, figure -%}
# {{ paper.display_title }}

{{ overview(reading) }}

{% if links.ai_analysis %}[[{{ links.ai_analysis.removesuffix('.md') }}|{{ '打开精读' if reading.state == 'complete' else '查看追问' if reading.has_replies else '查看已有分析' }}]]{% endif %}
{% if reading.pdf %}[[{{ reading.pdf }}|阅读原文 PDF]]{% endif %}

{% if reading.cover %}
{{ figure(reading.cover, reading.pdf, 800) }}
{% endif %}
{% if reading.state == 'complete' and analysis.get('recommendation') %}
## 阅读建议

{{ analysis.recommendation }}
{% if analysis.get('relevance_reason') and analysis.relevance_reason != analysis.recommendation %}

**与当前研究方向的关联**　{{ analysis.relevance_reason }}
{% endif %}
{% endif %}

## 工作区

{% if links.user_note %}- 我的笔记：[[{{ links.user_note.removesuffix('.md') }}]]{% endif %}
{% if links.annotations %}- 标注：[[{{ links.annotations.removesuffix('.md') }}|标注]]{% endif %}
{% if relations.related %}
## 相关论文

{% for item in relations.related %}- {{ item }}
{% endfor %}
{% endif %}
