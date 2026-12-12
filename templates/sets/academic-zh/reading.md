{% macro overview(reading) -%}
{% set labels = {'complete': '完整精读', 'discussion': '仅追问', 'failed': '分析失败', 'skipped': '未分析', 'pending': '未分析'} -%}
> [!abstract] {{ labels.get(reading.state, '未分析') }}{% if reading.state == 'failed' and reading.has_replies %} · 已保留追问{% endif %}
{% if reading.summary %}> {{ reading.summary | replace('\n', '\n> ') }}{% endif %}
{%- endmacro %}

{% macro figure(image, pdf, width=950) -%}
![[{{ image.path }}|{{ width }}]]

> [!quote]- Figure {{ image.figure_number }} · PDF 第 {{ image.page }} 页 · 原文图注
> {{ image.caption | replace('\n', '\n> ') }}
{% set html = image.get('source_type') == 'arxiv-html' and (image.get('source_url') or '').startswith('https://arxiv.org/html/') -%}
{% if html or pdf or image.get('source_type') == 'pdf-crop' %}>
> 来源 · {% if html %}[arXiv HTML 原图]({{ image.source_url }}){% elif image.get('source_type') == 'pdf-crop' %}PDF 裁剪{% endif %}{% if pdf %}{% if html or image.get('source_type') == 'pdf-crop' %} · {% endif %}[[{{ pdf }}#page={{ image.page }}|在原 PDF 中打开本页]]{% endif %}
{% endif %}
{%- endmacro %}
