# Codex Context Lite 本地插件

**1.0.0** 新增 **冷启动税与 MCP Server 归因**（识别未调用的重型 MCP schema）、**推理占比与思考深度分析**（`reasoning_output_tokens / output_tokens` + `effort`）、**沙箱/审批摩擦度与省钱提速建议清单**、**跨会话 `MCP & Skills` 排行榜**、**离线 HTML 自动内嵌子代理编队**、**质量门禁 CLI `check`**、**`update --sync-codex` 一键同步 Codex 插件缓存**、**动态双语 i18n**、`ignore_workspaces` 过滤与项目参考费用，以及 GitHub Pages 在线 Demo 自动部署。[使用说明](README.md#100-的-codex-深度洞察与工程闭环)

**0.9.0** 新增 **中/英文双语切换（`l`）**、**参考费用 / 缓存省钱 / 预算守护与 5h 滚动燃尽率**（`~/.codex-context-lite.json`）、**纯本地会话星标/标签/批注**（`~/.codex-context-notes.json`）、**跨会话用户提问检索**、**A/B 胜出徽章与一键复制 Markdown**、**轮次步骤甘特瀑布流**、**文件活动双栏检查器与宽屏拖拽分栏**及零安装合成 Demo。[使用说明](README.md#090-的全量能力对齐双语费用燃尽率批注瀑布流与文件检查器)

**0.8.0** 新增 **Codex 子代理编队视图（Fleet）**（按 `parent_thread_id` / `source.subagent` 展示主线程与子代理树并支持一键切入下钻与返回主线程）、**8 个操作符级 CLI 子命令**（`status` / `statusline` / `doctor` / `watch` / `search` / `fleet` / `compare` / `update`）以及原生面板 **主动异常提醒引擎（`🔔`）**（4 项自定义阈值 + 3 分钟冷却 + 可选 Web Audio 提示音）。[使用说明](README.md#080-的子代理编队操作符-cli-与主动提醒)

**0.7.0** 在概览新增默认折叠的「会话体检」与定制 `/compact` 建议，升级 `⌘K` 命令面板与全套快捷键，新增时间线十字准星 HUD、Unified Diff 补丁着色、缓存命中变化可读标签、脱敏 Markdown 复盘导出，并在原生面板顶栏版本号处内置**可控在线更新**（默认零后台联网、GitHub 白名单 + 双重 SHA-256 + 自动回滚）。[使用说明](README.md#070-的体检处方与交互升级)

**0.6.8** 可在单会话面板顶部点击「查找 / 跳转」，直接输入请求号、日志行或请求范围。时间线支持四轨耗时、缓存命中变化和单份工具输出摘要试算。左栏「会话汇总」的同任务 A/B 对照可分别选择两个阶段和各自的验收记录。[使用说明](README.md#068-的阶段诊断)

0.6.7 在 **时间线** 增加「选区分析」和「目标窗口容量试算」，在 **概览** 增加可回到原始记录的「诊断线索」。侧栏 **会话汇总 → 同任务 A/B 对照** 可以手动选两个会话核对测试结果。四个入口也可在对应的离线 HTML 中使用。[读数和覆盖范围](README.md#067-的四个诊断入口)

0.6.6 支持在 **时间线或浏览器 → 导出脱敏片段** 保存选中的请求与对照读数。双击导出的 HTML 即可定位到原选点，模型以片段内代号显示。宿主支持文件下载时可点「保存 HTML」，也可用「复制 HTML」把片段存为本地文件。[MCP Apps 文件下载接口](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#downloadfile)

插件提供 **Codex 左栏的会话汇总入口、原生 Context 面板、本地 stdio MCP 和离线报告 Skill**。实时流先加载状态和最近 40 项，进入时间线后读取请求，进入浏览器后读取上下文条目。单会话面板在运行中每 1.5 秒检查本机 rollout。所有轮次结束且末行完整后，每 12 秒检查一次。「刷新」旁显示当前面板实际加载的版本。

在左栏打开 **会话汇总**，将会话列表排序切到 **最高窗口占用**。点百分比可定位该请求，看到当时的模型、输入量、窗口和分类估算。点同一行的 **最近压缩** 可直接打开所选日期内最后一次压缩的前后对比。返回汇总会保留项目、日期和排序，并恢复到刚点击的按钮。

点 **本轮失败** 可直接查看运行中各轮最近的工具错误，点 **累计** 可查看整个会话。结束后显示最近一轮。实时流列出可用的命令名或文件名、退出码和错误首行，支持搜索命令、预览和 `#行号`。

轮次运行时，第二张卡显示「静默时长」，从日志中最近活动的时间开始按秒计算。读到新活动会重置计时，结束或中止后会显示对应时间。暂停更新时，计时一并暂停。

单会话顶部有五个并列页签，依次为「实时流」「概览」「时间线」「浏览器」「事件」。点请求柱会切到「浏览器」并定位该请求。

在 **时间线** 选择 **轮内最大增长**。面板会定位到同轮的两次计量，显示实测输入差值，并按可见文本大小排列新增和移除的条目。展开条目可按需读取原文。实时刷新保留这组请求、筛选条件和展开状态。分类标为 `≈ estimate`。原生面板和离线 HTML 使用同一个渲染器。[dsh-context 布局参考](https://github.com/bowenliang123/dsh-context/blob/main/README.md)

点 **时间线** 上的红色 **C**，或 **事件** 中压缩行的 **对比**，可查看前后两次普通请求的输入、模型和窗口。切换「保留」「移除」「压缩时新增」「随后写入」可核对可见条目，展开后可按需读取原文。摘要只有密文时显示提示。下一次计量尚未落盘时显示「等待下一次计量」，实时刷新会补齐。连续压缩共用一组计量，可逐次切换查看各自的内容变化。

**面板入口**

| 想查看的内容 | 操作 |
| --- | --- |
| 哪些失败后来成功、哪些仍无重试 | 在 **实时流 → 失败 → 后续执行** 筛选，点卡片的「查看记录」。点「首次成功」或某次执行的行号可读退出码与结果。 |
| 哪一条工具输出值得先缩短 | 在 **概览 → 工具输出驻留排行** 点首次或末次请求，浏览器会展开那一份输出，并列出日志记录的原调用。点「返回驻留排行」回到同一行。 |
| 打开面板后又出现了哪些工具错误 | 点 **本次打开后新增**，在最新报错上点程序名或文件路径查看同一会话的历史。 |
| 一个文件在哪些轮次被读取或修改 | 在 **实时流 → 命令与文件历史** 选「文件」。点击路径可查看日志记录的操作、补丁预览与结果。 |
| 某个程序在哪些会话执行过 | 在 **会话汇总 → 工具排行 → 展开程序明细** 点程序名，再点会话。 |
| 两次请求之间的缓存变化 | 在 **时间线 → 请求缓存诊断** 选请求号，再点 **对比上次请求**。读两端的输入、缓存命中率和最大的三项可见变化。 |
| 慢轮次中某次工具调用的命令和错误 | 在 **概览 → 时间统计 → 查看慢轮次** 点工具名。点 **返回慢轮次** 回到相同位置。 |
| 项目在前后两周的用量变化 | 在 **会话汇总** 选项目，展开 **两周对比**。可查看普通请求、每请求未缓存输入、正文输出速度和变化最大的会话。 |
| 回复每秒输出多少 Token | 看单会话顶部的 **输出速度**。一条可测速的模型消息结束后更新，实时流保留各条消息的速度。**概览 → 时间统计** 和 **会话汇总 → 模型用量** 分别显示会话均速和按模型均速。均速用正文 Token 总数除以各条计量耗时之和。 |
| 压缩后经过多少次请求回到 80% | 在红色 **C** 的对比中看「压缩后走势」。点起点、终点或「对比这段工具输出」。同一段只比较模型和窗口都一致的普通请求。 |
| 运行中的轮次正在等哪些工具 | 打开 **实时流**，在「正在等什么」查看每项调用的等待时长、开始行与可见命令。返回后的调用会各自移出。 |
| 哪些输出占用当前窗口 | 点 **概览 → 当前上下文 → 工具结果**。在「大条目 · 合并同文」展开条目，可逐份查看全文相同的输出和对应原调用。条目的 token 数使用 `≈ estimate`。 |
| 切换模型后的分项用量 | 从左侧 **会话汇总 → 模型用量** 查看普通请求、未缓存输入、输出与最高占用，点模型看各会话的贡献。项目与计量日期筛选同时生效。 |

## 构建与安装

macOS：

```sh
python3 scripts/build_plugin.py --platform macos
```

Windows（PowerShell / cmd）：

```powershell
py -3 scripts/build_plugin.py --platform windows
```

默认输出 `dist/codex-context-lite-marketplace/`，以及对应平台的 ZIP：

- `codex-context-lite-plugin-1.0.0-macos.zip` 使用 `python3 -B`。
- `codex-context-lite-plugin-1.0.0-windows.zip` 使用 `py -3 -B`，需要已安装 Python 3.9+ 和 Python Launcher。

也可以通过 `--release` 一次性产出双平台 ZIP、跨平台热更新包（`codex-context-lite-bundle.json.gz`）和 `manifest.json`（推送 `v*` 标签时由 `.github/workflows/release.yml` 自动构建并发布到 GitHub Releases）：

```sh
python3 scripts/build_plugin.py --release
```

### 在线检查与热更新

- **面板内更新**：在 Codex 面板顶栏点击版本号（例如 `v0.7.0`）打开更新窗口，点击「检查更新」与「一键更新」，完成后重启 Codex 即可生效。
- **CLI 更新**：`python3 codex_context_lite.py update --check` / `python3 codex_context_lite.py update`（支持 `--dry-run` 与 `--json`）；加 `--sync-codex` 可下载 SHA-256 校验后的平台插件包并自动执行 `codex plugin marketplace add` / `codex plugin add` 同步更新 Codex 插件缓存。
- **单行安装（自动校验 SHA-256）**：
  - macOS / Linux：`curl -fsSL https://raw.githubusercontent.com/moxi9997/codex-context-lite/main/scripts/install.sh | bash`
  - Windows PowerShell：`irm https://raw.githubusercontent.com/moxi9997/codex-context-lite/main/scripts/install.ps1 | iex`

两种包的分析与 UI 代码相同，区别仅是本地 Python 启动命令。构建器也能在 macOS 生成 Windows 包，例如 `python3 scripts/build_plugin.py --platform windows --out-dir dist/windows`。测试所需的绝对路径不会进入包。

ZIP 只包含白名单内的程序、面板资源、Skill、marketplace 和安装说明；不包含真实日志、已有报告、截图、配置、认证信息或测试 fixture。可以离线解压使用，保留 marketplace 目录供本地源读取。

**安装和升级会写入 Codex home 的插件缓存与配置。** 分析器与 MCP 服务以只读方式打开日志。

在源码目录构建后，或将路径替换为 ZIP 解压后的 marketplace 目录，执行：

```text
codex plugin marketplace add "./dist/codex-context-lite-marketplace"
codex plugin add codex-context-lite@codex-context-lite-local
```

这是本机 Codex 运行时验证过的命令。其他版本先查看 `codex plugin --help`；本项目不会自动升级 Codex。安装后让客户端重新加载插件（可能需要重新打开客户端或新聊天），确认 `context-lite` 本地 MCP 连接成功。

已注册同一个本地来源时，构建新版后重新运行 `codex plugin add codex-context-lite@codex-context-lite-local`。随后退出并重新打开 Codex，再打开 Context 面板。已经运行的聊天可能继续使用升级前的 MCP 服务。 [桌面插件加载说明](https://developers.openai.com/plugins/build/plugins#install-a-local-plugin-manually)

## 从 Codex 主侧栏打开会话汇总

在左栏找柱状图图标 **会话汇总**。点击会话行可查看该聊天的实时流和上下文。客户端提供侧栏固定选项。 [官方侧栏扩展说明](https://developers.openai.com/plugins/build/extensions#sidebar-apps) [入口图标规范](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#entrypoint-icons)

## 在聊天里点击打开实时面板

打开一个本地聊天。在右侧内容区点 **＋（新建标签） → 更多工具（More tools）**，然后在 **插件和 MCP（Plugins and MCPs）** 区域选择 **Context**。Codex 会直接在当前聊天中打开实时面板。 [原生聊天入口](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#thread-entrypoint) [桌面菜单位置](https://github.com/openai/codex/issues/52697)

日常查看时，保留已打开的 Context 标签。按 **⌘⌥B**（macOS）或 **Ctrl+Alt+B**（Windows）显示或收起右侧标签区。全屏时，同一快捷键在聊天和标签之间切换。 [Codex 桌面快捷键](https://learn.chatgpt.com/docs/reference/commands#keyboard-shortcuts)

面板顶部的下拉框显示聊天标题。可在「最近历史」选择要查看的会话，再选第一项 **[本会话]** 跟随当前聊天。「刷新」同时更新所选会话的数据和会话列表。

选择 **所有会话 · Insights** 查看本机聊天汇总。点击 **项目排行** 可查看某个工作目录的全部指标，点击 **工具排行** 可查看使用指定工具的会话。7 天趋势和 8 周热力图支持按缓存、未缓存输入和输出切换指标，点击日期可缩小到单日。点会话查看详情，再点 **返回会话汇总** 可回到原来的筛选和列表位置。汇总面板可见且未暂停时每 10 秒检查更新，数据相同时保留页面。`--meter-days N` 可从命令行导出同口径汇总。

内嵌面板跟随 Codex 的浅色和深色外观。Codex 切换外观时，已打开的面板会响应宿主的主题更新。 [MCP Apps 主题通知](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#onhostcontextchanged)

也可以在聊天中发送这条消息打开面板。

```text
打开 Context 面板，查看当前聊天。
```

如果只想导出报告，可继续使用 `$context-report`，或直接运行：

```sh
# macOS
python3 codex_context_lite.py --last --html report.html --open
# Windows
py -3 codex_context_lite.py --last --html report.html --open
```

Windows 终端中文乱码时运行 `chcp 65001`，或设置 `PYTHONUTF8=1`。MCP 的 stdin/stdout 直接使用 UTF-8 字节，不依赖控制台代码页。

## 实时行为与会话口径

- 当前聊天优先使用宿主在每次 MCP 调用中提供的 `threadId`；兼容 `x-codex-turn-metadata.thread_id`。匹配日志的 `session_meta.id`，再匹配 `session_meta.session_id`。
- 不使用进程启动时的 `CODEX_THREAD_ID` 判断后续聊天，不将 `--last` 视为当前聊天。缺少标识或没有本地 rollout 时显示空态，可等待或手动选择。
- 会话列表最多 100 个聊天，本会话置顶，历史按 rollout 修改时间排序。历史依据 rollout 头部的来源字段过滤自动审查和子代理。标题来自本地 `session_index.jsonl`，缺少时显示「未命名聊天」和日志修改时间。Insights 汇总覆盖全部本地普通聊天。
- 同一聊天的续写段依据 `history_base.thread_id`、`end_byte_offset` 和 `end_ordinal_exclusive` 续接；前段只读到指定的边界。实时流的行号、历史请求和按需全文均可跨段浏览。无法唯一验证的前段显示缺失提示。
- 当前聊天匹配的文件增量更新；目录索引最多缓存 10 秒。刚创建的新日志可能稍晚出现。
- 自动刷新仅在面板可见且未暂停时运行；关闭面板后不继续轮询。MCP 进程生命周期由 Codex 管理，空闲时没有后台文件扫描。
- 自动更新保留固定的历史请求、筛选条件和已展开的条目。「暂停更新」和「刷新」控制所选会话的实时数据。刷新失败时保留已加载数据并尝试重连。
- 实时模式读取以换行结尾的完整 JSONL 行，支持 CRLF 和 UTF-8 分段写入。末行尚无换行时显示等待状态。离线 CLI 会尝试解析有效的最后一行。
- 文件截断、替换、已读尾部变化时清空增量状态并重建；旧版本条目的全文请求会被拒绝。任意历史位置的原地篡改不是 append-only rollout 的正常行为，不保证仅靠尾部指纹发现所有此类修改。
- 数字反映已落盘的最后一次计量，包含日志写入和刷新延迟；不是下一次请求预测，也不是逐 token 流式计费。
- 实时流每页最多 40 条，最新页追随新增日志。离线 HTML 内嵌最近 200 条活动，并补上当前轮次和整个会话各自最近的失败。
- 活动编号采用 JSONL 行号。工具和消息优先使用同轮的结构化 `item_completed`，旧日志回退到 `response_item`。失败根据明确状态、错误标记或非零退出码计数，显式取消和中止单列。耗时取日志记录的持续时间或起止时间。
- 实时流只展示可见文本、命令短预览与结构化事件。面板自身的查询和隐藏推理不会进入实时流。

## 数据、权限与协议

`CODEX_HOME` 优先，否则 `Path.home()/'.codex'`。插件 MCP 配置显式转发 `CODEX_HOME`，不把路径写死。服务只允许选择该 home 的 `sessions/YYYY/MM/DD/rollout-*.jsonl`；UI 使用不透明 source ID，不接受任意文件路径。不会执行日志中的工具命令。

默认数据包括官方计量、分类估算、事件及短预览；长提示词和消息不会默认塞入 HTML。点击全文后通过 app-only 的 `context_item` 读取一个条目，最多 256,000 字符，截断时明示。数据与全文放在 MCP 结果的 `_meta.contextLite` 中；模型可见 `content` 只有固定状态文字。自动刷新不用 `ui/message` 或 `ui/update-model-context` 向聊天追加内容。

界面是 Codex 宿主承载的沙箱 HTML，使用 `postMessage` 的 MCP Apps 桥调用本地工具。资源和脚本都打包内嵌，CSP 不允许网络连接或外部资源。工具不联网、不调用 OpenAI API；**这不代表 Codex 桌面宿主自身完全离线运行**。宿主安全策略、工具授权与 UI 支持仍由客户端控制。

| 工具 | 可见范围 | 用途 |
| --- | --- | --- |
| `context_panel` | model / app | 原生入口，`_meta.ui.resourceUri` 与 `openai/ui.entrypoints: [{type: 'thread'}]` |
| `context_insights_panel` | app | 左栏会话汇总入口，`openai/ui.entrypoints: [{type: 'global'}]` |
| `context_snapshot` | app | 首次快照、增量补丁或 unchanged；官方统计与分类估算 |
| `context_activity` | app | 按类别、查询词和行号分页读取实时流 |
| `context_search` | app | 按项目、当地日期和关键词查找本机普通聊天中的命令、结构化文件路径和工具报错，返回短摘录与定位用的行号 |
| `context_sessions` | app | 本地会话元数据选择器 |
| `context_insights` | app | 跨会话官方计量汇总、每日可确认用量及会话概况 |
| `context_item` | app | 显式点击后读取单个条目 |
| `context_fleet` | app | 读取当前聊天的主线程与子代理编队树（只读） |
| `context_note_save` | app | 保存纯本地会话星标、标签与批注至 `~/.codex-context-notes.json` |
| `context_notes_list` | app | 读取已星标或指定标签的本地复盘批注 |
| `context_burn` | app | 计算最近 N 小时滚动燃尽速率与参考预算进度 |
| `context_update_check` | app | 手动检查 GitHub Releases 最新版本（默认零后台联网） |
| `context_update_apply` | app | 下载并校验双重 SHA-256 后原地更新插件（失败自动回滚） |

所有分析类工具声明 `readOnlyHint: true`、`destructiveHint: false`、`openWorldHint: false`；仅在线更新工具在显式触发时访问 GitHub Releases 白名单域名。MCP 实现兼容 JSONL stdio 初始化、工具清单与调用、资源清单与读取、ping 和通知；UI 桥使用 MCP Apps `2026-01-26` 握手。

当前包保留已验证的 `.codex-plugin/plugin.json` + `.mcp.json` 兼容格式。启动配置采用相对 `cwd: "."` 与 `codex_context_mcp.py` 参数；实测本机兼容格式不会展开 `${PLUGIN_ROOT}`，故不依赖该占位符。`-B` 和入口的 `sys.dont_write_bytecode` 禁止在安装缓存生成 Python 字节码。

Skill 导出离线报告时只向聊天返回汇总与路径；`--prompt-input` 仍需明确请求，使用临时 home 与被分析会话原始 cwd。它不是历史请求的精确重放。

## 验证范围

本机桌面应用版本 `26.1201.41126`（build `33981`）；命令行 app-server 自报运行时 `0.171.0`。

已完成：

- 标准库自动测试覆盖计量、CRLF 与截断末行、空会话、中文路径、增量更新、结构化活动去重、失败计数、搜索、分页、跨平台启动配置和只读性。
- 离线 HTML 浏览器交互及 MCP Apps iframe 测试覆盖宽屏、约 793 像素的侧栏和窄屏。模拟宿主验证三卡和分栏、悬停与固定、更新后保留选择及全文按需读取。
- 临时 `CODEX_HOME` 中真实安装包可被 Codex 发现；app-server 能启动 MCP、保留 thread entrypoint 与 app-only 可见性、传递当前聊天 ID 并保留 UI 结果 `_meta`。测试只创建临时协议测试 thread，不启动模型 turn。
- 真实大日志的增量快照与离线分析总量一致；基准测试只向临时副本追加合成记录，不改真实源文件。

macOS 上已在 Codex 右侧打开面板，验证当前聊天绑定和自动更新。Windows 安装包使用相同的渲染和分析逻辑，Windows 原生桌面验收仍待完成。

复测命令（Windows 将 `python3` 换为 `py -3`）：

```sh
python3 scripts/selftest.py
python3 scripts/build_plugin.py
python3 scripts/test_plugin_install.py
python3 scripts/test_native_mcp.py
python3 scripts/live_acceptance.py --session "<真实 rollout 文件>" --browser "<本机已有 Chromium/headless-shell>"
python3 scripts/panel_selftest.py --browser "<本机已有 Chromium/headless-shell>"
```

报告分别写入 `reports/plugin-check.json`、`reports/native-mcp-check.json`、`reports/live-acceptance.json`、`reports/panel-checks.json`。浏览器测试不下载依赖，禁用外网解析，使用临时浏览器配置；受限环境中启动 Chromium 可能需要额外执行权限。GitHub Actions 使用 macOS 和 Windows runner 运行 `scripts/selftest.py`，包含解压后的独立 CLI 测试。

## 接口依据与限制

- [OpenAI MCP Extensions：聊天入口与平台支持](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#thread-entrypoint)
- [官方 Plugin Extensions](https://developers.openai.com/plugins/build/extensions)
- [MCP Apps UI 资源和直接工具调用](https://developers.openai.com/plugins/build/chatgpt-ui)
- [本地 stdio 插件](https://developers.openai.com/plugins/deploy/desktop-only)
- [Codex MCP 请求与 threadId 注入](https://github.com/openai/codex/blob/main/codex-rs/app-server/src/request_processors/mcp_processor.rs)
- [dsh-context 的 UI slots 实现](https://github.com/bowenliang123/dsh-context/blob/main/src/client/index.ts)

dsh 的任意会话视图、输入框、状态栏插槽不直接移植。本版本只使用已公开的聊天侧栏入口，不修改 Codex 应用文件或原生上下文圆环。协议文档标记 Desktop 支持，但没有分别列出 macOS/Windows 的最低客户端版本。

日后卸载前查看 `codex plugin remove --help` 和 `codex plugin marketplace remove --help`，使用客户端支持的命令；不要手工删除正在使用的 Codex 配置文件。
