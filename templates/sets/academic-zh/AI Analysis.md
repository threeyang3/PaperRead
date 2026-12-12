{% from 'reading.md' import overview, figure -%}
# {{ paper.display_title }}

{{ overview(reading) }}

{% if links.paper_hub %}[[{{ links.paper_hub.removesuffix('.md') }}|论文主页]]{% endif %}
{% if reading.pdf %}[[{{ reading.pdf }}|阅读原文 PDF]]{% endif %}

{% set titles = {'problem': '研究问题', 'contributions': '核心贡献', 'method': '核心方法', 'experiments': '实验设计', 'results': '关键结果', 'limitations': '局限性与潜在问题'} %}
{% for chapter in reading.chapters %}
## {{ chapter.heading or titles[chapter.key] }}

{% if chapter.body %}
{{ chapter.body }}
{% endif %}
{% for image in chapter.figures %}

{{ figure(image, reading.pdf) }}
{% endfor %}
{% for reply in chapter.replies %}

{{ reply }}
{% endfor %}
{% endfor %}
{% if reading.state == 'complete' and (analysis.get('novelty_reason') or analysis.get('completeness_reason') or analysis.get('reproducibility_reason')) %}
## 研究质量判断

{% for key, name in [('novelty', '创新性'), ('completeness', '完成度'), ('reproducibility', '可复现性')] %}
{% if analysis.get(key + '_reason') -%}
- **{{ name }}**{% if analysis.get(key + '_score') %} · {{ analysis[key + '_score'] }}/5{% endif %}　{{ analysis[key + '_reason'] }}
{% endif -%}
{% endfor %}
{% endif %}
{% if reading.more_figures %}
## 更多论文原图

{% for image in reading.more_figures %}
{{ figure(image, reading.pdf) }}

{% endfor %}
{% endif %}
{% if relations.citations or relations.methods or relations.datasets %}
## 相关资料

{% if relations.citations %}
### 已验证引用

{% for item in relations.citations %}- {{ item }}
{% endfor %}
{% endif %}
{% if relations.methods %}**方法**　{{ relations.methods | join('、') }}
{% endif %}
{% if relations.datasets %}**数据集**　{{ relations.datasets | join('、') }}
{% endif %}
{% endif %}
