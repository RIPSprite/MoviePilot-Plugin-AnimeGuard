"""One Piece (TMDB 37854) absolute episode mapping and CustomIdentifiers block helpers."""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

BEGIN = "# AnimeGuard OP begin"
END = "# AnimeGuard OP end"


def validate(mp: Dict[str, List[int]]) -> None:
    """Validate contiguous 1..N absolute numbering and known season boundaries."""
    if not mp:
        raise ValueError("分季资料为空")
    expected_keys = [str(i) for i in range(1, len(mp) + 1)]
    if sorted(mp.keys(), key=lambda x: int(x) if x.isdigit() else 10**9) != expected_keys:
        raise ValueError("分季编号不连续")
    nums = [e for i in range(1, len(mp) + 1) for e in mp[str(i)]]
    if nums != list(range(1, len(nums) + 1)) or len(nums) < 1180:
        raise ValueError("分季资料缺失或边界冲突")
    if mp["22"] != list(range(1089, 1156)) or mp["23"][:25] != list(range(1156, 1181)):
        raise ValueError("分季资料缺失或边界冲突")


def latest_episode(mp: Dict[str, List[int]]) -> int:
    """Return the highest episode number recorded in the mapping."""
    if not mp:
        return 0
    return max((max(v) for v in mp.values() if v), default=0)


def block(
    mp: Dict[str, List[int]],
    extra_identifier_lines: Optional[Sequence[str]] = None,
) -> List[str]:
    """Build managed CustomIdentifiers lines for One Piece animation only."""
    validate(mp)
    title = (
        r"(?i)(?<![a-z0-9])"
        r"(?!.*(?:\b(?:2023|2026)\b.*\b(?:NF|Netflix)\b|真人版|Live[ ._-]?Action))"
        r"(?:one[ ._*-]+piece|海贼王|海賊王|航海王|ワンピース)(?![a-z])"
    )
    gap = r"[ ._-]*"
    prefix = title + gap + r"(?:1999[ ._-]*)?"
    suffix = r"(?!\d|[pPiIxX]\b|[ ._-]+(?:2023|2026)[ ._-]+(?:NF|Netflix)\b)"

    result: List[str] = [BEGIN]
    if extra_identifier_lines:
        for line in extra_identifier_lines:
            cleaned = line.strip()
            if cleaned and cleaned not in (BEGIN, END):
                result.append(cleaned)

    for i in range(len(mp), 0, -1):
        nums = "|".join(map(str, mp[str(i)]))
        lead = r"(?:S0*1[ ._-]*E|EP?\.?|\]\s*\[|\[|第|-\s+)"
        pattern = prefix + lead + r"0*(" + nums + r")" + suffix + r"(?:[ ._-]+1999\b)?"
        result.append(pattern + rf" => 航海王 1999 S{i:02}E\1")

    result.append(prefix + r"S01[ ._-]*E(\d{4,5})(?!\d) => 航海王 1999 E\1")

    for i in range(2, len(mp) + 1):
        nums = "|".join(map(str, range(1, len(mp[str(i)]) + 1)))
        front = (
            rf"(?i:(?:one[ ._-]+piece|航海王|海贼王|海賊王)[ ._-]+1999[ ._-]+S{i:02}E)"
            rf"(?=0*(?:{nums})(?!\d|[-~]))"
        )
        result.append(front + rf" <> (?<!\D)(?!\d) >> EP+{mp[str(i)][0] - 1}")

    result.append(END)
    return result


def find_managed_span(words: Sequence[str]) -> Optional[Tuple[int, int]]:
    """Return ``(start, end_exclusive)`` of the managed block, or None if absent."""
    begin_count = sum(1 for w in words if w == BEGIN)
    end_count = sum(1 for w in words if w == END)
    if begin_count == 0 and end_count == 0:
        return None
    if begin_count != 1 or end_count != 1:
        raise ValueError("托管识别词标记不成对或重复")
    start = list(words).index(BEGIN)
    try:
        end = list(words).index(END, start) + 1
    except ValueError as exc:
        raise ValueError("托管识别词结束标记早于开始标记") from exc
    return start, end


def extract_managed_block(words: Sequence[str]) -> List[str]:
    """Return the currently managed block slice (including BEGIN/END), or empty list."""
    span = find_managed_span(words)
    if span is None:
        return []
    start, end = span
    return list(words[start:end])


def strip_managed_block(words: Sequence[str]) -> List[str]:
    """Remove the managed block while preserving all user and remote rules."""
    span = find_managed_span(words)
    if span is None:
        return list(words)
    start, end = span
    return list(words[:start]) + list(words[end:])


def merge(
    words: Sequence[str],
    mp: Dict[str, List[int]],
    extra_identifier_lines: Optional[Sequence[str]] = None,
) -> List[str]:
    """Insert or update the managed block while preserving user and remote rules.

    If no existing block is present:
      - insert right before the first ``RemoteIdentifiers`` marker if found;
      - otherwise append to the end of ``words``.
    """
    items = list(words)
    managed = block(mp, extra_identifier_lines=extra_identifier_lines)
    span = find_managed_span(items)
    if span is not None:
        start, end = span
        return items[:start] + managed + items[end:]
    remote_idx = next((i for i, w in enumerate(items) if "RemoteIdentifiers" in w), None)
    if remote_idx is not None:
        return items[:remote_idx] + managed + items[remote_idx:]
    return items + managed


def summarize_op_diff(old_mp: Dict[str, List[int]], new_mp: Dict[str, List[int]]) -> str:
    """Return a concise human-readable diff between two One Piece mappings."""
    changes: List[str] = []
    all_keys = sorted(set(old_mp.keys()) | set(new_mp.keys()), key=lambda x: int(x))
    for key in all_keys:
        old_eps = old_mp.get(key, [])
        new_eps = new_mp.get(key, [])
        if old_eps == new_eps:
            continue
        old_last = old_eps[-1] if old_eps else 0
        new_last = new_eps[-1] if new_eps else 0
        delta = len(new_eps) - len(old_eps)
        sign = "+" if delta >= 0 else ""
        if not old_eps:
            changes.append(f"S{int(key):02}: 新增 {new_eps[0]}-{new_last} ({sign}{delta})")
        else:
            changes.append(f"S{int(key):02}: {old_last} -> {new_last} ({sign}{delta})")
    return "；".join(changes) if changes else "无变化"
