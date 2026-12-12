# Codex Context Lite

[简体中文](./README.md) · **English** · [Plugin Guide](./PLUGIN.md) · [Live Interactive Demo](https://moxi9997.github.io/codex-context-lite/)

**A local, strictly read-only, zero-dependency Codex rollout JSONL observability workbench and native Codex MCP plugin** (Python **3.9+** standard library only; macOS & Windows).

| Single-Session Workbench | Global Insights Dashboard |
| :---: | :---: |
| ![Session Workbench](docs/images/session-preview.png) | ![Global Insights](docs/images/insights-preview.png) |

---

## Key Capabilities (`v1.0.0`)

### 1. Native Codex Panel & Offline Single-File HTML
- **Live Tail & Proactive Local Alerts (`🔔`)**: Incremental byte-offset tailing (1.5s active / 12s idle backoff), filterable by tool/failure/model/user/system, command/file history with syntax-highlighted Unified Diffs, pending-tool wait tracker, and local alert thresholds (idle stall, window compaction line, cache drop, new-failure storm) with 3-minute cooldown & optional Web Audio chime.
- **Session Health Doctor, Sandbox Friction & Optimization Playbook**: Evidence-backed 5-dimension heuristic score (`Cache 30 / Headroom 25 / Stability 20 / Lean Context 15 / Speed 10`) with sandbox/approval friction tracking (aborted turns, permission denials, ≥30s waits), prioritized actionable recommendations (`recommendations`), one-click deep links, and a tailored `/compact` prompt.
- **Deep Context & Cache Diagnostics**:
  - 7-category calibrated context timeline (`Step/Turn`, `Total/Delta`, `Input/Occupancy%`, hover crosshair HUD, drag-range selection).
  - **Tool Output Residency Ranking & Counterfactual Trim Simulation**: ranks outputs by `estimated_tokens × visible_request_count` and simulates how many overflow requests return within a target window if trimmed.
  - **Cache Incident Diff & Recovery Tracking**: pinpoints the first visible item change in reconstructed snapshot order, verifiable cause tags (compaction / model switch / window change / gap ≥5m / large delta), and requests until hit-rate recovery.
  - **Four-Lane Union Wall-Time & Turn Step Waterfall**: unioned wall time across Reasoning / Reply / Tool / Compaction lanes plus per-step Gantt waterfall (`TTFT / Reasoning / Reply / Tool`).
  - **Dual-Pane File Activity Inspector & Resizable Splitters**: aggregates per-file read/edit/write counts (flagging `≥3×` repeated reads) with Unified Diff history and draggable splitters.
  - **Subagent Fleet Tree**: aggregates `parent_thread_id` / `source.subagent` rollouts into a parent-child tree with fleet-wide token totals and one-click drill-down (available in live panel, CLI, and offline HTML).
  - **Cold-Start Tax & MCP Server Attribution**: breaks down R1 prefix categories (`system / tools / inject / skill`), aggregates schema tokens vs actual calls per MCP server, and flags unused heavy MCP servers.
  - **Reasoning Ratio & Effort Insights**: tracks `reasoning_output_tokens / output_tokens` and `turn_context.effort` per turn, flagging heavy-reasoning turns (≥70%).
- **Global Insights Workbench**:
  - Cross-session totals, 7-day trend & 8-week heatmap, two-week comparison, project/tool/model rankings, cross-session **MCP & Skills** cost/read leaderboard, and full-text search across commands, file paths, errors, and **user prompts**.
  - **Reference Cost, Cache Savings, Budget Guard & 5h Rolling Burn Rate**: powered by optional `~/.codex-context-lite.json` (`$ / ¥` toggle, explicitly marked as local reference estimates).
  - **Local Session Stars (`★`), Tags (`#tag`) & Review Notes**: stored independently in `~/.codex-context-notes.json` (never touches `CODEX_HOME`).
  - **Task A/B Comparison**: whole-session or custom line-range phase comparison with explicit test-runner verification, winner badges, and one-click Copy Markdown.
- **Bilingual UI & Ergonomics**: Instant `中文 / English` toggle (`l`), upgraded `⌘K / Ctrl+K` fuzzy command palette with `<mark>` highlights, global shortcuts (`1–5`, `/`, `j/k`, `e`, `t`, `l`, `r`, `Alt+[`, `?`), redacted Markdown review export, and ~11KB zero-PII Perfetto-style diagnostic snippets.
- **Controlled Online Updater**: Zero background network by default; click version badge or run `update` to fetch SHA-256 double-verified bundles from `moxi9997/codex-context-lite` GitHub Releases with automatic rollback.

---

## Quick Start

### One-Line Plugin Install (SHA-256 Verified)
- **macOS / Linux**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/moxi9997/codex-context-lite/main/scripts/install.sh | bash
  ```
- **Windows (PowerShell)**:
  ```powershell
  irm https://raw.githubusercontent.com/moxi9997/codex-context-lite/main/scripts/install.ps1 | iex
  ```

### Operator CLI Subcommands
```bash
python3 codex_context_lite.py status                    # 1-screen session status & occupancy bar
python3 codex_context_lite.py statusline --format tmux  # Compact statusline (plain | tmux | json)
python3 codex_context_lite.py doctor --redact           # 5-dim health check + /compact prompt
python3 codex_context_lite.py watch --interval 2        # Live incremental terminal dashboard
python3 codex_context_lite.py search "AssertionError" --kind all
python3 codex_context_lite.py fleet                     # Subagent tree & fleet totals
python3 codex_context_lite.py burn --hours 5            # Rolling burn rate & daily budget ETA
python3 codex_context_lite.py note <id> --star --tag perf --text "Root cause"
python3 codex_context_lite.py notes --starred
python3 codex_context_lite.py compare <A> <B> --md --redact
python3 codex_context_lite.py check --max-occupancy 85 --min-cache 0.75 --max-failures 2 --min-health 75
python3 codex_context_lite.py config init               # Create ~/.codex-context-lite.json
python3 codex_context_lite.py update --check            # Manual GitHub Releases check
python3 codex_context_lite.py update --sync-codex       # Download verified ZIP & sync Codex plugin cache
```

Legacy report flags remain 100% supported:
```bash
python3 codex_context_lite.py --last --html report.html --open
python3 codex_context_lite.py --all --html insights.html --open
python3 codex_context_lite.py --last --snippet snippet.html --open
```

---

## Security & Read-Only Boundaries
- **Strictly read-only on `CODEX_HOME`**: never modifies rollout logs, `session_index.jsonl`, or Codex configuration.
- **Zero external runtime dependencies**: pure Python 3.9+ stdlib; offline HTML enforces `CSP connect-src 'none'`.
- **Independent user files**: optional config (`~/.codex-context-lite.json`) and notes (`~/.codex-context-notes.json`) stay completely outside `~/.codex`.
- **Verified online updates**: manual opt-in only, hardcoded GitHub allowlist, double SHA-256 verification, preserves platform `.mcp.json`, atomic rollback on failure.
