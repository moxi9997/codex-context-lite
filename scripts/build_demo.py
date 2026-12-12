#!/usr/bin/env python3
"""Build a zero-install dual-mode interactive demo (Single Session + Global Insights) from synthetic fixtures only."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cclite import __version__
from cclite.insights import Insights
from cclite.live import SessionStore
from cclite.parser import analyze
from cclite.report import write_html

FIXTURES = ROOT / "tests" / "fixtures"

INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Codex Context Lite v__VERSION__ · Interactive Demo</title>
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #0f172a; color: #e2e8f0; }
  body { display: grid; grid-template-rows: auto 1fr; }
  header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 16px; border-bottom: 1px solid #1e293b; background: #0b1220; }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 14px; }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #1e293b; color: #38bdf8; }
  .tabs { display: flex; gap: 6px; }
  button { cursor: pointer; border: 1px solid #334155; background: #1e293b; color: #e2e8f0; padding: 5px 12px; border-radius: 7px; font-size: 12.5px; }
  button[aria-pressed="true"] { background: #2563eb; border-color: #3b82f6; color: #fff; font-weight: 600; }
  a { color: #38bdf8; text-decoration: none; font-size: 12.5px; }
  iframe { width: 100%; height: 100%; border: 0; background: #fff; }
</style>
</head>
<body>
<header>
  <div class="brand">Codex Context Lite <span class="pill">v__VERSION__ · Synthetic Demo</span></div>
  <div class="tabs" role="group" aria-label="Demo mode">
    <button type="button" id="btnSession" aria-pressed="true">单会话工作台 · Session</button>
    <button type="button" id="btnInsights" aria-pressed="false">跨会话大盘 · Global Insights</button>
  </div>
  <a href="https://github.com/moxi9997/codex-context-lite" target="_blank" rel="noopener">GitHub Repository →</a>
</header>
<iframe id="frame" src="./session.html" title="Codex Context Lite Interactive Demo"></iframe>
<script>
  const frame = document.getElementById('frame');
  const s = document.getElementById('btnSession'), i = document.getElementById('btnInsights');
  function pick(mode) {
    s.setAttribute('aria-pressed', String(mode === 'session'));
    i.setAttribute('aria-pressed', String(mode === 'insights'));
    frame.src = mode === 'session' ? './session.html' : './insights.html';
  }
  s.onclick = () => pick('session');
  i.onclick = () => pick('insights');
</script>
</body>
</html>
"""


def build_demo(out_dir=ROOT / "docs" / "demo"):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    session_report = analyze(FIXTURES / "compaction.jsonl")
    write_html(session_report, out_dir / "session.html")

    with tempfile.TemporaryDirectory(prefix="cclite-demo-") as tmp:
        home = Path(tmp) / "home"
        day = home / "sessions" / "2026" / "12" / "13"
        day.mkdir(parents=True)
        for idx, name in enumerate(("compaction.jsonl", "model_switch.jsonl", "parallel_abort.jsonl"), start=1):
            src = FIXTURES / name
            if src.is_file():
                (day / f"rollout-demo-{idx}.jsonl").write_bytes(src.read_bytes())
        insights_report = Insights(SessionStore(home)).report(include_phases=True)
        write_html(insights_report, out_dir / "insights.html")

    (out_dir / "index.html").write_text(INDEX_HTML.replace("__VERSION__", __version__), encoding="utf-8", newline="\n")
    return {"out_dir": str(out_dir), "version": __version__, "files": ["index.html", "session.html", "insights.html"]}


if __name__ == "__main__":
    import json
    print(json.dumps(build_demo(), ensure_ascii=False, indent=2))
