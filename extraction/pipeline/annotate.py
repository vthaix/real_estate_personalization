"""Tag extracted values inside the raw text: `[[field = value] matched text]`."""
from __future__ import annotations

from typing import Any


def _show(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def annotate(text: str, evidence: list[dict[str, Any]]) -> str:
    """Wrap each evidence span with its field and value.

    Fields sharing one span share one tag. A span inside another is nested; a span that
    only partly overlaps an open one is left untagged.
    """
    spans: dict[tuple[int, int], list[str]] = {}
    for item in evidence:
        start, end = item.get('start'), item.get('end')
        if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(text):
            continue
        label = f"{item['field']} = {_show(item['value'])}"
        labels = spans.setdefault((start, end), [])
        if label not in labels:
            labels.append(label)
    out: list[str] = []
    position = 0
    open_ends: list[int] = []
    for (start, end), labels in sorted(spans.items(), key=lambda item: (item[0][0], -item[0][1])):
        while open_ends and open_ends[-1] <= start:
            out.append(text[position:open_ends[-1]] + ']')
            position = open_ends.pop()
        if open_ends and end > open_ends[-1]:
            continue
        out.append(text[position:start] + '[[' + '; '.join(labels) + '] ')
        position = start
        open_ends.append(end)
    while open_ends:
        out.append(text[position:open_ends[-1]] + ']')
        position = open_ends.pop()
    out.append(text[position:])
    return ''.join(out)
