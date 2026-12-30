<p align="center">
  <img src="icons/animeguard.png" width="112" alt="AnimeGuard" />
</p>

<h1 align="center">AnimeGuard（番剧整理保护）</h1>

<p align="center">
  <a href="https://github.com/RIPSprite/MoviePilot-Plugin-AnimeGuard/releases/tag/v2.0.0"><img src="https://img.shields.io/badge/release-v2.0.0-38bdf8?style=flat-square" alt="Release v2.0.0" /></a>
  <img src="https://img.shields.io/badge/MoviePilot-V2%20%2F%20V3-6366f1?style=flat-square" alt="MoviePilot V2/V3" />
  <a href="https://github.com/RIPSprite/MoviePilot-Plugin-AnimeGuard/actions/workflows/test.yml"><img src="https://github.com/RIPSprite/MoviePilot-Plugin-AnimeGuard/actions/workflows/test.yml/badge.svg" alt="Tests" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square" alt="MIT License" /></a>
</p>

面向 **MoviePilot V2 / V3** 的开源番剧写入前保护插件。

在宿主真正创建硬链接、移动文件或覆盖旧版本之前，AnimeGuard 会同步拦截 `TransferIntercept` 事件，检查季集错位、特典/短篇混入正片、合集误指单集、降分辨率、异常时长与短时间同集并发冲突；并提供 **纯 Python Vuetify 审计面板**（零前端构建）、**Dry-Run 模拟沙盒**、**单次放行** 与 **识别词快照安全回滚**。

---

## 核心特性

- **安全默认（Dry-Run 优先）**：新安装默认开启「仅 Dry-Run 审计模式」，只记录检查结论而不会实际取消整理；确认规则与路径无误后即可切换为真实拦截。
- **跨平台零硬编码**：支持配置多组 `源目录 => 目标目录` 映射（兼容 Linux / macOS / Windows），自动探测 `ffprobe` 与本地 API 端口，避免误伤电影或其他媒体库。
- **纯 Python Vuetify 交互面板（V2/V3 通用）**：
  - 顶栏运行模式、队列计数、审计统计与 `ffprobe` / 航海王状态卡片
  - **待处理拦截队列**：支持一键 `立即纠正`、`单次放行`（按路径 + inode 绑定，下次整理自动消费失效）、`忽略`
  - **Dry-Run 模拟审计台**：支持配置页单条沙盒模拟 + 监控目录只读批量扫描
  - **识别词快照与安全回滚**：若外部/远端识别词已更新，自动切换为「仅还原托管段」模式，保留远端规则更新
  - **最近审计历史**：保留最近 100 条 `LIVE` / `DRY-RUN` 决策记录
- **通用规则引擎**：
  - 支持自定义额外特典/短篇正则（`extra_patterns`）
  - 支持按 `TMDB_ID` 作用域配置拦截或强制修正季号（`title_rules`，支持行格式与 JSON 数组）
  - 长篇绝对集号跟踪（航海王 `TMDB 37854`）默认关闭，可按需开启，不再硬编码特定番剧规则
- **严格安全重试**：自动/手动纠正前必须同时满足：文件 `size + inode` 未变化、失败记录唯一且无目标文件、成功历史为空、预览结果唯一、目标季目录不存在同集冲突、写入后 `samefile` 校验通过。
- **完整单元测试**：基于 Python 标准库 `unittest`，零额外依赖即可跑通 28 项测试并接入 GitHub Actions CI。

---

## 工作流程

```mermaid
flowchart TD
    A["TransferIntercept 事件"] --> B{"启用且匹配监控目录 / SxxExx？"}
    B -- "否" --> Z["放行给宿主"]
    B -- "是" --> C{"命中单次放行 (path + inode)？"}
    C -- "是" --> C1["消费许可并记入审计历史"] --> Z
    C -- "否" --> D["evaluate_transfer()"]
    D --> D1["特典/短篇 · 合集 · 自定义规则 · 绝对集号 · 连续编号"]
    D1 --> D2["短时并发占位 · 同集 peers 分辨率/时长对比"]
    D2 --> E{"判定结果"}
    E -- "allow" --> Z
    E -- "block / fix_suggested" --> F{"Dry-Run 仅审计模式？"}
    F -- "是" --> F1["仅记录模拟结果，不取消整理"] --> Z
    F -- "否" --> G["data.cancel = True · 加入待处理队列"]
    G --> H{"自动纠正 / 人工操作"}
    H -- "立即纠正 (严格预览校验)" --> I["安全重试并记入审计历史"]
    H -- "单次放行" --> J["下次匹配 inode 放行一次"]
    H -- "忽略" --> K["移出队列并留痕"]
```

---

## 安装方式

### 方式一：第三方插件市场（推荐，即添即用）

1. 在 MoviePilot 后台 **插件 → 插件市场 → 插件仓库配置**（或 `app.env` 的 `PLUGIN_MARKET`）中添加：

   ```text
   https://github.com/RIPSprite/MoviePilot-Plugin-AnimeGuard/
   ```

   （仓库采用跨版本共享结构：`package.json` 声明 `v2: true, v3: true`，搭配 `icons/animeguard.png` 与 `plugins/animeguard/`，V2 与 V3 均可直接识别并拉取。）
2. 在插件市场搜索 **「番剧整理保护」** 并安装。
3. 本插件兼容 MoviePilot **V2** 与 **V3**，优先使用 `app.sdk.*` 导入，缺失时自动回退至 `app.core.*` / `app.log`。

### 方式二：手动放入本地插件目录

将 `plugins/animeguard/` 复制到 MoviePilot 插件目录（或将整个仓库放入本地插件仓库目录），在后台重载插件即可。

---

## 配置说明

### 核心开关

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 插件总开关 |
| `dry_run_only` | `true` | 开启后仅记录模拟结论，不实际取消整理 |
| `auto_correct` | `false` | 仅在真实拦截模式下生效，预览校验通过后自动纠正一次 |

### 监控路径与环境

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `path_pairs` | 空 | 每行一条：`源目录 => 目标目录`（也支持 `->`），例如 `/downloads/anime => /media/anime` |
| `guard_all_local` | `false` | 未填写 `path_pairs` 时是否监控全部本地整理 |
| `transfer_type` | 空 | 自动纠正使用的整理方式，留空继承原事件（默认 `link`） |
| `ffprobe_path` | 空 | 留空自动探测 `PATH` 及常见 Linux / macOS / Windows 安装路径 |
| `api_base_url` | 空 | 留空自动使用 `http://127.0.0.1:{PORT}/api/v1/` |
| `scrape_on_retry` | `true` | 纠正完成后是否触发刮削 |
| `library_type_folder` | `false` | 目标库是否启用类型目录 |
| `library_category_folder` | `false` | 目标库是否启用二级分类目录 |

### 质量保护阈值

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `min_resolution_ratio` | `0.85` | 新文件相对旧文件的最低分辨率比例 |
| `min_duration_ratio` | `0.70` | 新文件相对旧文件的最短时长比例 |
| `max_duration_ratio` | `1.65` | 新文件相对旧文件的最长时长比例 |
| `min_baseline_duration` | `600` | 旧文件时长超过该秒数时才执行时长异常对比 |
| `reserve_seconds` | `180` | 短时间不同文件指向同一集的并发占位窗口 |
| `dedup_hours` | `24` | 通知与单次放行默认有效窗口（小时） |

### 自定义规则示例

**额外特典/短篇正则（`extra_patterns`，每行一条）：**

```text
Mini[ ._-]*Anime
Drama[ ._-]*CD
Haiyoru[!！. ]+Nyaruani
```

**自定义标题规则（`title_rules`，行格式或 JSON 数组）：**

```text
# 格式：TMDB_ID | 正则 | block 或 force_season | 季号值(可选) | 说明
45254 | Nyaruko[- .]san[ ._-]+F\b | block | | 独立篇，避免混入正片
45254 | Nyaruko[- .]san[ ._-]+W\b | force_season | 2 | 明确归入第二季
* | Director[ ._-]*Cut | block | | 拦截导演剪辑版
```

等价 JSON 数组格式：

```json
[
  {
    "tmdb_id": "45254",
    "pattern": "Nyaruko[- .]san[ ._-]+W\\b",
    "action": "force_season",
    "value": 2,
    "reason": "第二季"
  }
]
```

**航海王绝对集号跟踪（可选）：**

- 打开 `enable_one_piece_tracker` 启用 TMDB `37854` 的绝对集号映射与过滤上下文校准（内置已校验至 S23 / 1180 集）。
- 打开 `sync_op_identifiers` 后，每天按 `op_refresh_cron`（默认 `47 4,16 * * *`）核对新增集号，并在写入前自动保存 `CustomIdentifiers` 快照。

---

## API 端点（`auth: bear`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/status` | 状态概览与统计 |
| `GET`/`POST` | `/dry_run` | 单条路径只读模拟（参数：`src`、`target`、`mid`、`seasons`） |
| `GET` | `/dry_run_scan` | 只读扫描已配置的监控源目录（参数：`limit`） |
| `GET` | `/clear_dry_run` | 清空模拟记录 |
| `GET` | `/retry_item` | 安全重试单条待处理记录（参数：`key`） |
| `GET` | `/allow_once` | 授予单次放行许可（参数：`key`） |
| `GET` | `/dismiss_item` | 忽略待处理记录（参数：`key`） |
| `GET` | `/clear_history` | 清空审计历史 |
| `GET` | `/snapshot_identifiers` | 手动备份当前识别词快照 |
| `GET` | `/rollback_identifiers` | 按快照安全回滚（参数：`snapshot_id`） |
| `GET` | `/remove_managed_identifiers` | 仅移除托管识别词段并自动留快照 |
| `GET` | `/refresh_op` | 手动触发一次航海王分季核对 |

---

## 本地开发与测试

```bash
python -m compileall -q plugins tests
python -m unittest discover -s tests -v
```

更详细的部署、v1.1.0 升级映射与回滚说明见 [docs/DEPLOYMENT_AND_ROLLBACK.md](docs/DEPLOYMENT_AND_ROLLBACK.md)。

## 开源协议

[MIT License](LICENSE)
