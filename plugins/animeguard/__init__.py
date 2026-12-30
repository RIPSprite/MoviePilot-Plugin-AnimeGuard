"""AnimeGuard: Pre-transfer guard, Dry-Run simulator, and safe rollback plugin for MoviePilot V2/V3."""

from __future__ import annotations

import re
import time
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

# V3-first / V2-fallback host imports (optional so pure submodules can be imported standalone)
_HAS_MOVIEPILOT_HOST = True
try:
    from app.plugins import _PluginBase
    from app.schemas.types import ChainEventType

    try:
        from app.sdk.events import eventmanager
    except ImportError:
        from app.core.event import eventmanager  # type: ignore[no-redef]

    try:
        from app.sdk.config import settings
    except ImportError:
        from app.core.config import settings  # type: ignore[no-redef]

    try:
        from app.sdk.logging import logger
    except ImportError:
        from app.log import logger  # type: ignore[no-redef]
except ImportError:
    _HAS_MOVIEPILOT_HOST = False
    _PluginBase = object  # type: ignore[assignment,misc]
    ChainEventType = type("ChainEventType", (), {"TransferIntercept": "transfer.intercept"})  # type: ignore[assignment]

    class _NoopEventManager:
        def register(self, _event_type: Any) -> Any:
            def decorator(fn: Any) -> Any:
                return fn
            return decorator

    eventmanager = _NoopEventManager()  # type: ignore[assignment]
    settings = None  # type: ignore[assignment]
    import logging

    logger = logging.getLogger("animeguard")  # type: ignore[assignment]

from .audit import (
    MAX_DRY_RUN,
    MAX_HISTORY,
    MAX_SNAPSHOTS,
    append_bounded,
    check_and_consume_allow_once,
    compute_safe_rollback,
    make_history_entry,
    make_snapshot,
)
from .config import GuardConfig, parse_seasons_spec, resolve_api_base_url, resolve_ffprobe_path
from .guardlogic import (
    VIDEO,
    dry_run_directory,
    dry_run_file,
    evaluate_transfer,
    extract_tmdb_id,
    peers,
    tag,
)
from .initial import INITIAL
from .opmap import latest_episode, merge, strip_managed_block, summarize_op_diff, validate
from .ui import build_form, build_page


def _resp(success: bool, message: str = "", data: Any = None) -> Dict[str, Any]:
    """Return a MoviePilot V2/V3 compatible API response payload."""
    return {"success": success, "message": message, "data": data}


def _call_local_api(base_url: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    """Call the local MoviePilot management API with proxies and redirects disabled."""
    import requests

    url = base_url.rstrip("/") + "/" + path.lstrip("/")
    api_token = getattr(settings, "API_TOKEN", "")
    with requests.Session() as client:
        client.trust_env = False
        resp = client.request(
            "GET" if body is None else "POST",
            url,
            headers={"X-API-KEY": api_token},
            json=body,
            timeout=(3, 60),
            allow_redirects=False,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not payload.get("success"):
            raise ValueError(payload.get("message") or "接口未成功")
        return payload.get("data")


class AnimeGuard(_PluginBase):
    """Pre-transfer anime library guard with Dry-Run audit dashboard and safe rollback."""

    plugin_name = "番剧整理保护"
    plugin_desc = "写入前检查季集、短篇、降分辨率与同集冲突，提供 Dry-Run 模拟审计面板与识别词快照回滚。"
    plugin_icon = "https://raw.githubusercontent.com/RIPSprite/MoviePilot-Plugin-AnimeGuard/main/icons/animeguard.png"
    plugin_version = "2.0.0"
    plugin_author = "RIPSprite"
    author_url = "https://github.com/RIPSprite"
    plugin_config_prefix = "AnimeGuard_"
    plugin_order = 20
    auth_level = 1

    enabled = False

    def __init__(self) -> None:
        super().__init__()
        self.lock = RLock()
        self.cfg = GuardConfig()
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.seen: Dict[str, float] = {}
        self.history: List[Dict[str, Any]] = []
        self.allow_once: Dict[str, Dict[str, Any]] = {}
        self.dry_run_results: List[Dict[str, Any]] = []
        self.snapshots: List[Dict[str, Any]] = []
        self.reserved: Dict[Tuple[str, Tuple[int, int]], Tuple[Path, float]] = {}
        self.op: Dict[str, List[int]] = {k: list(v) for k, v in INITIAL.items()}

    def _api_base(self) -> str:
        return resolve_api_base_url(self.cfg.api_base_url, getattr(settings, "PORT", 3001))

    def _call(self, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        return _call_local_api(self._api_base(), path, body=body)

    def _save_all_state(self) -> None:
        self.save_data("pending", self.pending)
        self.save_data("seen", self.seen)
        self.save_data("history", self.history)
        self.save_data("allow_once", self.allow_once)
        self.save_data("dry_run_results", self.dry_run_results)
        self.save_data("snapshots", self.snapshots)

    def init_plugin(self, config: Optional[Dict[str, Any]] = None) -> None:
        """Load persisted state and apply normalized configuration."""
        self.enabled = False
        with self.lock:
            self.cfg = GuardConfig.from_dict(config)
            self.pending = dict(self.get_data("pending") or {})
            self.seen = dict(self.get_data("seen") or {})
            self.history = list(self.get_data("history") or [])[:MAX_HISTORY]
            self.allow_once = dict(self.get_data("allow_once") or {})
            self.dry_run_results = list(self.get_data("dry_run_results") or [])[:MAX_DRY_RUN]
            self.snapshots = list(self.get_data("snapshots") or [])[:MAX_SNAPSHOTS]
            self.reserved = {}

            stored_op = self.get_data("op")
            if stored_op:
                try:
                    validate(stored_op)
                    self.op = {k: list(v) for k, v in stored_op.items()}
                except Exception as exc:
                    logger.warning(f"AnimeGuard 已保存航海王映射无效，回退内置初始表：{exc}")
                    self.op = {k: list(v) for k, v in INITIAL.items()}
            else:
                self.op = {k: list(v) for k, v in INITIAL.items()}

            self.enabled = self.cfg.enabled

        for warn in self.cfg.parse_warnings:
            logger.warning(f"AnimeGuard 配置提示：{warn}")

        # Trigger one-shot sandbox Dry-Run if requested from form
        if self.cfg.dry_run_trigger and self.cfg.dry_run_src and self.cfg.dry_run_target:
            try:
                self._run_single_dry_run(
                    src_str=self.cfg.dry_run_src,
                    target_str=self.cfg.dry_run_target,
                    mid=self.cfg.dry_run_tmdb_id,
                    seasons_spec=self.cfg.dry_run_seasons,
                )
            except Exception as exc:
                logger.warning(f"AnimeGuard 沙盒模拟失败：{exc}")
            finally:
                new_cfg = dict(config or {})
                new_cfg["dry_run_trigger"] = False
                self.cfg.dry_run_trigger = False
                try:
                    self.update_config(new_cfg)
                except Exception:
                    pass

        logger.info(
            f"番剧整理保护 v{self.plugin_version} 已加载: "
            f"enabled={self.enabled}, dry_run_only={self.cfg.dry_run_only}, "
            f"auto_correct={self.cfg.auto_correct}, pairs={len(self.cfg.path_pairs)}, "
            f"op_tracker={self.cfg.enable_one_piece_tracker}, ep={latest_episode(self.op)}"
        )

    def get_state(self) -> bool:
        return self.enabled

    def stop_service(self) -> None:
        self.enabled = False

    def get_form(self) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        return build_form()

    def get_page(self) -> List[Dict[str, Any]]:
        with self.lock:
            state = {
                "cfg": self.cfg,
                "pending": dict(self.pending),
                "history": list(self.history),
                "allow_once": dict(self.allow_once),
                "dry_run_results": list(self.dry_run_results),
                "snapshots": list(self.snapshots),
                "op": self.op,
                "ffprobe_bin": resolve_ffprobe_path(self.cfg.ffprobe_path) or "",
            }
        return build_page(state)

    def get_module(self) -> Dict[str, Any]:
        """Align One Piece torrent context before host rule filtering when enabled."""
        return {"filter_torrents": self.adjust}

    def adjust(self, rule_groups: Any, torrent_list: Any, mediainfo: Any = None) -> None:
        if not self.enabled or not self.cfg.enable_one_piece_tracker:
            return None
        if str(getattr(mediainfo, "tmdb_id", "")) != "37854" or getattr(mediainfo, "episode_group", None):
            return None
        if str(getattr(mediainfo, "year", "")) != "1999":
            return None
        current = dict(getattr(mediainfo, "seasons", None) or {})
        if not current:
            return None
        op = self.op
        for i, nums in op.items():
            k = int(i)
            if current.get(k) == list(range(1, len(nums) + 1)):
                current[k] = nums.copy()
        mediainfo.seasons = current

        changed = 0
        for v in torrent_list:
            title = v.title or ""
            if not re.search(r"(?i)^One[ ._-]+Piece[ ._-]+S01[ ._-]+1999[ ._-]", title):
                continue
            text = v.description or ""
            hits = re.findall(r"第\s*(\d{1,4})\s*[集话話]", text)
            if (
                len(hits) != 1
                or not re.search("海贼王|海賊王|航海王|ワンピース", text)
                or re.search(r"剧场版|劇場版|真人版|第\s*\d+\s*[-~至]", text)
            ):
                continue
            n = int(hits[0])
            season = next((int(i) for i, ns in op.items() if n in ns), None)
            if season:
                v.title = re.sub(
                    r"(?i)(?<!\w)S01(?=[ ._-]+1999)",
                    f"S{season:02}E{n}",
                    title,
                    count=1,
                )
                changed += 1
        logger.debug(f"航海王绝对集号核对 {len(torrent_list)} 条，副标题补全 {changed} 条")
        return None

    def get_service(self) -> List[Dict[str, Any]]:
        if not self.enabled:
            return []
        from apscheduler.triggers.cron import CronTrigger

        services: List[Dict[str, Any]] = [
            {
                "id": "AnimeGuardBatch",
                "name": "番剧保护复核",
                "trigger": CronTrigger.from_crontab("*/2 * * * *"),
                "func": self.process,
                "kwargs": {},
            }
        ]
        if self.cfg.enable_one_piece_tracker:
            services.append(
                {
                    "id": "AnimeGuardMap",
                    "name": "航海王分季核对",
                    "trigger": CronTrigger.from_crontab(self.cfg.op_refresh_cron),
                    "func": self.refresh,
                    "kwargs": {},
                }
            )
        return services

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/status",
                "endpoint": self.api_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取 AnimeGuard 状态概览",
                "description": "返回运行模式、待处理队列、模拟记录与快照摘要",
            },
            {
                "path": "/dry_run",
                "endpoint": self.api_dry_run,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "单条整理模拟（Dry-Run）",
                "description": "只读评估指定源/目标路径是否会被拦截或建议修正",
            },
            {
                "path": "/dry_run_scan",
                "endpoint": self.api_dry_run_scan,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "扫描监控目录（Dry-Run）",
                "description": "只读扫描已配置的源目录，预览规则命中情况",
            },
            {
                "path": "/clear_dry_run",
                "endpoint": self.api_clear_dry_run,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "清空 Dry-Run 模拟记录",
                "description": "仅清空模拟表，不影响实时拦截队列",
            },
            {
                "path": "/retry_item",
                "endpoint": self.api_retry_item,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "立即尝试安全纠正单条记录",
                "description": "通过全部预览与历史校验后执行一次自动纠正",
            },
            {
                "path": "/allow_once",
                "endpoint": self.api_allow_once,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "为单条待处理文件授予单次放行",
                "description": "匹配相同路径与 inode 的下一次整理将跳过拦截一次",
            },
            {
                "path": "/dismiss_item",
                "endpoint": self.api_dismiss_item,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "忽略待处理拦截记录",
                "description": "从队列移除并记入审计历史",
            },
            {
                "path": "/clear_history",
                "endpoint": self.api_clear_history,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "清空审计历史",
                "description": "不影响待处理队列与识别词快照",
            },
            {
                "path": "/snapshot_identifiers",
                "endpoint": self.api_snapshot_identifiers,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "备份当前识别词快照",
                "description": "保存当前 CustomIdentifiers 以便安全回滚",
            },
            {
                "path": "/rollback_identifiers",
                "endpoint": self.api_rollback_identifiers,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "按快照安全回滚识别词",
                "description": "外部已变更时仅还原托管段，保留远端更新",
            },
            {
                "path": "/remove_managed_identifiers",
                "endpoint": self.api_remove_managed_identifiers,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "移除托管识别词段",
                "description": "仅删除 AnimeGuard OP begin/end 之间内容并留快照",
            },
            {
                "path": "/refresh_op",
                "endpoint": self.api_refresh_op,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "手动核对航海王分季映射",
                "description": "从本机 TMDB 接口只追加可信的新集号",
            },
        ]

    # ---------- Core Interception & Retry ----------

    def _record_history(
        self,
        src: str,
        target: str,
        mid: str,
        verdict: str,
        reason: str,
        mode: str,
        fix: Optional[Tuple[int, int]] = None,
        status: str = "",
    ) -> None:
        entry = make_history_entry(
            src=src,
            target=target,
            mid=mid,
            verdict=verdict,
            reason=reason,
            mode=mode,
            fix=fix,
            status=status,
        )
        self.history = append_bounded(self.history, entry, MAX_HISTORY)
        self.save_data("history", self.history)

    @eventmanager.register(ChainEventType.TransferIntercept)
    def intercept(self, event: Any) -> None:
        """Intercept local anime transfers before host writes or replaces target files."""
        if not self.enabled:
            return
        data = event.event_data
        if data.cancel or data.target_storage != "local" or data.fileitem.storage != "local":
            return

        src = Path(data.fileitem.path)
        target = Path(data.target_path)
        if src.suffix.lower() not in VIDEO:
            return
        if not self.cfg.matches_paths(src, target):
            return
        if not tag(target):
            return

        mid = extract_tmdb_id(target)
        seasons = {
            int(k): list(v)
            for k, v in (getattr(data.mediainfo, "seasons", None) or {}).items()
            if str(k).isdigit() and int(k) > 0 and isinstance(v, (list, tuple))
        }

        # Check one-shot allow list (matching path and inode)
        try:
            st = src.stat()
            ino = st.st_ino
            file_size = st.st_size
        except OSError:
            st = None
            ino = -1
            file_size = 0

        with self.lock:
            if ino >= 0 and check_and_consume_allow_once(
                self.allow_once, str(src), ino, ttl_seconds=self.cfg.dedup_hours * 3600
            ):
                self.save_data("allow_once", self.allow_once)
                self._record_history(
                    src=str(src),
                    target=str(target),
                    mid=mid,
                    verdict="allow",
                    reason="命中单次放行许可",
                    mode="LIVE",
                    status="allow_once",
                )
                logger.info(f"AnimeGuard 单次放行：{src.name} -> {target.name}")
                return

            decision = evaluate_transfer(
                src=src,
                target=target,
                mid=mid,
                seasons=seasons,
                op=self.op,
                cfg=self.cfg,
                reserved=self.reserved,
                now=time.time(),
                update_reservation=(not self.cfg.dry_run_only),
            )

        if not decision.blocked:
            return

        if self.cfg.dry_run_only:
            dry_verdict = "dry_run_fix" if decision.fix else "dry_run_block"
            with self.lock:
                self._record_history(
                    src=str(src),
                    target=str(target),
                    mid=mid,
                    verdict=dry_verdict,
                    reason=decision.reason,
                    mode="DRY-RUN",
                    fix=decision.fix,
                    status=dry_verdict,
                )
                self.dry_run_results = append_bounded(
                    self.dry_run_results,
                    {
                        "src": str(src),
                        "target": str(target),
                        "mid": mid,
                        "action": decision.action,
                        "reason": decision.reason,
                        "fix": list(decision.fix) if decision.fix else None,
                        "rule": decision.rule,
                    },
                    MAX_DRY_RUN,
                )
                self.save_data("dry_run_results", self.dry_run_results)
            logger.info(f"AnimeGuard [Dry-Run] 将拦截（未取消整理）：{decision.reason} | {src.name} -> {target.name}")
            return

        # Active blocking mode
        data.cancel = True
        data.source = "AnimeGuard"
        data.reason = f"AnimeGuard: {decision.reason}"
        logger.warning(f"{data.reason} {src.name} -> {target.name}")

        event_transfer_type = str(getattr(data, "transfer_type", "") or "").strip().lower()
        with self.lock:
            self._record_history(
                src=str(src),
                target=str(target),
                mid=mid,
                verdict=decision.action,
                reason=decision.reason,
                mode="LIVE",
                fix=decision.fix,
                status=decision.action,
            )
            if str(src) in self.pending:
                return
            self.pending[str(src)] = {
                "reason": decision.reason,
                "fix": list(decision.fix) if (decision.fix and mid and self.cfg.auto_correct) else None,
                "suggested_fix": list(decision.fix) if (decision.fix and mid) else None,
                "mid": mid,
                "t": str(target),
                "transfer_type": event_transfer_type,
                "created": time.time(),
                "size": file_size,
                "ino": ino,
            }
            self.save_data("pending", self.pending)

    def retry(self, p: Path, v: Dict[str, Any], force_manual: bool = False) -> bool:
        """Retry transfer once through strict preview and empty-target safety gates."""
        if not self.enabled and not force_manual:
            return False
        if not force_manual and not self.cfg.auto_correct:
            return False
        mid = str(v.get("mid") or "")
        fix = v.get("fix") or (v.get("suggested_fix") if force_manual else None)
        if not fix or not mid.isdigit():
            return False
        s, e = int(fix[0]), int(fix[1])
        t = Path(v["t"])
        if not self.cfg.matches_paths(p, t, resolve=True):
            return False
        st = p.stat()
        if st.st_size != v.get("size") or st.st_ino != v.get("ino"):
            return False

        hist = self._call("history/transfer?" + urlencode({"status": "false", "title": p.name, "count": 50}))["list"]
        hits = [x for x in hist if x.get("src") and Path(x["src"]) == p]
        if (
            len(hits) != 1
            or hits[0].get("dest")
            or hits[0].get("dest_fileitem")
            or "AnimeGuard:" not in str(hits[0].get("errmsg"))
        ):
            return False

        tx_type = self.cfg.transfer_type or str(v.get("transfer_type") or "") or "link"
        item = {
            "path": p.as_posix(),
            "type": "file",
            "storage": "local",
            "name": p.name,
            "basename": p.stem,
            "extension": p.suffix[1:],
            "size": v["size"],
        }
        req = {
            "fileitem": item,
            "media_source": "themoviedb",
            "media_id": mid,
            "type_name": "电视剧",
            "season": s,
            "episode_detail": str(e),
            "transfer_type": tx_type,
            "target_path": t.parents[2].as_posix(),
            "target_storage": "local",
            "library_type_folder": self.cfg.library_type_folder,
            "library_category_folder": self.cfg.library_category_folder,
            "scrape": self.cfg.scrape_on_retry,
            "skip_success": True,
            "reorganize": False,
            "preview": True,
        }
        if self._call("transfer/manual/history", req)["history_count"]:
            return False
        (preview_item,) = self._call("transfer/manual?background=false", req)["items"]
        if (
            not preview_item["success"]
            or Path(preview_item["source"]) != p
            or (preview_item["season"], preview_item["episode"]) != (s, e)
        ):
            return False
        out = Path(preview_item["target"])
        if (
            out.parent != t.parents[1] / f"Season {s:02}"
            or tag(out) != (s, e)
            or out.exists()
            or peers(out)
        ):
            return False
        if not self.enabled and not force_manual:
            return False
        req["preview"] = False
        self._call("transfer/manual?background=false", req)
        return out.samefile(p)

    def process(self) -> None:
        """Periodically review pending items with deduplicated notifications."""
        if not self.enabled or self.cfg.dry_run_only:
            return
        now = time.time()
        dedup_seconds = self.cfg.dedup_hours * 3600
        with self.lock:
            batch = [
                (k, x)
                for k, x in self.pending.items()
                if now - float(x.get("created", 0)) > self.cfg.retry_delay_seconds
            ][:30]
        if not batch:
            return

        notes: List[str] = []
        for k, v in batch:
            if not self.enabled:
                return
            sig = f"{k}|{v.get('ino')}|{v.get('reason')}"
            with self.lock:
                if self.seen.get(sig, 0) < now - dedup_seconds:
                    self.seen[sig] = now
                    self.save_data("seen", self.seen)
                else:
                    self.pending.pop(k, None)
                    continue
            try:
                ok = bool(v.get("fix")) and self.retry(Path(k), v)
            except Exception as exc:
                logger.warning(f"番剧复核终止 {type(exc).__name__}")
                ok = False
            label = "已纠正 " if ok else "已拦截 "
            notes.append(f"{label}{Path(k).name} · {v.get('reason')}")
            with self.lock:
                if ok:
                    self._record_history(
                        src=k,
                        target=str(v.get("t") or ""),
                        mid=str(v.get("mid") or ""),
                        verdict="corrected",
                        reason=f"自动纠正为 S{int(v['fix'][0]):02}E{int(v['fix'][1]):02}",
                        mode="LIVE",
                        fix=tuple(v["fix"]),
                        status="corrected",
                    )
                self.pending.pop(k, None)

        with self.lock:
            self.seen = {k: val for k, val in self.seen.items() if now - val < dedup_seconds}
            self.save_data("pending", self.pending)
            self.save_data("seen", self.seen)
        if notes:
            self.post_message(title=f"番剧整理保护 · {len(notes)} 项", text="\n".join(notes[:8]))

    # ---------- One Piece Tracker & Identifier Snapshots ----------

    def refresh(self) -> Dict[str, Any]:
        """Append verified new One Piece episodes from local TMDB API and optionally sync identifiers."""
        if not self.cfg.enable_one_piece_tracker:
            return {"updated": False, "summary": "航海王跟踪未启用"}
        try:
            meta = self._call("media/37854?media_source=themoviedb&type_name=tv")
            new_op = {k: list(v) for k, v in self.op.items()}
            for s_info in meta["season_info"]:
                season_num = s_info["season_number"]
                ep_count = s_info["episode_count"]
                if season_num and ep_count and len(new_op.get(str(season_num), [])) != ep_count:
                    eps = sorted(x["episode_number"] for x in self._call(f"tmdb/37854/{season_num}"))
                    prev = new_op.get(str(season_num), [])
                    if eps[: len(prev)] != prev or len(eps) != ep_count:
                        raise ValueError("新增集号与已有映射不连续")
                    new_op[str(season_num)] = eps
            validate(new_op)
            diff_summary = summarize_op_diff(self.op, new_op)
            if new_op != self.op:
                if self.cfg.sync_op_identifiers:
                    words = list(self._call("system/identifiers")["identifiers"])
                    updated_words = merge(words, new_op)
                    snap = make_snapshot(words, updated_words, f"航海王同步：{diff_summary}", source="op_refresh")
                    self._call(
                        "system/identifiers",
                        {"identifiers": updated_words, "expected_identifiers": words},
                    )
                    with self.lock:
                        self.snapshots = append_bounded(self.snapshots, snap, MAX_SNAPSHOTS)
                        self.save_data("snapshots", self.snapshots)
                self.save_data("op", new_op)
                self.op = new_op
                logger.info(f"航海王分季核对已更新：{diff_summary}")
                return {"updated": True, "summary": diff_summary}
            logger.info("航海王分季核对通过，无新增集号")
            return {"updated": False, "summary": f"已最新（至 {latest_episode(self.op)} 集）"}
        except Exception as exc:
            msg = f"番剧保护未更新分季：{type(exc).__name__}"
            logger.warning(msg)
            return {"updated": False, "error": msg}

    # ---------- Internal Dry-Run Helper ----------

    def _run_single_dry_run(
        self,
        src_str: str,
        target_str: str,
        mid: str = "",
        seasons_spec: str = "",
    ) -> Dict[str, Any]:
        seasons = parse_seasons_spec(seasons_spec) if seasons_spec else {}
        item = dry_run_file(
            src=Path(src_str),
            target=Path(target_str),
            mid=mid,
            seasons=seasons,
            op=self.op,
            cfg=self.cfg,
        )
        row = item.to_dict()
        with self.lock:
            self.dry_run_results = append_bounded(self.dry_run_results, row, MAX_DRY_RUN)
            self.save_data("dry_run_results", self.dry_run_results)
        return row

    # ---------- Interactive API Endpoints ----------

    def api_status(self) -> Dict[str, Any]:
        with self.lock:
            return _resp(
                True,
                "ok",
                {
                    "version": self.plugin_version,
                    "enabled": self.enabled,
                    "dry_run_only": self.cfg.dry_run_only,
                    "auto_correct": self.cfg.auto_correct,
                    "pending_count": len(self.pending),
                    "allow_once_count": len(self.allow_once),
                    "history_count": len(self.history),
                    "dry_run_count": len(self.dry_run_results),
                    "snapshot_count": len(self.snapshots),
                    "path_pairs_count": len(self.cfg.path_pairs),
                    "ffprobe_path": resolve_ffprobe_path(self.cfg.ffprobe_path),
                    "one_piece_enabled": self.cfg.enable_one_piece_tracker,
                    "one_piece_latest_ep": latest_episode(self.op),
                },
            )

    def api_dry_run(
        self,
        src: str = "",
        target: str = "",
        mid: str = "",
        seasons: str = "",
    ) -> Dict[str, Any]:
        if not src or not target:
            return _resp(False, "请提供 src 和 target 参数")
        try:
            row = self._run_single_dry_run(src_str=src, target_str=target, mid=mid, seasons_spec=seasons)
            return _resp(True, row["reason"] or "模拟完成", row)
        except Exception as exc:
            return _resp(False, f"模拟失败：{exc}")

    def api_dry_run_scan(self, limit: int = 50) -> Dict[str, Any]:
        if not self.cfg.path_pairs:
            return _resp(False, "尚未配置监控目录映射，请先在设置中填写源目录 => 目标目录")
        items = dry_run_directory(self.cfg, self.op, limit=max(1, min(int(limit), 100)))
        rows = [item.to_dict() for item in items]
        with self.lock:
            merged = rows + self.dry_run_results
            self.dry_run_results = merged[:MAX_DRY_RUN]
            self.save_data("dry_run_results", self.dry_run_results)
        blocked = sum(1 for r in rows if r["action"] != "allow")
        return _resp(True, f"已只读扫描 {len(rows)} 个文件，预计拦截/修正 {blocked} 个", rows)

    def api_clear_dry_run(self) -> Dict[str, Any]:
        with self.lock:
            self.dry_run_results = []
            self.save_data("dry_run_results", self.dry_run_results)
        return _resp(True, "已清空 Dry-Run 模拟记录")

    def api_retry_item(self, key: str = "") -> Dict[str, Any]:
        with self.lock:
            rec = self.pending.get(key)
        if not rec:
            return _resp(False, "未找到对应的待处理记录")
        if not rec.get("fix") and not rec.get("suggested_fix"):
            return _resp(False, "该记录没有可用的自动修正方案，请使用单次放行或手工处理")
        try:
            ok = self.retry(Path(key), rec, force_manual=True)
        except Exception as exc:
            return _resp(False, f"纠正失败：{exc}")
        if not ok:
            return _resp(False, "未通过安全校验（历史冲突、目标已存在或预览不唯一）")
        fix = rec.get("fix") or rec.get("suggested_fix")
        with self.lock:
            self._record_history(
                src=key,
                target=str(rec.get("t") or ""),
                mid=str(rec.get("mid") or ""),
                verdict="corrected",
                reason=f"手动触发纠正为 S{int(fix[0]):02}E{int(fix[1]):02}",
                mode="LIVE",
                fix=tuple(fix),
                status="corrected",
            )
            self.pending.pop(key, None)
            self.save_data("pending", self.pending)
        return _resp(True, "纠正成功")

    def api_allow_once(self, key: str = "") -> Dict[str, Any]:
        with self.lock:
            rec = self.pending.get(key)
            if not rec:
                return _resp(False, "未找到对应的待处理记录")
            self.allow_once[key] = {
                "ino": int(rec.get("ino", -1)),
                "created": time.time(),
                "reason": str(rec.get("reason") or ""),
            }
            self.pending.pop(key, None)
            self._record_history(
                src=key,
                target=str(rec.get("t") or ""),
                mid=str(rec.get("mid") or ""),
                verdict="allow_once",
                reason="用户授予单次放行许可",
                mode="LIVE",
                status="allow_once",
            )
            self.save_data("allow_once", self.allow_once)
            self.save_data("pending", self.pending)
        return _resp(True, "已授予单次放行（下次相同文件整理将跳过拦截一次）")

    def api_dismiss_item(self, key: str = "") -> Dict[str, Any]:
        with self.lock:
            rec = self.pending.pop(key, None)
            if not rec:
                return _resp(False, "未找到对应的待处理记录")
            self._record_history(
                src=key,
                target=str(rec.get("t") or ""),
                mid=str(rec.get("mid") or ""),
                verdict="dismissed",
                reason=f"用户忽略：{rec.get('reason') or ''}",
                mode="LIVE",
                status="dismissed",
            )
            self.save_data("pending", self.pending)
        return _resp(True, "已从队列忽略")

    def api_clear_history(self) -> Dict[str, Any]:
        with self.lock:
            self.history = []
            self.save_data("history", self.history)
        return _resp(True, "已清空审计历史")

    def api_snapshot_identifiers(self) -> Dict[str, Any]:
        try:
            words = list(self._call("system/identifiers")["identifiers"])
            snap = make_snapshot(words, words, "手动备份识别词快照", source="manual")
            with self.lock:
                self.snapshots = append_bounded(self.snapshots, snap, MAX_SNAPSHOTS)
                self.save_data("snapshots", self.snapshots)
            return _resp(True, f"已创建快照 {snap['id']}（{len(words)} 行）", {"id": snap["id"]})
        except Exception as exc:
            return _resp(False, f"备份快照失败：{exc}")

    def api_rollback_identifiers(self, snapshot_id: str = "") -> Dict[str, Any]:
        with self.lock:
            snap = next((s for s in self.snapshots if s.get("id") == snapshot_id), None)
        if not snap:
            return _resp(False, "未找到指定快照")
        try:
            current = list(self._call("system/identifiers")["identifiers"])
            restored, mode, msg = compute_safe_rollback(current, snap)
            if restored != current:
                backup = make_snapshot(current, restored, f"回滚至 {snapshot_id}（{mode}）", source="rollback")
                self._call(
                    "system/identifiers",
                    {"identifiers": restored, "expected_identifiers": current},
                )
                with self.lock:
                    self.snapshots = append_bounded(self.snapshots, backup, MAX_SNAPSHOTS)
                    self.save_data("snapshots", self.snapshots)
            return _resp(True, msg, {"mode": mode})
        except Exception as exc:
            return _resp(False, f"回滚失败：{exc}")

    def api_remove_managed_identifiers(self) -> Dict[str, Any]:
        try:
            current = list(self._call("system/identifiers")["identifiers"])
            cleaned = strip_managed_block(current)
            if cleaned == current:
                return _resp(True, "当前未包含 AnimeGuard 托管识别词段")
            snap = make_snapshot(current, cleaned, "移除 AnimeGuard 托管识别词段", source="strip")
            self._call(
                "system/identifiers",
                {"identifiers": cleaned, "expected_identifiers": current},
            )
            with self.lock:
                self.snapshots = append_bounded(self.snapshots, snap, MAX_SNAPSHOTS)
                self.save_data("snapshots", self.snapshots)
            return _resp(True, f"已移除托管识别词段，保留其余 {len(cleaned)} 行（已留存快照 {snap['id']}）")
        except Exception as exc:
            return _resp(False, f"移除托管段失败：{exc}")

    def api_refresh_op(self) -> Dict[str, Any]:
        result = self.refresh()
        if result.get("error"):
            return _resp(False, result["error"])
        return _resp(True, result.get("summary") or "核对完成", result)
