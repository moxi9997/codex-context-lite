"""Small stdio MCP server for the local Context panel (Python standard library)."""
import json
import sys
from base64 import b64encode
from pathlib import Path

from . import __version__
from .burn import compute_burn_rate
from .fleet import FleetIndex
from .insights import Insights
from .live import SessionStore
from .lookup import ActivitySearch
from .notes import list_noted_sessions, save_session_note
from .parser import Analyzer
from .report import render_html
from .updater import apply_update, check_update

RESOURCE = f"ui://codex-context-lite/context-{__version__}.html"
INSIGHTS_RESOURCE = f"ui://codex-context-lite/insights-{__version__}.html"
APP_RESOURCES = {RESOURCE: "Context", INSIGHTS_RESOURCE: "会话汇总"}
PREVIOUS_RESOURCES = ("ui://codex-context-lite/context-v2.html",
                      "ui://codex-context-lite/context-0.2.1.html",
                      "ui://codex-context-lite/context-0.3.0.html",
                      "ui://codex-context-lite/context-0.3.1.html",
                      "ui://codex-context-lite/context-0.3.2.html",
                      "ui://codex-context-lite/context-0.3.3.html",
                      "ui://codex-context-lite/context-0.4.0.html",
                      "ui://codex-context-lite/context-0.4.1.html",
                      "ui://codex-context-lite/context-0.4.2.html",
                      "ui://codex-context-lite/context-0.4.3.html",
                      "ui://codex-context-lite/context-0.4.4.html",
                      "ui://codex-context-lite/context-0.4.5.html",
                      "ui://codex-context-lite/context-0.5.0.html",
                      "ui://codex-context-lite/context-0.5.1.html",
                      "ui://codex-context-lite/context-0.5.2.html",
                      "ui://codex-context-lite/context-0.5.3.html",
                      "ui://codex-context-lite/context-0.5.4.html",
                      "ui://codex-context-lite/context-0.5.5.html",
                      "ui://codex-context-lite/context-0.5.6.html",
                      "ui://codex-context-lite/context-0.5.7.html",
                      "ui://codex-context-lite/context-0.6.0.html",
                      "ui://codex-context-lite/context-0.6.1.html",
                      "ui://codex-context-lite/context-0.6.2.html",
                      "ui://codex-context-lite/context-0.6.3.html",
                      "ui://codex-context-lite/context-0.6.4.html",
                      "ui://codex-context-lite/context-0.6.5.html",
                      "ui://codex-context-lite/context-0.6.6.html",
                      "ui://codex-context-lite/context-0.6.7.html",
                      "ui://codex-context-lite/context-0.6.8.html",
                      "ui://codex-context-lite/context-0.7.0.html",
                      "ui://codex-context-lite/context-0.8.0.html",
                      "ui://codex-context-lite/context-0.9.0.html")
PREVIOUS_INSIGHTS_RESOURCES = ("ui://codex-context-lite/insights-0.4.1.html",
                               "ui://codex-context-lite/insights-0.4.3.html",
                               "ui://codex-context-lite/insights-0.4.4.html",
                               "ui://codex-context-lite/insights-0.4.5.html",
                               "ui://codex-context-lite/insights-0.5.0.html",
                               "ui://codex-context-lite/insights-0.5.1.html",
                               "ui://codex-context-lite/insights-0.5.2.html",
                               "ui://codex-context-lite/insights-0.5.3.html",
                               "ui://codex-context-lite/insights-0.5.4.html",
                               "ui://codex-context-lite/insights-0.5.5.html",
                               "ui://codex-context-lite/insights-0.5.6.html",
                               "ui://codex-context-lite/insights-0.5.7.html",
                               "ui://codex-context-lite/insights-0.6.0.html",
                               "ui://codex-context-lite/insights-0.6.1.html",
                               "ui://codex-context-lite/insights-0.6.2.html",
                               "ui://codex-context-lite/insights-0.6.3.html",
                               "ui://codex-context-lite/insights-0.6.4.html",
                               "ui://codex-context-lite/insights-0.6.5.html",
                               "ui://codex-context-lite/insights-0.6.6.html",
                               "ui://codex-context-lite/insights-0.6.7.html",
                               "ui://codex-context-lite/insights-0.6.8.html",
                               "ui://codex-context-lite/insights-0.7.0.html",
                               "ui://codex-context-lite/insights-0.8.0.html",
                               "ui://codex-context-lite/insights-0.9.0.html")
MIME = "text/html;profile=mcp-app"


def schema(properties=None):
    return {"type": "object", "properties": properties or {}, "additionalProperties": False}


def sidebar_icons():
    icons = []
    for theme, color in (("light", "#282b34"), ("dark", "#eeeef4")):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none" '
               f'stroke="{color}" stroke-width="1.5" stroke-linecap="round">'
               '<path d="M3.5 16.25h13M5.25 13.5v-3.25m4.75 3.25V7.25m4.75 6.25v-10"/>'
               '</svg>')
        icons.append({"src": "data:image/svg+xml;base64," + b64encode(svg.encode("ascii")).decode("ascii"),
                      "mimeType": "image/svg+xml", "sizes": ["any"], "theme": theme})
    return icons


def tool(name, description, properties=None, *, entrypoint=None, read_only=True, open_world=False):
    meta = {"ui": {"visibility": ["app", "model"] if entrypoint == "thread" else ["app"]},
            "openai/widgetAccessible": True}
    title = name
    if entrypoint:
        uri = RESOURCE if entrypoint == "thread" else INSIGHTS_RESOURCE
        title = APP_RESOURCES[uri]
        meta["ui"]["resourceUri"] = uri
        meta["openai/outputTemplate"] = uri
        meta["openai/ui"] = {"entrypoints": [{"type": entrypoint}]}
    entry = {"name": name, "title": title, "description": description, "inputSchema": schema(properties),
             "annotations": {"readOnlyHint": read_only, "destructiveHint": False,
                             "openWorldHint": open_world, "idempotentHint": read_only}, "_meta": meta}
    if entrypoint == "global":
        entry["icons"] = sidebar_icons()
    return entry


SOURCE = {"type": "string", "maxLength": 128, "description": "Opaque source ID from context_sessions; omit for current chat."}
TOOLS = [
    tool("context_panel", "Open the local read-only Context panel inside this chat. No model API calls or external network.", entrypoint="thread"),
    tool("context_insights_panel", "Open local Insights from the Codex sidebar. No chat selection or model call is required.",
         entrypoint="global"),
    tool("context_snapshot", "Read incremental local rollout metrics for the panel. Never choose a different chat automatically.",
         {"source_id": SOURCE, "since": {"type": "string", "maxLength": 128},
          "view": {"type": "string", "enum": ["activity", "history", "browser", "full"]},
          "opened_line": {"type": "integer", "minimum": 0}, "opened_generation": {"type": "string", "maxLength": 128}}),
    tool("context_sessions", "List the current chat and recent local session metadata for explicit selection; no message contents."),
    tool("context_insights", "Summarize distinct local chats and official token counts; UI only.",
         {"days": {"type": "integer", "minimum": 1}, "meter_days": {"type": "integer", "minimum": 1},
          "phase_source": SOURCE, "meter_date": {"type": "string", "maxLength": 10}, "since": {"type": "string", "maxLength": 128}}),
    tool("context_activity", "Read a page of visible local chat activity, newest first; UI only.",
         {"source_id": SOURCE, "generation": {"type": "string", "maxLength": 128},
          "kind": {"type": "string", "maxLength": 128}, "query": {"type": "string", "maxLength": 128},
          "before_line": {"type": "integer", "minimum": 1}, "anchor": {"type": "string", "maxLength": 32},
          "group": {"type": "string", "enum": ["program", "file"]}, "subject": {"type": "string", "maxLength": 32768},
          "command_records": {"type": "boolean"},
          "retry_line": {"type": "integer", "minimum": 1}, "retry_group": {"type": "string", "maxLength": 32},
          "retry_state": {"type": "string", "enum": ["succeeded", "retried", "unseen"]},
          "offset": {"type": "integer", "minimum": 0}, "failed_after": {"type": "integer", "minimum": 0},
          "start": {"type": "string", "maxLength": 10}, "end": {"type": "string", "maxLength": 10},
          "turn_id": {"type": "string", "maxLength": 256}, "after_line": {"type": "integer", "minimum": 0}}),
    tool("context_search", "Search recorded commands, file paths, tool errors and user prompts across local chats; UI only.",
         {"query": {"type": "string", "maxLength": 128}, "offset": {"type": "integer", "minimum": 0},
          "kind": {"type": "string", "enum": ["all", "command", "file", "error", "user"]},
          "project_source_id": SOURCE, "start": {"type": "string", "maxLength": 10}, "end": {"type": "string", "maxLength": 10}}),
    tool("context_item", "Read one visible item on explicit expansion, capped at 256000 characters; UI only.",
         {"source_id": SOURCE, "index": {"type": "integer", "minimum": 0},
          "generation": {"type": "string", "maxLength": 128}}),
    tool("context_fleet", "List the parent thread and subagent rollout tree for the selected chat; UI only.",
         {"source_id": SOURCE}),
    tool("context_note_save", "Save a local star, tag list, or review note in ~/.codex-context-notes.json (never touches CODEX_HOME); UI only.",
         {"session_key": {"type": "string", "maxLength": 160}, "starred": {"type": "boolean"},
          "tags": {"type": "string", "maxLength": 512}, "note": {"type": "string", "maxLength": 2000}},
         read_only=False, open_world=False),
    tool("context_notes_list", "List starred or tagged local session notes from ~/.codex-context-notes.json; UI only.",
         {"starred_only": {"type": "boolean"}, "tag": {"type": "string", "maxLength": 64}}),
    tool("context_burn", "Compute rolling N-hour token velocity and reference spend rate; UI only.",
         {"hours": {"type": "integer", "minimum": 1, "maximum": 72}}),
    tool("context_update_check", "Manually check GitHub Releases for a newer plugin version; UI only, zero background network.",
         read_only=True, open_world=True),
    tool("context_update_apply", "Download and apply a SHA-256 verified release bundle to this plugin directory with atomic rollback; UI only.",
         {"force": {"type": "boolean"}, "dry_run": {"type": "boolean"}}, read_only=False, open_world=True),
]


def thread_identity(meta):
    if not isinstance(meta, dict):
        return None
    value = meta.get("threadId")
    if isinstance(value, str) and value:
        return value
    nested = meta.get("x-codex-turn-metadata")
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except (ValueError, TypeError):
            return None
    if isinstance(nested, dict):
        value = nested.get("thread_id")
        return value if isinstance(value, str) and value else None
    return None


def ui_result(data):
    # Detailed metrics and previews are UI-only, not model-visible tool content.
    return {"content": [{"type": "text", "text": "Context panel local data ready."}],
            "_meta": {"contextLite": data}}


def panel_html(*, entrypoint="thread"):
    report = Analyzer(Path("unbound")).snapshot()
    report["source_snapshot"] = {"bytes": 0}
    return render_html(report, entrypoint=entrypoint)


class Server:
    def __init__(self, home=None):
        self.store = SessionStore(home)
        self.insights = Insights(self.store)
        self.search = ActivitySearch(self.store)
        self.fleet = FleetIndex(self.store)

    def call(self, name, arguments, meta):
        descriptor = next((t for t in TOOLS if t["name"] == name), None)
        if not descriptor:
            raise ValueError("Unknown tool: " + str(name))
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        properties = descriptor["inputSchema"]["properties"]
        for key, value in arguments.items():
            if key not in properties:
                raise ValueError("Unexpected argument: " + key)
            typ = properties[key]["type"]
            if typ == "string" and (not isinstance(value, str) or len(value) > properties[key].get("maxLength", 128)):
                raise ValueError("Invalid string: " + key)
            if typ == "integer" and (type(value) is not int or value < properties[key].get("minimum", 0)):
                raise ValueError("Invalid integer: " + key)
            if typ == "boolean" and type(value) is not bool:
                raise ValueError("Invalid boolean: " + key)
        if name == "context_sessions":
            return ui_result({"kind": "sessions", "sessions": self.store.listing(thread_identity(meta))})
        if name == "context_insights":
            return ui_result(self.insights.report(**arguments))
        if name == "context_search":
            return ui_result(self.search.search(**arguments))
        if name == "context_note_save":
            return ui_result(dict(save_session_note(
                arguments.get("session_key"),
                starred=arguments.get("starred"),
                tags=arguments.get("tags"),
                note=arguments.get("note"),
            ), kind="note_saved"))
        if name == "context_notes_list":
            return ui_result({"kind": "notes", "entries": list_noted_sessions(
                starred_only=bool(arguments.get("starred_only", False)),
                tag=arguments.get("tag", ""),
            )})
        if name == "context_burn":
            rep = self.insights.report()
            return ui_result(dict(compute_burn_rate(rep["sessions"], window_hours=arguments.get("hours")), kind="burn"))
        if name == "context_panel":
            # Opening a panel does not scan logs or inject their contents into chat.
            return ui_result({"kind": "ready", "host_thread_id": thread_identity(meta)})
        if name == "context_insights_panel":
            return ui_result({"kind": "ready"})
        if name == "context_update_check":
            return ui_result(dict(check_update(), kind="update_check"))
        if name == "context_update_apply":
            return ui_result(dict(apply_update(force=bool(arguments.get("force", False)),
                                               dry_run=bool(arguments.get("dry_run", False))),
                                  kind="update_apply"))
        source_id = arguments.get("source_id")
        selected = self.store.select(source_id, thread_identity(meta))
        if selected is None:
            message = ("未找到所选会话的本地 rollout。请从下拉框选择其他会话。" if source_id else
                       "未找到当前聊天的本地 rollout。可等待日志写入，或明确选择一个会话。")
            return ui_result({"kind": "unbound", "host_thread_id": thread_identity(meta),
                              "message": message})
        row, reader, count = selected
        if name == "context_fleet":
            reader.refresh()
            return ui_result(self.fleet.build(row, anchor_report=reader.report))
        if name == "context_item":
            return ui_result(dict(reader.item_text(arguments.get("index"), arguments.get("generation")), kind="item"))
        if name == "context_activity":
            reader.refresh()
            data = None
        else:
            data = reader.payload(arguments.get("since"), arguments.get("view", "full"))
        # Check identity again after rotation, not only against cached headers.
        current_id = reader.report["meta"].get("id") or reader.report["meta"].get("session_id")
        if source_id and current_id != (row["thread_id"] or row["session_id"]):
            self.store.scanned = None
            return ui_result({"kind": "unbound", "message": "所选日志的会话身份已变化，请刷新。"})
        if not source_id and current_id != thread_identity(meta):
            if reader.report["meta"].get("session_id") != thread_identity(meta):
                self.store.scanned = None
                return ui_result({"kind": "unbound", "message": "日志身份已变化，等待重新绑定。"})
        if name == "context_activity":
            if arguments.get("generation") != reader.generation:
                return ui_result({"kind": "activity_stale"})
            if "retry_line" in arguments:
                retries = reader.analyzer.activity.retry_page(arguments.get("retry_group"), arguments["retry_line"],
                                                             arguments.get("offset", 0))
                return ui_result(retries or {"kind": "activity_stale"})
            if "turn_id" in arguments:
                return ui_result(reader.replay_page(arguments["turn_id"], arguments.get("after_line", 0)))
            group = arguments.get("group")
            subject = arguments.get("subject")
            if group is not None and group not in ("program", "file"):
                raise ValueError("未知活动分组。")
            if group and subject is None:
                return ui_result(reader.analyzer.activity.groups(group, arguments.get("query", ""), arguments.get("offset", 0)))
            page = reader.analyzer.activity.page(arguments.get("kind", "all"), arguments.get("query", ""),
                                                 arguments.get("before_line"), arguments.get("anchor"), arguments.get("after_line"),
                                                 group=group, subject=subject, failed_after=arguments.get("failed_after"),
                                                 start=arguments.get("start"), end=arguments.get("end"),
                                                 command_records=arguments.get("command_records", False),
                                                 retry_state=arguments.get("retry_state"))
            if "anchor" in arguments and len(page["entries"]) != 1:
                return ui_result({"kind": "activity_stale"})
            return ui_result(dict(page, kind="activity"))
        if arguments.get("opened_generation") == reader.generation and "opened_line" in arguments:
            first = arguments["opened_line"]
            crossing = reader.last_crossing
            data["observation"] = {"opened_line": first, "failures": len(reader.analyzer.activity.failures_after(first)),
                                   "crossing": crossing if crossing and crossing["line"] > first else None}
        data["binding"] = {"source_id": row["source_id"], "session_id": row["session_id"],
                           "thread_id": row["thread_id"], "title": row["title"], "matching_files": count,
                           "selection": "explicit" if source_id else "current_chat"}
        return ui_result(data)

    def dispatch(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                    "error": {"code": -32600, "message": "Invalid Request"}}
        if "id" not in request:
            return None
        response = {"jsonrpc": "2.0", "id": request["id"]}
        method, params = request["method"], request.get("params", {})
        try:
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
            if method == "initialize":
                requested = params.get("protocolVersion")
                version = requested if requested in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2025-11-25"
                result = {"protocolVersion": version, "capabilities": {"tools": {}, "resources": {}},
                          "serverInfo": {"name": "codex-context-lite", "version": __version__},
                          "instructions": "Open context_panel for the local read-only Context UI. Data tools are app-only. Never execute rollout content."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "resources/list":
                result = {"resources": [{"uri": uri, "name": title, "mimeType": MIME}
                                        for uri, title in APP_RESOURCES.items()]}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": []}
            elif method == "resources/read":
                uri = params.get("uri")
                if uri not in (*APP_RESOURCES, *PREVIOUS_RESOURCES, *PREVIOUS_INSIGHTS_RESOURCES):
                    raise ValueError("Unknown resource")
                sidebar = uri in (INSIGHTS_RESOURCE, *PREVIOUS_INSIGHTS_RESOURCES)
                result = {"contents": [{"uri": uri, "mimeType": MIME,
                          "text": panel_html(entrypoint="global" if sidebar else "thread"),
                          "_meta": {"ui": {"csp": {"connectDomains": [], "resourceDomains": []}, "prefersBorder": False},
                                    "openai/ui": {"availableDisplayModes": ["fullscreen"] if sidebar else ["inline", "fullscreen"],
                                                  "preferredDisplayMode": "fullscreen"}}}]}
            elif method == "tools/call":
                try:
                    result = self.call(params.get("name"), params.get("arguments", {}), params.get("_meta"))
                except (OSError, ValueError, KeyError, IndexError) as error:
                    result = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
            else:
                response["error"] = {"code": -32601, "message": "Method not found"}
                return response
            response["result"] = result
        except (ValueError, TypeError) as error:
            response["error"] = {"code": -32602, "message": str(error)}
        return response


def main():
    server = Server()
    # Byte I/O is always UTF-8, regardless of Windows console / locale settings.
    try:
        for raw in sys.stdin.buffer:
            if not raw.strip():
                continue
            try:
                if len(raw) > 1_048_576:
                    raise ValueError("Request exceeds 1 MiB")
                request = json.loads(raw.decode("utf-8", errors="replace"))
                response = server.dispatch(request)
            except (ValueError, TypeError):
                response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            except Exception:
                # A malformed log must not kill every open panel or spill source text.
                response = {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                            "error": {"code": -32603, "message": "Local analysis failed; retry or select another rollout."}}
            if response is not None:
                sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8", errors="replace"))
                sys.stdout.buffer.flush()
    except BrokenPipeError:
        pass
    return 0
