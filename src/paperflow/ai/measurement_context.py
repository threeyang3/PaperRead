"""Conservative row/metric matching for numeric PDF text. Never store source rows."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from typing import NamedTuple

_OWNER = re.compile(
    r"(?P<baseline>基线|对照组|(?<![a-z])baseline(?![a-z]))"
    r"|(?P<ours>本文|本方法|本模型|我们的方法|所提方法|(?<![a-z])(?:ours?|proposed)(?![a-z]))"
    r"|(?:模型|方法|\bmodel|\bmethod)\s*(?P<name>[a-z](?:[-_]?\d+)?)(?![a-z0-9])",
    re.I,
)
_METRIC = re.compile(
    r"(?P<accuracy>准确率|\bacc(?:uracy)?\b)|(?P<precision>精确率|\bprecision\b)"
    r"|(?P<recall>召回率|\brecall\b)|(?P<success>成功率|\bsuccess(?: rate)?\b)"
    r"|(?P<latency>延迟|时延|耗时|\blatency\b)|(?P<f1>\bf1(?:[ -]score)?\b)",
    re.I,
)


class Measurement(NamedTuple):
    value: str
    unit: str
    owner: str
    metric: str


def _labels(pattern: re.Pattern[str], text: str) -> list[str]:
    return [
        match["name"].casefold() if match.lastgroup == "name" else str(match.lastgroup)
        for match in pattern.finditer(text)
    ]


def metric_labels(text: str) -> set[str]:
    return set(_labels(_METRIC, text))


def measurement_label(text: str) -> bool:
    return bool(_OWNER.search(text) or _METRIC.search(text))


def measurements(text: str, numbers: Iterable[tuple[int, int, str, str]]) -> Iterable[Measurement]:
    """Use only explicit labels in the same row. Unlabelled PDF columns stay ambiguous."""
    start = 0
    owner = metric = ""
    for left, right, value, unit in numbers:
        context = text[start:left]
        start = right
        models, metrics = _labels(_OWNER, context), _labels(_METRIC, context)
        if models:
            owner = models[0] if len(set(models)) == 1 else ""
        if metrics:
            metric = metrics[0] if len(set(metrics)) == 1 else ""
        elif models:
            metric = ""
        yield Measurement(value, unit, owner, metric)


class PageMeasurements:
    """Group competing values on a page by unit and any visible model/metric labels."""

    def __init__(self) -> None:
        self.rows: dict[str, set[Measurement]] = defaultdict(set)
        self.overflow: set[str] = set()
        self.columns: list[str] = []

    def add(self, line: str, row: list[Measurement]) -> None:
        if not row:
            # Infer columns only for distinct metric labels on one header line.
            columns = _labels(_METRIC, line)
            self.columns = columns if 1 < len(columns) == len(set(columns)) else []
            return
        if len(row) != len(self.columns) or any(entry.metric for entry in row):
            self.columns = []
        for i, entry in enumerate(row):
            if self.columns:
                entry = entry._replace(metric=self.columns[i])
            if len(self.rows[entry.unit]) >= 512:
                self.overflow.add(entry.unit)
            else:
                self.rows[entry.unit].add(entry)

    def check(self, claim: Measurement) -> str:
        """Return an issue code for a page hit with conflicting or uncertain attribution."""
        if claim.unit in self.overflow:
            return "attribution_unclear"
        rows = self.rows.get(claim.unit, set())
        if not rows:
            return "attribution_unclear"
        visible = [
            row
            for row in rows
            if (not claim.owner or not row.owner or claim.owner == row.owner)
            and (not claim.metric or not row.metric or claim.metric == row.metric)
        ]
        values = {row.value for row in visible}
        if claim.value not in values:
            return "attribution"
        if len(values) > 1 or (claim.owner and not any(row.owner for row in visible)):
            return "attribution_unclear"
        return ""
