"""Pure Python Vuetify JSON builders for MoviePilot V2/V3 forms and audit dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from .config import GuardConfig
from .opmap import latest_episode


def _switch(model: str, label: str, hint: str = "", md: int = 4) -> Dict[str, Any]:
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props["hint"] = hint
        props["persistent-hint"] = True
    return {
        "component": "VCol",
        "props": {"cols": 12, "md": md},
        "content": [{"component": "VSwitch", "props": props}],
    }


def _text_field(
    model: str,
    label: str,
    placeholder: str = "",
    hint: str = "",
    md: int = 6,
    input_type: str = "text",
) -> Dict[str, Any]:
    props: Dict[str, Any] = {"model": model, "label": label, "clearable": True}
    if placeholder:
        props["placeholder"] = placeholder
    if hint:
        props["hint"] = hint
        props["persistent-hint"] = True
    if input_type != "text":
        props["type"] = input_type
    return {
        "component": "VCol",
        "props": {"cols": 12, "md": md},
        "content": [{"component": "VTextField", "props": props}],
    }


def _textarea(
    model: str,
    label: str,
    placeholder: str = "",
    hint: str = "",
    rows: int = 3,
    md: int = 12,
) -> Dict[str, Any]:
    props: Dict[str, Any] = {
        "model": model,
        "label": label,
        "rows": rows,
        "auto-grow": True,
    }
    if placeholder:
        props["placeholder"] = placeholder
    if hint:
        props["hint"] = hint
        props["persistent-hint"] = True
    return {
        "component": "VCol",
        "props": {"cols": 12, "md": md},
        "content": [{"component": "VTextarea", "props": props}],
    }


def _section(title: str, subtitle: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-4"},
        "content": [
            {"component": "VCardTitle", "props": {"class": "text-subtitle-1 font-weight-bold"}, "text": title},
            {"component": "VCardSubtitle", "text": subtitle},
            {"component": "VCardText", "content": rows},
        ],
    }


def build_form() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Build the V2/V3 compatible Vuetify configuration form."""
    form: List[Dict[str, Any]] = [
        {
            "component": "VForm",
            "content": [
                {
                    "component": "VAlert",
                    "props": {
                        "type": "info",
                        "variant": "tonal",
                        "class": "mb-4",
                        "text": (
                            "AnimeGuard 默认启用 Dry-Run 仅审计模式：先记录检查结论而不会实际取消整理。"
                            "确认监控路径与规则无误后，再关闭“仅 Dry-Run 审计模式”进入真实拦截。"
                        ),
                    },
                },
                _section(
                    "核心开关",
                    "控制拦截器与自动纠正行为（安全默认：仅审计、不自动改动媒体库）。",
                    [
                        {
                            "component": "VRow",
                            "content": [
                                _switch("enabled", "启用番剧整理保护", "总开关"),
                                _switch(
                                    "dry_run_only",
                                    "仅 Dry-Run 审计模式",
                                    "开启后只记录拦截建议，不取消整理任务",
                                ),
                                _switch(
                                    "auto_correct",
                                    "预览通过后自动纠正季集",
                                    "仅在真实拦截模式且通过全部安全校验时执行一次",
                                ),
                            ],
                        }
                    ],
                ),
                _section(
                    "监控路径与宿主环境",
                    "不配置监控路径且未开启全局监控时不会拦截任何整理，避免误伤电影或其他库。",
                    [
                        {
                            "component": "VRow",
                            "content": [
                                _textarea(
                                    "path_pairs",
                                    "监控目录映射（每行一条：源目录 => 目标目录）",
                                    "/downloads/anime => /media/anime\n/volume2/downloads/anime => /volume2/media/anime",
                                    "支持多组映射；留空且关闭“监控全部本地整理”时插件处于安全观察状态。",
                                    rows=3,
                                ),
                                _switch(
                                    "guard_all_local",
                                    "监控全部本地整理",
                                    "仅在未填写目录映射时生效",
                                    md=4,
                                ),
                                _text_field(
                                    "transfer_type",
                                    "纠正重试整理方式",
                                    "留空则继承原事件（默认 link）",
                                    "可选：link / copy / move / softlink / reflink",
                                    md=4,
                                ),
                                _text_field(
                                    "ffprobe_path",
                                    "ffprobe 路径（可选）",
                                    "留空自动探测",
                                    "自动查找 PATH 与常见 Linux/macOS/Windows 目录",
                                    md=4,
                                ),
                                _text_field(
                                    "api_base_url",
                                    "本机 API 地址（可选）",
                                    "http://127.0.0.1:3001/api/v1/",
                                    "留空自动使用 127.0.0.1:{PORT}/api/v1/",
                                    md=6,
                                ),
                                _switch("scrape_on_retry", "自动纠正后执行刮削", md=3),
                                _switch("library_type_folder", "目标含类型目录", md=3),
                                _switch("library_category_folder", "目标含二级分类目录", md=3),
                            ],
                        }
                    ],
                ),
                _section(
                    "质量保护阈值",
                    "同集冲突对比策略：默认允许同级与升级洗版，拦截明显降分辨率与时长异常。",
                    [
                        {
                            "component": "VRow",
                            "content": [
                                _text_field("min_resolution_ratio", "最低分辨率比例", "0.85", "低于旧文件该比例拦截", md=4, input_type="number"),
                                _text_field("min_duration_ratio", "最短时长比例", "0.70", "低于旧文件该比例拦截", md=4, input_type="number"),
                                _text_field("max_duration_ratio", "最长时长比例", "1.65", "高于旧文件该比例拦截", md=4, input_type="number"),
                                _text_field("min_baseline_duration", "时长对比门槛（秒）", "600", "旧文件时长超过该值才比较时长", md=4, input_type="number"),
                                _text_field("reserve_seconds", "并发占位保护（秒）", "180", "防止不同文件短时间内指向同一集", md=4, input_type="number"),
                                _text_field("dedup_hours", "通知去重窗口（小时）", "24", "同一文件同一原因去重", md=4, input_type="number"),
                            ],
                        }
                    ],
                ),
                _section(
                    "航海王绝对集号与自定义规则",
                    "长篇特例默认关闭，可按需开启或通过通用规则支持任意番剧。",
                    [
                        {
                            "component": "VRow",
                            "content": [
                                _switch("enable_one_piece_tracker", "启用航海王绝对集号跟踪", "TMDB 37854", md=4),
                                _switch("sync_op_identifiers", "自动同步托管识别词", "写入前自动生成快照", md=4),
                                _text_field("op_refresh_cron", "分季核对 Cron", "47 4,16 * * *", md=4),
                                _textarea(
                                    "extra_patterns",
                                    "额外特典/短篇正则（每行一条）",
                                    "Mini[ ._-]*Anime\nDrama[ ._-]*CD",
                                    "命中后将阻止文件写入正片季目录。",
                                    rows=2,
                                ),
                                _textarea(
                                    "title_rules",
                                    "自定义标题规则（每行一条：TMDB_ID | 正则 | block/force_season | 值 | 说明；或 JSON 数组）",
                                    "45254 | Nyaruko[- .]san[ ._-]+F\\b | block | | 独立篇\n45254 | Nyaruko[- .]san[ ._-]+W\\b | force_season | 2 | 第二季",
                                    "TMDB_ID 填 * 或留空表示对所有番剧生效。",
                                    rows=3,
                                ),
                            ],
                        }
                    ],
                ),
                _section(
                    "快速 Dry-Run 沙盒测试",
                    "保存配置时触发一次只读模拟测试，结果将展示在“详情页 / 审计面板”中，不会触碰磁盘文件。",
                    [
                        {
                            "component": "VRow",
                            "content": [
                                _text_field("dry_run_src", "模拟源文件路径", "/downloads/anime/Show/Show - 01.mkv", md=6),
                                _text_field("dry_run_target", "模拟目标路径", "/media/anime/Show {tmdbid=12345}/Season 01/Show - S01E01.mkv", md=6),
                                _text_field("dry_run_tmdb_id", "TMDB ID（可选）", "留空则从目标路径提取", md=4),
                                _text_field("dry_run_seasons", "季集结构（可选）", "1:12,2:12", md=4),
                                _switch("dry_run_trigger", "保存时执行本次模拟", "执行后自动复位", md=4),
                            ],
                        }
                    ],
                ),
            ],
        }
    ]
    return form, GuardConfig.defaults()


def _metric_card(title: str, value: str, subtitle: str, color: str = "primary") -> Dict[str, Any]:
    return {
        "component": "VCol",
        "props": {"cols": 12, "sm": 6, "md": 3},
        "content": [
            {
                "component": "VCard",
                "props": {"variant": "tonal", "color": color, "class": "h-100"},
                "content": [
                    {"component": "VCardText", "content": [
                        {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": title},
                        {"component": "div", "props": {"class": "text-h6 font-weight-bold mt-1"}, "text": value},
                        {"component": "div", "props": {"class": "text-caption mt-1"}, "text": subtitle},
                    ]}
                ],
            }
        ],
    }


def _action_btn(label: str, api_path: str, params: Dict[str, Any] | None = None, color: str = "primary", variant: str = "tonal", size: str = "small", icon: str = "") -> Dict[str, Any]:
    props: Dict[str, Any] = {
        "color": color,
        "variant": variant,
        "size": size,
        "class": "me-2 mb-1",
    }
    if icon:
        props["prepend-icon"] = icon
    event_cfg: Dict[str, Any] = {"api": f"plugin/AnimeGuard/{api_path}", "method": "get"}
    if params:
        event_cfg["params"] = params
    return {
        "component": "VBtn",
        "props": props,
        "text": label,
        "events": {"click": event_cfg},
    }


def _chip(text: str, color: str = "default") -> Dict[str, Any]:
    return {
        "component": "VChip",
        "props": {"size": "x-small", "color": color, "variant": "flat"},
        "text": text,
    }


def _verdict_chip(action: str) -> Dict[str, Any]:
    mapping = {
        "allow": ("放行", "success"),
        "block": ("拦截", "error"),
        "dry_run_block": ("模拟拦截", "warning"),
        "fix_suggested": ("建议纠正", "info"),
        "dry_run_fix": ("模拟纠正", "info"),
        "corrected": ("已纠正", "success"),
        "allow_once": ("单次放行", "primary"),
        "dismissed": ("已忽略", "secondary"),
    }
    label, color = mapping.get(action, (action, "default"))
    return _chip(label, color)


def _format_fix(fix: Any) -> str:
    if isinstance(fix, (list, tuple)) and len(fix) == 2:
        try:
            return f"S{int(fix[0]):02}E{int(fix[1]):02}"
        except (TypeError, ValueError):
            return str(fix)
    return "-"


def _table_card(title: str, subtitle: str, headers: List[str], rows: List[List[Any]], empty_text: str, header_actions: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    header_row: List[Dict[str, Any]] = [
        {"component": "div", "content": [
            {"component": "div", "props": {"class": "text-subtitle-1 font-weight-bold"}, "text": title},
            {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": subtitle},
        ]}
    ]
    if header_actions:
        header_row.append({"component": "div", "props": {"class": "d-flex flex-wrap align-center"}, "content": header_actions})

    if rows:
        body: Dict[str, Any] = {
            "component": "VTable",
            "props": {"density": "compact", "hover": True},
            "content": [
                {
                    "component": "thead",
                    "content": [{
                        "component": "tr",
                        "content": [{"component": "th", "props": {"class": "text-left"}, "text": h} for h in headers],
                    }],
                },
                {
                    "component": "tbody",
                    "content": [
                        {
                            "component": "tr",
                            "content": [
                                {"component": "td", "content": [cell]} if isinstance(cell, dict)
                                else {"component": "td", "content": cell} if isinstance(cell, list)
                                else {"component": "td", "text": str(cell)}
                                for cell in row
                            ],
                        }
                        for row in rows
                    ],
                },
            ],
        }
    else:
        body = {"component": "div", "props": {"class": "text-body-2 text-medium-emphasis pa-3"}, "text": empty_text}

    return {
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-4"},
        "content": [
            {
                "component": "VCardTitle",
                "props": {"class": "d-flex flex-wrap justify-space-between align-center"},
                "content": header_row,
            },
            {"component": "VCardText", "props": {"class": "pt-0"}, "content": [body]},
        ],
    }


def build_page(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the interactive Vuetify audit, Dry-Run, and rollback dashboard."""
    cfg: GuardConfig = state["cfg"]
    pending: Dict[str, Dict[str, Any]] = state.get("pending") or {}
    history: List[Dict[str, Any]] = state.get("history") or []
    allow_once: Dict[str, Dict[str, Any]] = state.get("allow_once") or {}
    dry_run_results: List[Dict[str, Any]] = state.get("dry_run_results") or []
    snapshots: List[Dict[str, Any]] = state.get("snapshots") or []
    op_map: Dict[str, List[int]] = state.get("op") or {}
    ffprobe_resolved: str = state.get("ffprobe_bin") or ""

    if not cfg.enabled:
        mode_label, mode_color, mode_sub = "未启用", "secondary", "请在配置页开启插件"
    elif cfg.dry_run_only:
        mode_label, mode_color, mode_sub = "Dry-Run 仅审计", "warning", "只记录结论，不取消整理"
    else:
        mode_label, mode_color, mode_sub = "实时拦截", "success", "自动纠正已开启" if cfg.auto_correct else "仅拦截待人工复核"

    corrected_count = sum(1 for h in history if h.get("status") == "corrected")
    op_ep = latest_episode(op_map)
    op_sub = f"已追踪至第 {op_ep} 集" if cfg.enable_one_piece_tracker else "按需开启（TMDB 37854）"
    ffprobe_text = "已就绪" if ffprobe_resolved else "未检测到"

    elements: List[Dict[str, Any]] = [
        {
            "component": "VRow",
            "props": {"class": "mb-2"},
            "content": [
                _metric_card("运行模式", mode_label, mode_sub, mode_color),
                _metric_card("待处理 / 单次放行", f"{len(pending)} / {len(allow_once)}", "拦截队列待人工或自动处理", "info"),
                _metric_card("审计记录 / 已纠正", f"{len(history)} / {corrected_count}", f"监控目录映射：{len(cfg.path_pairs)} 组", "primary"),
                _metric_card("ffprobe / 航海王", ffprobe_text, op_sub, "success" if ffprobe_resolved else "error"),
            ],
        }
    ]

    if cfg.parse_warnings:
        elements.append({
            "component": "VAlert",
            "props": {
                "type": "warning",
                "variant": "tonal",
                "class": "mb-4",
                "text": "配置解析提示：" + "；".join(cfg.parse_warnings[:4]),
            },
        })

    # Quick action toolbar
    toolbar_btns = [
        _action_btn("扫描监控目录 Dry-Run", "dry_run_scan", color="info", icon="mdi-radar"),
        _action_btn("备份识别词快照", "snapshot_identifiers", color="primary", icon="mdi-content-save-outline"),
    ]
    if cfg.enable_one_piece_tracker:
        toolbar_btns.append(_action_btn("核对航海王分季", "refresh_op", color="success", icon="mdi-sync"))
    toolbar_btns.append(_action_btn("清空审计历史", "clear_history", color="secondary", variant="text", icon="mdi-delete-outline"))

    elements.append({
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-4"},
        "content": [
            {"component": "VCardText", "props": {"class": "d-flex flex-wrap align-center py-2"}, "content": toolbar_btns},
        ],
    })

    # Pending queue table
    pending_rows: List[List[Any]] = []
    for key, rec in list(pending.items())[:30]:
        btns: List[Dict[str, Any]] = []
        if rec.get("fix"):
            btns.append(_action_btn("立即纠正", "retry_item", {"key": key}, color="success", variant="flat"))
        btns.append(_action_btn("单次放行", "allow_once", {"key": key}, color="primary"))
        btns.append(_action_btn("忽略", "dismiss_item", {"key": key}, color="secondary", variant="text"))
        pending_rows.append([
            Path(key).name,
            Path(str(rec.get("t") or "")).name,
            rec.get("reason") or "-",
            _format_fix(rec.get("fix")),
            btns,
        ])
    elements.append(
        _table_card(
            "待处理拦截队列",
            "点击“单次放行”后，下一次相同文件（匹配 inode）整理将自动放行一次并失效。",
            ["源文件", "目标文件", "原因", "建议修正", "操作"],
            pending_rows,
            "当前没有待处理的拦截记录。",
        )
    )

    # Dry-Run results table
    dry_rows: List[List[Any]] = []
    for item in dry_run_results[:25]:
        dry_rows.append([
            _verdict_chip(str(item.get("action") or "allow")),
            Path(str(item.get("src") or "")).name,
            Path(str(item.get("target") or "")).name,
            str(item.get("reason") or "-"),
            _format_fix(item.get("fix")),
            str(item.get("rule") or "-"),
        ])
    elements.append(
        _table_card(
            "Dry-Run 模拟审计台",
            "展示沙盒测试或目录只读扫描的模拟结果，不会改动任何文件或历史记录。",
            ["模拟结果", "源文件", "目标文件", "原因", "建议修正", "命中阶段"],
            dry_rows,
            "暂无模拟记录，可在上方点击“扫描监控目录 Dry-Run”或在配置页触发单条沙盒测试。",
            header_actions=[_action_btn("清空模拟记录", "clear_dry_run", color="secondary", variant="text")],
        )
    )

    # Snapshots & rollback table
    snap_rows: List[List[Any]] = []
    for snap in snapshots[:10]:
        sid = str(snap.get("id") or "")
        snap_rows.append([
            str(snap.get("ts") or ""),
            sid,
            str(snap.get("summary") or snap.get("source") or "-"),
            f"{snap.get('before_count', 0)} → {snap.get('after_count', 0)}",
            [_action_btn("回滚到此快照", "rollback_identifiers", {"snapshot_id": sid}, color="warning")],
        ])
    elements.append(
        _table_card(
            "识别词快照与安全回滚",
            "若外部/远端识别词已更新，回滚将自动切换为“仅还原托管段”模式，保留远端更新。",
            ["时间", "快照 ID", "说明", "行数变化", "操作"],
            snap_rows,
            "尚无识别词快照，可点击“备份识别词快照”随时留档。",
            header_actions=[_action_btn("移除托管识别词段", "remove_managed_identifiers", color="error", variant="text")],
        )
    )

    # Recent audit history table
    hist_rows: List[List[Any]] = []
    for entry in history[:30]:
        hist_rows.append([
            str(entry.get("ts") or ""),
            _chip(str(entry.get("mode") or "LIVE"), "warning" if entry.get("mode") == "DRY-RUN" else "primary"),
            _verdict_chip(str(entry.get("status") or entry.get("verdict") or "")),
            Path(str(entry.get("src") or "")).name,
            str(entry.get("reason") or "-"),
            _format_fix(entry.get("fix")),
        ])
    elements.append(
        _table_card(
            "最近审计历史",
            "最多保留最近 100 条实时拦截与 Dry-Run 审计记录。",
            ["时间", "模式", "状态", "源文件", "原因", "建议修正"],
            hist_rows,
            "暂无审计历史。",
        )
    )

    return elements
