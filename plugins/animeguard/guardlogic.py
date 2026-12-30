"""Pure pre-transfer guard logic and read-only Dry-Run simulator."""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .config import GuardConfig, resolve_ffprobe_path

VIDEO = {".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".webm", ".mov", ".m4v"}
TAG = re.compile(r"(?i)S(\d{1,3})E(\d{1,5})(?!\d)")
EXTRA = re.compile(
    r"(?i)(?:^|[\s.\[(_\\/-])"
    r"(?:ova|oad|sp|specials?|ncop|nced|pv|cm|trailer|recap|bonus|shorts?|特典|总集篇|短篇)"
    r"(?:\d{0,3})(?![a-z0-9])"
)
SEASON = re.compile(
    r"(?i)(?<![a-z0-9])"
    r"(?:S(?:eason)?[ ._-]*0*(\d{1,2})(?!\d)|第\s*(\d{1,2})\s*季|(\d{1,2})(?:st|nd|rd|th)[ ._-]+Season)"
)
EP = re.compile(
    r"(?i)(?:S\d{1,3}[ ._-]*E|(?<![A-Za-z])Ep?\.?|\[|第|(?<=\s)-\s+)(\d{1,4})(?:\]|话|集|(?=[ ._-]|$))"
)
TMDB_TAG = re.compile(r"(?i)\{tmdbid[=-](\d+)\}")
PACK_RANGE = re.compile(r"\[\d{1,4}[-~]\d{1,4}\]")
OP_NON_TV = re.compile(
    r"(?i)\b(?:Film|Movie|Stampede|Live.Action)\b|真人版|剧场版|劇場版|"
    r"(?:2023|2026).{0,35}\b(?:NF|Netflix)\b"
)


@dataclass
class Decision:
    """Unified verdict returned by both live interception and Dry-Run simulation."""

    action: str  # "allow" | "block" | "fix_suggested"
    reason: str = ""
    fix: Optional[Tuple[int, int]] = None
    rule: str = ""
    details: Dict[str, object] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return self.action != "allow"

    def to_dict(self) -> Dict[str, object]:
        return {
            "action": self.action,
            "reason": self.reason,
            "fix": list(self.fix) if self.fix else None,
            "rule": self.rule,
            "details": self.details,
        }


@dataclass
class DryRunItem:
    """Single row of a read-only Dry-Run simulation report."""

    src: str
    target: str
    mid: str
    pair: Optional[Tuple[int, int]]
    decision: Decision

    def to_dict(self) -> Dict[str, object]:
        return {
            "src": self.src,
            "target": self.target,
            "mid": self.mid,
            "pair": list(self.pair) if self.pair else None,
            "action": self.decision.action,
            "reason": self.decision.reason,
            "fix": list(self.decision.fix) if self.decision.fix else None,
            "rule": self.decision.rule,
        }


def tag(path: Path) -> Optional[Tuple[int, int]]:
    """Extract ``(season, episode)`` from an ``SxxExx`` filename tag."""
    m = TAG.search(path.name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def extract_tmdb_id(target: Path) -> str:
    """Extract TMDB ID from ``{tmdbid=12345}`` or ``{tmdbid-12345}`` path tags."""
    m = TMDB_TAG.search(str(target))
    return m.group(1) if m else ""


def peers(target: Path) -> List[Path]:
    """Find existing video files in target.parent that map to the same SxxExx."""
    if not target.parent.exists():
        return []
    wanted = tag(target)
    if wanted is None:
        return []
    return [
        p for p in target.parent.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO and tag(p) == wanted
    ]


@lru_cache(maxsize=512)
def _probe_cached(path_str: str, size: int, stamp: int, ffprobe_bin: str) -> Tuple[float, float]:
    cmd = [
        ffprobe_bin,
        "-v", "error",
        "-protocol_whitelist", "file",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration",
        "-of", "json",
        path_str,
    ]
    raw = subprocess.check_output(
        cmd,
        timeout=7,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stderr=subprocess.DEVNULL,
    )
    data = json.loads(raw)
    streams = data.get("streams") or []
    if not streams:
        raise ValueError("ffprobe 未检测到视频流")
    v = streams[0]
    width = int(v.get("width") or 0)
    height = int(v.get("height") or 0)
    duration = float((data.get("format") or {}).get("duration") or 0)
    return max(width / 1920.0, height / 1080.0), duration


def info(path: Path, ffprobe_path: str = "") -> Tuple[float, float]:
    """Return ``(normalized_resolution, duration_seconds)`` for a local video."""
    ffprobe_bin = resolve_ffprobe_path(ffprobe_path)
    if not ffprobe_bin:
        raise RuntimeError("未找到可用的 ffprobe 可执行文件")
    st = path.stat()
    return _probe_cached(str(path), st.st_size, st.st_mtime_ns, ffprobe_bin)


def _safe_samefile(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and a.samefile(b)
    except OSError:
        return False


def compare(
    src: Path,
    old: Path,
    cfg: Optional[GuardConfig] = None,
    read: Optional[Callable[[Path], Tuple[float, float]]] = None,
) -> str:
    """Compare incoming video against existing peer; return block reason or empty string."""
    if _safe_samefile(src, old):
        return ""
    active_cfg = cfg or GuardConfig()
    probe_fn = read or (lambda p: info(p, active_cfg.ffprobe_path))
    a, t = probe_fn(src)
    b, u = probe_fn(old)
    if min(a, b, t, u) <= 0:
        return "无法确认媒体参数"
    if a < b * active_cfg.min_resolution_ratio:
        return "降分辨率"
    if u > active_cfg.min_baseline_duration and (
        t < u * active_cfg.min_duration_ratio or t > u * active_cfg.max_duration_ratio
    ):
        return "同集时长异常"
    return ""


def _extract_season_numbers(text: str) -> set[int]:
    return {int(next(x for x in match if x)) for match in SEASON.findall(text)}


def _is_extra(path_text: str, cfg: GuardConfig) -> bool:
    if EXTRA.search(path_text):
        return True
    return any(pat.search(path_text) for pat in cfg.extra_patterns)


def infer(
    src: Path,
    mid: str,
    pair: Tuple[int, int],
    seasons: Dict[int, List[int]],
    op: Dict[str, List[int]],
    cfg: Optional[GuardConfig] = None,
) -> Tuple[str, Optional[Tuple[int, int]]]:
    """Infer whether target ``(season, episode)`` is safe or should be corrected."""
    active_cfg = cfg or GuardConfig()
    s, e = pair
    path_text = f"{src.parent.name}/{src.stem}"
    if s == 0:
        return "", None
    if _is_extra(path_text, active_cfg):
        return "特典或短篇指向正片", None
    if PACK_RANGE.search(src.name):
        return "合集文件指向单集", None

    # Apply user-configured TitleRules first
    explicit = _extract_season_numbers(src.stem)
    folder = _extract_season_numbers(src.parent.name)
    for rule in active_cfg.title_rules:
        if rule.tmdb_id and rule.tmdb_id != str(mid):
            continue
        if rule.compiled.search(path_text):
            if rule.action == "block":
                return rule.reason or "命中自定义拦截规则", None
            if rule.action == "force_season" and rule.value is not None:
                explicit = {rule.value}

    m = TAG.search(src.stem) or EP.search(src.stem)
    raw = int(m[2] if m.lastindex == 2 else m[1]) if m else e
    if raw in (1999, 1080, 720, 2160) and raw != e and m and m.lastindex != 2:
        raw = e

    # Optional One Piece (TMDB 37854) absolute episode protection
    if active_cfg.enable_one_piece_tracker and str(mid) == "37854":
        if OP_NON_TV.search(src.name):
            return "疑似非动画正片", None
        if s > 1 and 0 < raw <= len(op.get(str(s), [])) and s in explicit and "1999" in path_text:
            raw = op[str(s)][raw - 1]
        match = next(((int(k), raw) for k, v in op.items() if raw in v), None)
        if not match:
            return "未收录的新集号", None
        if explicit - {1, match[0]} or folder - {1, match[0]}:
            return "分季与绝对集号冲突", None
        return ("绝对集号修正", match) if pair != match else ("", None)

    if len(explicit | folder) > 1:
        return "季标记互相矛盾", None
    wanted = next(iter(explicit | folder), s)
    if wanted != s:
        if raw in seasons.get(wanted, []):
            return "明确季号修正", (wanted, raw)
        return "季号无法核实", None

    if not explicit and not folder and s == 1 and len(seasons) > 1 and raw > len(seasons.get(1, [])):
        numbers: List[int] = []
        if src.parent.exists():
            for p in src.parent.iterdir():
                if p.is_file() and p.suffix.lower() in VIDEO and not _is_extra(p.name, active_cfg):
                    a = EP.search(p.stem)
                    if a:
                        numbers.append(int(a[1]))
        total = 0
        cumulative_totals = [
            sum(len(w) for k, w in seasons.items() if k <= b)
            for b in seasons
        ]
        for i, v in sorted(seasons.items()):
            if v != list(range(1, len(v) + 1)):
                break
            if (
                total < raw <= total + len(v)
                and sorted(numbers) == list(range(1, len(numbers) + 1))
                and len(numbers) in cumulative_totals
            ):
                return "连续编号修正", (i, raw - total)
            total += len(v)
        return "连续编号不明确", None

    return "", None


def evaluate_transfer(
    src: Path,
    target: Path,
    mid: str,
    seasons: Dict[int, List[int]],
    op: Dict[str, List[int]],
    cfg: GuardConfig,
    reserved: Optional[Dict[Tuple[str, Tuple[int, int]], Tuple[Path, float]]] = None,
    now: Optional[float] = None,
    read: Optional[Callable[[Path], Tuple[float, float]]] = None,
    update_reservation: bool = False,
) -> Decision:
    """Single source of truth for live interception and Dry-Run simulation."""
    pair = tag(target)
    if pair is None:
        return Decision(action="allow", rule="skip_no_tag", reason="无 SxxExx 标签，跳过")

    clean_seasons = {
        int(k): list(v)
        for k, v in (seasons or {}).items()
        if str(k).isdigit() and int(k) > 0 and isinstance(v, (list, tuple))
    }

    try:
        reason, fix = infer(src, str(mid), pair, clean_seasons, op, cfg=cfg)
        if reason:
            return Decision(
                action="fix_suggested" if fix and mid else "block",
                reason=reason,
                fix=fix if (fix and mid) else None,
                rule="infer",
                details={"pair": list(pair), "mid": str(mid)},
            )

        ts = time.time() if now is None else now
        key = (str(target.parent).casefold(), pair)
        if reserved is not None:
            active_res = {k: x for k, x in reserved.items() if x[1] > ts}
            if update_reservation:
                reserved.clear()
                reserved.update(active_res)
            if key in active_res and active_res[key][0] != src:
                return Decision(
                    action="block",
                    reason="短时间内不同文件指向同一集",
                    rule="concurrent_reserve",
                    details={"pair": list(pair), "existing": str(active_res[key][0])},
                )

        existing_peers = peers(target)
        for old in existing_peers:
            cmp_reason = compare(src, old, cfg=cfg, read=read)
            if cmp_reason:
                return Decision(
                    action="block",
                    reason=cmp_reason,
                    rule="peer_compare",
                    details={"pair": list(pair), "peer": str(old)},
                )

        if reserved is not None and update_reservation:
            reserved[key] = (src, ts + cfg.reserve_seconds)

        return Decision(
            action="allow",
            reason="检查通过",
            rule="ok",
            details={"pair": list(pair), "peers_checked": len(existing_peers)},
        )
    except Exception as exc:
        return Decision(
            action="block",
            reason=f"无法安全核对 {type(exc).__name__}",
            rule="error",
            details={"error": str(exc)},
        )


def dry_run_file(
    src: Path,
    target: Path,
    mid: str,
    seasons: Dict[int, List[int]],
    op: Dict[str, List[int]],
    cfg: GuardConfig,
    read: Optional[Callable[[Path], Tuple[float, float]]] = None,
) -> DryRunItem:
    """Run a read-only simulation on a single (source, target) transfer."""
    resolved_mid = str(mid or extract_tmdb_id(target))
    decision = evaluate_transfer(
        src=src,
        target=target,
        mid=resolved_mid,
        seasons=seasons,
        op=op,
        cfg=cfg,
        reserved=None,
        read=read,
        update_reservation=False,
    )
    return DryRunItem(
        src=str(src),
        target=str(target),
        mid=resolved_mid,
        pair=tag(target),
        decision=decision,
    )


def dry_run_directory(
    cfg: GuardConfig,
    op: Dict[str, List[int]],
    limit: int = 50,
    read: Optional[Callable[[Path], Tuple[float, float]]] = None,
) -> List[DryRunItem]:
    """Scan configured source directories (read-only) and simulate guard checks.

    Matches video files that carry ``SxxExx`` tags against sibling target directories
    to preview extras/pack/One Piece/custom-rule hits without altering disk state.
    """
    results: List[DryRunItem] = []
    if limit <= 0:
        return results

    seen_targets: Dict[Tuple[str, Tuple[int, int]], Path] = {}
    for pair_cfg in cfg.path_pairs:
        src_root = pair_cfg.source_path()
        tgt_root = pair_cfg.target_path()
        if not src_root.exists() or not src_root.is_dir():
            continue
        for candidate in sorted(src_root.rglob("*")):
            if len(results) >= limit:
                return results
            if not candidate.is_file() or candidate.suffix.lower() not in VIDEO:
                continue
            ep_tag = tag(candidate)
            if ep_tag is None:
                continue
            synthetic_target = tgt_root / candidate.parent.name / f"Season {ep_tag[0]:02}" / candidate.name
            mid = extract_tmdb_id(synthetic_target)
            res_map: Dict[Tuple[str, Tuple[int, int]], Tuple[Path, float]] = {
                k: (v, time.time() + 60) for k, v in seen_targets.items()
            }
            decision = evaluate_transfer(
                src=candidate,
                target=synthetic_target,
                mid=mid,
                seasons={},
                op=op,
                cfg=cfg,
                reserved=res_map,
                read=read,
                update_reservation=False,
            )
            seen_targets.setdefault((str(synthetic_target.parent).casefold(), ep_tag), candidate)
            results.append(
                DryRunItem(
                    src=str(candidate),
                    target=str(synthetic_target),
                    mid=mid,
                    pair=ep_tag,
                    decision=decision,
                )
            )
    return results
