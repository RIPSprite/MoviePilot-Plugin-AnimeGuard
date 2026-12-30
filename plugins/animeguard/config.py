"""Typed configuration models and parsers for AnimeGuard."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple


@dataclass(frozen=True)
class PathPair:
    """A source-to-target directory pair watched by AnimeGuard."""

    source: str
    target: str

    def source_path(self) -> Path:
        """Return normalized source directory path."""
        return Path(self.source)

    def target_path(self) -> Path:
        """Return normalized target directory path."""
        return Path(self.target)

    def matches(self, src: Path, target: Path, resolve: bool = False) -> bool:
        """Return True if src is inside source and target is inside target."""
        pair_src = self.source_path()
        pair_tgt = self.target_path()
        if resolve:
            try:
                src = src.resolve()
                target = target.resolve()
                pair_src = pair_src.resolve()
                pair_tgt = pair_tgt.resolve()
            except OSError:
                return False
        return _is_relative_ci(src, pair_src) and _is_relative_ci(target, pair_tgt)


def _is_relative_ci(path: Path, base: Path) -> bool:
    """Check Path.is_relative_to with case-insensitive matching on Windows."""
    try:
        return path.is_relative_to(base)
    except ValueError:
        pass
    if os.name == "nt":
        norm_p = os.path.normcase(os.path.normpath(str(path)))
        norm_b = os.path.normcase(os.path.normpath(str(base)))
        try:
            return Path(norm_p).is_relative_to(Path(norm_b))
        except ValueError:
            return False
    return False


@dataclass(frozen=True)
class TitleRule:
    """Custom title rule scoped by optional TMDB ID.

    Supported actions:
      - ``block``: reject transfer with ``reason``.
      - ``force_season``: enforce season number given by ``value`` (positive int).
    """

    pattern: str
    action: str
    tmdb_id: str = ""
    value: Optional[int] = None
    reason: str = ""
    compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.action not in {"block", "force_season"}:
            raise ValueError(f"Unsupported TitleRule action: {self.action!r}")
        if self.action == "force_season":
            if self.value is None or int(self.value) <= 0:
                raise ValueError("force_season rule requires a positive integer value")
        object.__setattr__(self, "compiled", re.compile(self.pattern, re.IGNORECASE))


@dataclass
class GuardConfig:
    """Normalized runtime configuration for AnimeGuard."""

    enabled: bool = False
    dry_run_only: bool = True
    auto_correct: bool = False
    path_pairs_text: str = ""
    guard_all_local: bool = False
    ffprobe_path: str = ""
    api_base_url: str = ""
    transfer_type: str = ""
    scrape_on_retry: bool = True
    library_type_folder: bool = False
    library_category_folder: bool = False
    min_resolution_ratio: float = 0.85
    min_duration_ratio: float = 0.70
    max_duration_ratio: float = 1.65
    min_baseline_duration: int = 600
    reserve_seconds: int = 180
    retry_delay_seconds: int = 45
    dedup_hours: int = 24
    enable_one_piece_tracker: bool = False
    sync_op_identifiers: bool = False
    op_refresh_cron: str = "47 4,16 * * *"
    extra_patterns_text: str = ""
    title_rules_text: str = ""
    # Sandbox Dry-Run fields from config form
    dry_run_src: str = ""
    dry_run_target: str = ""
    dry_run_tmdb_id: str = ""
    dry_run_seasons: str = ""
    dry_run_trigger: bool = False

    # Parsed fields (populated in __post_init__)
    path_pairs: List[PathPair] = field(default_factory=list, init=False)
    extra_patterns: List[re.Pattern[str]] = field(default_factory=list, init=False)
    title_rules: List[TitleRule] = field(default_factory=list, init=False)
    parse_warnings: List[str] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.path_pairs, pair_warns = parse_path_pairs(self.path_pairs_text)
        self.extra_patterns, extra_warns = parse_extra_patterns(self.extra_patterns_text)
        self.title_rules, rule_warns = parse_title_rules(self.title_rules_text)
        self.parse_warnings = pair_warns + extra_warns + rule_warns

    @classmethod
    def defaults(cls) -> Dict[str, Any]:
        """Return JSON-serializable default config dict for MoviePilot forms."""
        return {
            "enabled": False,
            "dry_run_only": True,
            "auto_correct": False,
            "path_pairs": "",
            "guard_all_local": False,
            "ffprobe_path": "",
            "api_base_url": "",
            "transfer_type": "",
            "scrape_on_retry": True,
            "library_type_folder": False,
            "library_category_folder": False,
            "min_resolution_ratio": 0.85,
            "min_duration_ratio": 0.70,
            "max_duration_ratio": 1.65,
            "min_baseline_duration": 600,
            "reserve_seconds": 180,
            "retry_delay_seconds": 45,
            "dedup_hours": 24,
            "enable_one_piece_tracker": False,
            "sync_op_identifiers": False,
            "op_refresh_cron": "47 4,16 * * *",
            "extra_patterns": "",
            "title_rules": "",
            "dry_run_src": "",
            "dry_run_target": "",
            "dry_run_tmdb_id": "",
            "dry_run_seasons": "",
            "dry_run_trigger": False,
        }

    @classmethod
    def from_dict(cls, raw: Optional[Mapping[str, Any]]) -> "GuardConfig":
        """Build a validated GuardConfig from a MoviePilot config dictionary."""
        data = dict(cls.defaults())
        if raw:
            data.update({k: v for k, v in raw.items() if v is not None})

        # Support legacy v1.1.0 key "correct" if "auto_correct" is absent
        if raw and "auto_correct" not in raw and "correct" in raw:
            data["auto_correct"] = raw["correct"]

        return cls(
            enabled=bool(data["enabled"]),
            dry_run_only=bool(data["dry_run_only"]),
            auto_correct=bool(data["auto_correct"]),
            path_pairs_text=str(data["path_pairs"] or ""),
            guard_all_local=bool(data["guard_all_local"]),
            ffprobe_path=str(data["ffprobe_path"] or "").strip(),
            api_base_url=str(data["api_base_url"] or "").strip(),
            transfer_type=str(data["transfer_type"] or "").strip().lower(),
            scrape_on_retry=bool(data["scrape_on_retry"]),
            library_type_folder=bool(data["library_type_folder"]),
            library_category_folder=bool(data["library_category_folder"]),
            min_resolution_ratio=_clamp_float(data["min_resolution_ratio"], 0.85, 0.1, 1.5),
            min_duration_ratio=_clamp_float(data["min_duration_ratio"], 0.70, 0.1, 1.0),
            max_duration_ratio=_clamp_float(data["max_duration_ratio"], 1.65, 1.0, 5.0),
            min_baseline_duration=_clamp_int(data["min_baseline_duration"], 600, 0, 86400),
            reserve_seconds=_clamp_int(data["reserve_seconds"], 180, 0, 3600),
            retry_delay_seconds=_clamp_int(data["retry_delay_seconds"], 45, 0, 3600),
            dedup_hours=_clamp_int(data["dedup_hours"], 24, 1, 720),
            enable_one_piece_tracker=bool(data["enable_one_piece_tracker"]),
            sync_op_identifiers=bool(data["sync_op_identifiers"]),
            op_refresh_cron=str(data["op_refresh_cron"] or "47 4,16 * * *").strip(),
            extra_patterns_text=str(data["extra_patterns"] or ""),
            title_rules_text=str(data["title_rules"] or ""),
            dry_run_src=str(data["dry_run_src"] or "").strip(),
            dry_run_target=str(data["dry_run_target"] or "").strip(),
            dry_run_tmdb_id=str(data["dry_run_tmdb_id"] or "").strip(),
            dry_run_seasons=str(data["dry_run_seasons"] or "").strip(),
            dry_run_trigger=bool(data["dry_run_trigger"]),
        )

    def matches_paths(self, src: Path, target: Path, resolve: bool = False) -> bool:
        """Return True if (src, target) is in scope according to config."""
        if self.path_pairs:
            return any(pair.matches(src, target, resolve=resolve) for pair in self.path_pairs)
        return self.guard_all_local


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def parse_path_pairs(text: str) -> Tuple[List[PathPair], List[str]]:
    """Parse multi-line ``source => target`` mappings."""
    pairs: List[PathPair] = []
    warnings: List[str] = []
    for idx, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=>" in line:
            left, right = line.split("=>", 1)
        elif "->" in line:
            left, right = line.split("->", 1)
        else:
            warnings.append(f"path_pairs line {idx} ignored (missing '=>'): {line}")
            continue
        src = left.strip()
        tgt = right.strip()
        if not src or not tgt:
            warnings.append(f"path_pairs line {idx} ignored (empty side): {line}")
            continue
        pairs.append(PathPair(source=src, target=tgt))
    return pairs, warnings


def parse_extra_patterns(text: str) -> Tuple[List[re.Pattern[str]], List[str]]:
    """Parse custom extra/special regex lines."""
    patterns: List[re.Pattern[str]] = []
    warnings: List[str] = []
    for idx, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append(re.compile(line, re.IGNORECASE))
        except re.error as exc:
            warnings.append(f"extra_patterns line {idx} invalid regex: {exc}")
    return patterns, warnings


def parse_title_rules(text: str) -> Tuple[List[TitleRule], List[str]]:
    """Parse custom title rules from JSON array or pipe-separated lines.

    Pipe format: ``tmdb_id | regex | action | value | reason``
      - ``tmdb_id`` may be empty or ``*`` to match all shows.
      - ``action`` is ``block`` or ``force_season``.
      - ``value`` is required for ``force_season`` (positive integer).
    """
    content = (text or "").strip()
    if not content:
        return [], []
    rules: List[TitleRule] = []
    warnings: List[str] = []

    if content.startswith("["):
        try:
            items = json.loads(content)
        except json.JSONDecodeError as exc:
            return [], [f"title_rules JSON parse error: {exc}"]
        if not isinstance(items, list):
            return [], ["title_rules JSON must be an array of rule objects"]
        for idx, item in enumerate(items, start=1):
            if not isinstance(item, Mapping):
                warnings.append(f"title_rules[{idx}] ignored (not an object)")
                continue
            try:
                tmdb_raw = str(item.get("tmdb_id") or "").strip()
                action = str(item.get("action") or "").strip().lower()
                pattern = str(item.get("pattern") or "").strip()
                if not pattern:
                    raise ValueError("empty pattern")
                val_raw = item.get("value")
                value = int(val_raw) if val_raw not in (None, "") else None
                reason = str(item.get("reason") or "").strip()
                rules.append(
                    TitleRule(
                        pattern=pattern,
                        action=action,
                        tmdb_id="" if tmdb_raw == "*" else tmdb_raw,
                        value=value,
                        reason=reason,
                    )
                )
            except (ValueError, re.error) as exc:
                warnings.append(f"title_rules[{idx}] invalid: {exc}")
        return rules, warnings

    for idx, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3:
            warnings.append(f"title_rules line {idx} ignored (expected >= 3 fields): {line}")
            continue
        tmdb_raw, pattern, action = parts[0], parts[1], parts[2].lower()
        val_raw = parts[3] if len(parts) >= 4 else ""
        reason = parts[4] if len(parts) >= 5 else ""
        try:
            if not pattern:
                raise ValueError("empty pattern")
            value = int(val_raw) if val_raw else None
            rules.append(
                TitleRule(
                    pattern=pattern,
                    action=action,
                    tmdb_id="" if tmdb_raw == "*" else tmdb_raw,
                    value=value,
                    reason=reason,
                )
            )
        except (ValueError, re.error) as exc:
            warnings.append(f"title_rules line {idx} invalid: {exc}")
    return rules, warnings


def parse_seasons_spec(spec: str) -> Dict[int, List[int]]:
    """Parse a seasons spec from JSON (e.g. ``{"1":[1,2,3]}``) or ``1:12,2:12``."""
    raw = (spec or "").strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        parsed = json.loads(raw)
        result: Dict[int, List[int]] = {}
        for k, v in parsed.items():
            season = int(k)
            if season <= 0:
                continue
            if isinstance(v, (list, tuple)):
                result[season] = [int(x) for x in v]
            elif isinstance(v, int) and v > 0:
                result[season] = list(range(1, v + 1))
        return result
    result = {}
    for token in raw.split(","):
        item = token.strip()
        if not item or ":" not in item:
            continue
        s_str, count_str = item.split(":", 1)
        season = int(s_str.strip())
        ep_spec = count_str.strip()
        if season <= 0:
            continue
        if "-" in ep_spec:
            start_s, end_s = ep_spec.split("-", 1)
            result[season] = list(range(int(start_s), int(end_s) + 1))
        else:
            count = int(ep_spec)
            if count > 0:
                result[season] = list(range(1, count + 1))
    return result


def resolve_ffprobe_path(configured: str = "") -> Optional[str]:
    """Resolve ffprobe executable path across Linux, macOS, and Windows."""
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(configured)
        if found:
            return found
        return None

    found = shutil.which("ffprobe")
    if found:
        return found

    common_paths = [
        "/usr/bin/ffprobe",
        "/usr/local/bin/ffprobe",
        "/opt/homebrew/bin/ffprobe",
        "/usr/lib/jellyfin-ffmpeg/ffprobe",
        r"C:\Program Files\Jellyfin\Server\ffprobe.exe",
        r"C:\ffmpeg\bin\ffprobe.exe",
    ]
    for path_str in common_paths:
        if Path(path_str).is_file():
            return path_str
    return None


def resolve_api_base_url(configured: str = "", default_port: Any = 3001) -> str:
    """Resolve local MoviePilot management API base URL with trailing slash."""
    raw = (configured or "").strip()
    if raw:
        return raw.rstrip("/") + "/"
    try:
        port = int(default_port) if default_port else 3001
    except (TypeError, ValueError):
        port = 3001
    return f"http://127.0.0.1:{port}/api/v1/"
