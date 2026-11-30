"""版面还原：把散落的文本框聚成行，并修正数字上下文里的形近字。

OCR 引擎返回的是「一堆框」，不是「行」。人读版面靠的是同一水平线上的
分组关系，所以这里按 y 中心做聚类，再按 x 排序，还原阅读顺序。
"""
from __future__ import annotations

import re

# 只在 IP / 编号这种「本该全是数字」的位置纠正形近字。
# 全局替换 O→0 会把 "Oracle"、"iOS" 一起毁掉，所以必须限定上下文。
IP_RE = re.compile(r"\b(\d{1,3})[.,](\d{1,3})[.,](\d{1,3})[.,]([0-9OoIlSs]{1,3})\b")
MASK = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "s": "5"})

ROW_TOL_RATIO = 0.6
ROW_TOL_MIN_PX = 6


def fix_numeric_segments(text: str) -> tuple[str, bool]:
    """修正 IP / 编号里的形近字。返回 (新文本, 是否改动)。"""
    changed = False

    def repl(m: re.Match[str]) -> str:
        nonlocal changed
        tail = m.group(4)
        fixed = tail.translate(MASK)
        if fixed != tail:
            changed = True
        return f"{m.group(1)}.{m.group(2)}.{m.group(3)}.{fixed}"

    return IP_RE.sub(repl, text), changed


def cluster_rows(boxes: list[dict]) -> list[list[dict]]:
    """按 y 中心把文本框聚成行。

    容差取「中位字高 * 0.6」与 6px 的较大值：字号混杂的长截图里，
    固定像素容差会把小字行粘在一起，纯比例容差又会把大字行拆开。
    """
    if not boxes:
        return []
    heights = sorted(b["h"] for b in boxes)
    med = heights[len(heights) // 2] or 10
    tol = max(ROW_TOL_RATIO * med, ROW_TOL_MIN_PX)

    rows: list[list[dict]] = []
    for b in sorted(boxes, key=lambda d: d["cy"]):
        if rows and abs(b["cy"] - rows[-1][0]["cy"]) < tol:
            rows[-1].append(b)
        else:
            rows.append([b])
    for r in rows:
        r.sort(key=lambda d: d["x"])
    return rows
