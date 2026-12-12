"""Single-file offline HTML export. No remote scripts, fonts, or content."""
import json
import os
import tempfile
from pathlib import Path

from . import __version__
from .snippet import TEMPLATE, USAGE_FIELDS, EVENT_KINDS, build_snippet


def script_json(value):
    """Serialize data for an inline application/json element in an offline page."""
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render_html(report, *, entrypoint=None):
    root = Path(__file__).parent
    template = (root / "report.html").read_text(encoding="utf-8")
    styles = (root / "report.css").read_text(encoding="utf-8")
    overview = report.get("kind") == "insights"
    panel = entrypoint is not None
    activity = "" if overview else (root / "activity.js").read_text(encoding="utf-8")
    script = "" if overview else "\n".join((root / name).read_text(encoding="utf-8") for name in ("diagnostics.js", "explore.js", "report.js"))
    snippet = ""
    if not overview:
        specification = {"template": TEMPLATE.read_text(encoding="utf-8"), "usage": USAGE_FIELDS, "kinds": EVENT_KINDS}
        snippet = ('<script id="snippetFormat" type="application/json">' + script_json(specification) + '</script>\n'
                   + '<script>\n' + (root / "snippet.js").read_text(encoding="utf-8") + '\n</script>')
    insights = "\n".join((root / name).read_text(encoding="utf-8") for name in ("phases.js", "insights.js")) if overview or panel else ""
    bridge = (root / "panel.js").read_text(encoding="utf-8") if panel else ""
    return (template.replace("__REPORT_VERSION__", __version__)
            .replace("__PANEL_ENTRYPOINT__", entrypoint or "")
            .replace("__REPORT_STYLES__", styles)
            .replace("__ACTIVITY_SCRIPT__", activity)
            .replace("__REPORT_SCRIPT__", script)
            .replace("__NAVIGATION_SCRIPT__", (root / "navigation.js").read_text(encoding="utf-8") + "\n" + (root / "i18n.js").read_text(encoding="utf-8"))
            .replace("__INSIGHTS_SCRIPT__", "<script>\n" + insights + "\n</script>" if insights else "")
            .replace("__PANEL_SCRIPT__", "<script>\n" + bridge + "\n</script>" if panel else "")
            .replace("__SNIPPET_SCRIPT__", snippet)
            .replace("__REPORT_DATA__", script_json(report)))


def write_html(report, path):
    write_html_file(render_html(report), path)


def write_snippet(report, path, *, target=None, base=None, bounds=None):
    data = build_snippet(report, target, base, bounds)
    write_html_file(TEMPLATE.read_text(encoding="utf-8").replace("__SNIPPET_DATA__", script_json(data)), path)
    return data


def write_html_file(html, path):
    # Replace the directory entry, not an existing inode: even a hardlinked
    # destination cannot mutate an unrelated source file through the link.
    output = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", errors="replace", newline="\n",
                                         dir=output.parent, prefix=".context-report-",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(html)
        os.replace(temporary, output)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
