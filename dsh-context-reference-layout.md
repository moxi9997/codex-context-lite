# dsh-context 参考布局（给 Codex 的移植说明）

> 配套文件：
> - `dsh-context-reference-layout.html` —— 可交互的布局复刻（示意数据，非官方截图）
> - `ref-context.png` / `ref-insights.png` —— 上面 HTML 的渲染图
>
> 目的：让 Codex 知道“信息层级、卡片结构、配色、交互”该长什么样，而不是照搬 dsh-context 的数据口径。Codex 的 rollout 没有 DSH 的 `contextPressure` / `contextBreakdown` 投影，所有分类拆分都只能估算，必须标 estimate。

---

## 1. 三个表面，先做哪个

| 表面 | 内容 | 建议 |
| --- | --- | --- |
| **Context tab** | 单会话的统计、当前上下文、时间线、浏览器、事件 | **MVP 先做这个** |
| **Insights page** | 跨会话 KPI、7 天用量、8 周热力图、聚合构成、session cards | 第二阶段 |
| **/context modal** | 与 Context tab 同一套组件，居中弹层 | 可选 |
| **Fleet tab** | 当前 agent + 父/子 agent 卡片 | Codex 侧先不做 |

---

## 2. Context tab 解剖

```
┌ Context ───────────────────────────────────────────────────────────────┐
│ 标题 + 会话名 + model + chips: 窗口 / 当前 / Cache / Compaction          │
├──────────────────┬──────────────────┬──────────────────────────────────┤
│ 上下文统计        │ Token 统计        │ 时间统计                          │
│ 6 个 KPI          │ 总量 + 堆叠条     │ 时间条 + TTFT/TPS                 │
├──────────────────┴──────────────────┴──────────────────────────────────┤
│ 当前上下文                                                              │
│   94.4% of window · 448,590 / 475,000                                   │
│   [■■■■ 六色堆叠条 ■■■■][斜纹 reserve]                                  │
│   图例：颜色 + 名称 + ≈tokens + 占比                                     │
├─────────────────────────────────────────────────────────────────────────┤
│ 上下文时间线                                                            │
│   工具条：Step/Turn · Total/Delta · Overview · Adaptive                  │
│   y 轴 0 → model_context_window；每根柱 = 一次 request                   │
│   柱顶事件旗标：压缩 / 模型切换 / 中断 / 技能注入                         │
│   下方 step brief：User / In / Response 三行                             │
├─────────────────────────────────────────────────────────────────────────┤
│ 上下文浏览器                                                            │
│   左：7 个分类（颜色/名称/项数/≈tokens）                                  │
│   右：逐项表格（#位置 / 内容预览 / ≈tokens / 差异 +−）                    │
├─────────────────────────────────────────────────────────────────────────┤
│ 上下文事件                                                              │
│   R19·S2  压缩   448,590 → 90,200   −358,390                            │
└─────────────────────────────────────────────────────────────────────────┘
```

### 2.1 卡片规格

- 卡片：白底（暗色主题用 panel 色）、1px 边框 `#e6e8ec`、圆角 12、轻微阴影；标题栏高约 40px，body padding 14–16。
- 数字：一律 `font-variant-numeric: tabular-nums`；大数用紧凑写法（`758.6M`、`21.8k`）。
- 标签：10.5–11px、muted 色；关键数字 17–26px、600–700 字重。
- 三张统计卡等宽，gap 12；窄屏（<1100px）降为单列。
- 不要给每张卡加彩色大背景；颜色只出现在数据条、圆点、差异徽标上。

### 2.2 六色堆叠条（当前上下文）

- 高度 30px，圆角 7，段间 1px 间隙。
- 顺序固定：System Prompt → Tool Schemas → User Messages → Injected Context → Assistant Replies → Tool Results。
- 末尾用斜纹表示未使用窗口 / 压缩余量；斜纹方向 135°，4px 间隔。
- 图例 3 列网格，每项：8px 色块 + 名称 + `≈tokens · 占比`。
- 不要画饼图；这个条本身就是“占比”。

### 2.3 时间线

- x 轴 = request/step（不是消息）；y 轴 = `last_token_usage.input_tokens`，上限 `model_context_window`。
- 每根柱：堆叠（能拆则拆，拆不了用单色也行），柱宽自适应，gap 3px。
- 事件旗标：12px 小方块，红=压缩、紫=模型切换、橙=中断、橙黄=技能加载；hover 有 title，点击 pin 并联动浏览器。
- Step brief 三行：User（打开该 turn 的消息）、In（新增项及 token）、Response（工具/回复摘要）。
- 工具条状态：Step/Turn、Total/Delta、Overview、Adaptive。Delta 模式下压缩点会跌破基线。
- 默认 **不要** 从 0 画到窗口上限导致柱子很矮；用 Adaptive 或按可见最大值缩放，但 y 轴仍标真实 tokens。

### 2.4 上下文浏览器

- 左栏 318px；分类行高 32px，选中态用 accent 淡底 + 左侧色点。
- 七个分类：System Prompt、Tool Schemas、User Messages、Injected Context、Skill Injections、Assistant Messages、Tool Results。
- 右栏表格：`#`（位置）、内容（单行截断，点击展开）、`≈tokens`；新增项用绿色 `+1,240` 徽标。
- 长内容按需展开，不要一开始把 system prompt 全文塞进 DOM；只放长度/预览，点击再加载。
- 支持 “Live（下一次请求）” 与历史 step 切换。

### 2.5 事件表

- 列：位置（R/S）、类型（带色点）、描述（含 token 变化）、差值（右对齐）。
- 事件类型：compaction、model switch、abort、skill injection、subagent、goal/todo。
- 空态文案：“还没有上下文事件（压缩、注入、模型切换会出现在这里）”。

---

## 3. Insights 页（跨会话）

```
KPI ×4：Active sessions · Billed tokens · Est. cost · Tool runs
┌ 最近 7 天用量（双柱：tokens / cost） ┬ 活动热力图（8 周 × 7 天） ┐
┌ 上下文构成（环 + 图例）              ┬ Skill 加载 / 工具调用       ┐
┌ 会话卡片 ×N（构成环 + tokens + turns + compactions）             ┐
```

- 环图只在这里用；中心显示总量。
- 热力图方格 14 列 × 4 行（8 周），颜色浓淡 = 当日 billed tokens。
- session card：左上小环 + 标题 + 工作区 + 三行统计；点击进会话。
- 筛选：range（today/7d/30d）、day、group、search。

---

## 4. 配色（直接抄）

| key | 用途 | Tailwind | Hex |
| --- | --- | --- | --- |
| system | System Prompt | indigo-500 | `#6366f1` |
| tools | Tool Schemas | amber-500 | `#f59e0b` |
| user | User Messages | green-500 | `#22c55e` |
| inject | Injected Context | purple-500 | `#a855f7` |
| skill | Skill Injections | orange-500 | `#f97316` |
| assistant | Assistant Replies | blue-500 | `#3b82f6` |
| tool | Tool Results | teal-500 | `#14b8a6` |

中性色：light `--bg #f6f7f9`、`--panel #fff`、`--line #e6e8ec`、`--text #17191f`、`--muted #6b7280`；dark 对应 `#0d0f13` / `#15181e` / `#262b33` / `#e8eaf0` / `#9aa3b2`。accent `#4f46e5`（dark `#818cf8`）。

---

## 5. 数据映射：dsh-context 卡片 ← Codex rollout

| 卡片/字段 | Codex 数据源 | 口径 |
| --- | --- | --- |
| turns | `turn_context.payload.turn_id` 去重 | 一个 turn 一条 |
| steps/requests | `event_msg token_count` 条数（或 `token_usage_record` 去重后） | 一次模型请求 |
| tool calls | `response_item` 的 `function_call` / `custom_tool_call` | 按 name 分组 |
| compactions | `compacted` 事件数 | 每次一条 |
| 总 input/cached/output/reasoning | 最后一条 `token_count.info.total_token_usage` | 官方总量 |
| cache hit | `cached_input_tokens / input_tokens` | 累计 |
| 峰值上下文 | `max(last_token_usage.input_tokens)` | 对比 `model_context_window` |
| 当前上下文 | 最后一条 `last_token_usage.input_tokens` | 总量精确，分类估算 |
| 时间线 | 每条 `token_count` 的 `last_token_usage.input_tokens` | 柱高精确 |
| 时间线堆叠 | 分类占比 × 柱高 | **估算** |
| 浏览器 | `response_item` message/tool/output 按 role & type 分组 | 内容真实，token 估算 |
| System Prompt | `session_meta.payload.base_instructions.text` | 原文 |
| Tool Schemas | `codex debug prompt-input` 的 `additional_tools` | 原文/长度 |
| Skill 注入 | `codex debug prompt-input` 的 skills_instructions 或 rollout 里的 skill 注入项 | 估算 |
| 事件 | `compacted` / `turn_context.model` 变化 / `turn_aborted` / `thread_settings_applied` | 直接映射 |
| 成本 | 模型单价表 × token | 可选，标“估算” |
| 文件活动/命令 | `custom_tool_call` name=exec + arguments | 可选，第二阶段 |

### 5.1 分类估算的推荐做法

1. 跑一次 `codex debug prompt-input "hello"`，得到模型可见的 7 项列表（additional_tools、base instructions、skills、multi-agent、environment、user prompt）。
2. 对每项做 tokenizer 估算 → 得到“固定开销”基线（system / tools / skills / inject）。
3. 对 rollout 里的消息、工具调用、工具输出分别 tokenize → 得到 user / assistant / tool results 的近似量。
4. 用 `token_count.last_token_usage.input_tokens` 作为总量校准；分类占比只用于堆叠展示。
5. 所有分类数字前加 `≈`，卡片右上角写“估算值，非官方分类统计”。

不要做的事：
- 不要把 `compacted.replacement_history` 的长度当成“压缩后上下文”的精确 token；
- 不要伪造 dsh-context 的“compaction reserve”双斜纹，除非能从配置里拿到阈值；拿不到就只画“free window”；
- 不要声称“和 /status 完全一致”之外的精确性；/status 只对齐总量。

---

## 6. 建议的实现顺序

1. **MVP**：KPI + 当前上下文总量条 + 时间线（单色柱也可）+ 事件表。
2. **V1**：加 `--prompt-input` 基线分类、工具分布、turn 表、缓存/成本。
3. **V2**：上下文浏览器（分类→逐项）、Delta 模式、Overview 缩略带。
4. **V3**：Insights 页（多会话聚合）。

验收时至少跑：
- 36,470 行、136 turn、4,873 工具调用、24 compaction、峰值 448,590/475,000 的那条真实会话；
- 一条没有 `token_count` 的短会话（空态不崩）。

---

## 7. 给 Codex 的追加提示词（粘在任务描述后面）

```text
参考布局在 dsh-context-reference-layout.md 和 dsh-context-reference-layout.html，
渲染图是 ref-context.png / ref-insights.png。

要求：
- 信息层级、卡片结构、配色（七个分类色）、时间线/事件旗标/浏览器分栏照它做；
- 但数据源用 ~/.codex/sessions 的 rollout，不要照搬 dsh-context 的 DSH 投影口径；
- 所有分类 token 都是 estimate，UI 上必须标 “≈” 和 “估算值，非官方分类统计”；
- 先做 Context tab 的 MVP，再做 Insights；不要为了好看伪造精确数据。
```
