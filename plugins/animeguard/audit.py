"""Audit history, one-shot allow list, and safe CustomIdentifiers rollback helpers."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .opmap import extract_managed_block, find_managed_span, strip_managed_block

MAX_HISTORY = 100
MAX_SNAPSHOTS = 10
MAX_DRY_RUN = 50


def _now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def make_history_entry(
    src: str,
    target: str,
    mid: str,
    verdict: str,
    reason: str,
    mode: str,
    fix: Optional[Sequence[int]] = None,
    status: str = "",
) -> Dict[str, Any]:
    """Create a normalized audit history entry."""
    return {
        "id": uuid.uuid4().hex[:10],
        "ts": _now_iso(),
        "created": time.time(),
        "src": src,
        "target": target,
        "mid": str(mid or ""),
        "verdict": verdict,
        "reason": reason,
        "mode": mode,  # "LIVE" | "DRY-RUN"
        "fix": list(fix) if fix else None,
        "status": status or verdict,
    }


def append_bounded(items: List[Dict[str, Any]], entry: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    """Prepend newest entry and keep at most ``limit`` records."""
    return ([entry] + list(items))[:limit]


def make_snapshot(
    before_words: Sequence[str],
    after_words: Sequence[str],
    summary: str,
    source: str = "manual",
) -> Dict[str, Any]:
    """Capture a reversible CustomIdentifiers snapshot."""
    before_list = list(before_words)
    after_list = list(after_words)
    try:
        managed_before = extract_managed_block(before_list)
    except ValueError:
        managed_before = []
    return {
        "id": uuid.uuid4().hex[:8],
        "ts": _now_iso(),
        "created": time.time(),
        "source": source,
        "summary": summary,
        "before_count": len(before_list),
        "after_count": len(after_list),
        "before": before_list,
        "after": after_list,
        "managed_before": managed_before,
    }


def compute_safe_rollback(
    current_words: Sequence[str],
    snapshot: Dict[str, Any],
) -> Tuple[List[str], str, str]:
    """Compute a safe rollback of CustomIdentifiers against a snapshot.

    Returns ``(new_words, mode, message)`` where ``mode`` is:
      - ``"exact"``: current identifiers match ``snapshot["after"]`` exactly; full restore.
      - ``"managed_only"``: remote/user identifiers changed since snapshot; only the
        managed ``BEGIN..END`` block is restored (or stripped if absent before), preserving
        all external changes.
    """
    current = list(current_words)
    after = list(snapshot.get("after") or [])
    before = list(snapshot.get("before") or [])
    managed_before = list(snapshot.get("managed_before") or [])

    if current == after:
        return before, "exact", f"已按快照 {snapshot.get('id')} 完整回滚（{len(before)} 行）"

    span = find_managed_span(current)
    if span is not None:
        start, end = span
        restored = current[:start] + managed_before + current[end:]
        action = "还原托管段" if managed_before else "移除托管段"
        return restored, "managed_only", f"检测到外部识别词已变动，仅{action}并保留外部更新"

    if managed_before:
        remote_idx = next((i for i, w in enumerate(current) if "RemoteIdentifiers" in w), None)
        if remote_idx is not None:
            restored = current[:remote_idx] + managed_before + current[remote_idx:]
        else:
            restored = current + managed_before
        return restored, "managed_only", "检测到外部识别词已变动，已重新插入快照中的托管段"

    return strip_managed_block(current), "managed_only", "当前无托管段且外部规则已变动，保持现值"


def check_and_consume_allow_once(
    allow_once: Dict[str, Dict[str, Any]],
    path_str: str,
    ino: int,
    now: Optional[float] = None,
    ttl_seconds: int = 86400,
) -> bool:
    """Return True and consume entry if a matching non-expired one-shot allow exists."""
    ts = time.time() if now is None else now
    # Prune expired entries first
    expired = [k for k, v in allow_once.items() if ts - float(v.get("created", 0)) > ttl_seconds]
    for k in expired:
        allow_once.pop(k, None)

    entry = allow_once.get(path_str)
    if not entry:
        return False
    if int(entry.get("ino", -1)) != int(ino):
        return False
    allow_once.pop(path_str, None)
    return True
