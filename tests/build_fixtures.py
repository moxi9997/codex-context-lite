"""Rebuild small synthetic fixtures; never reads real Codex data."""
import json
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures"


def event(kind, payload, second=0):
    return {"timestamp": "2026-01-01T00:00:%02d.125Z" % second, "type": kind, "payload": payload}


def u(inp=100, cache=40, out=20, reasoning=5):
    return dict(input_tokens=inp, cached_input_tokens=cache, output_tokens=out,
                reasoning_output_tokens=reasoning, total_tokens=inp + out)


def tc(last=None, total=None, window=1000):
    return event("event_msg", {"type": "token_count", "info": {
        "last_token_usage": last or u(), "total_token_usage": total or u(),
        "model_context_window": window}}, 5)


def record(rid="r1", turn="t1", value=None):
    return event("token_usage_record", {"response_id": rid, "turn_id": turn, "usage": value or u()}, 4)


def context(turn="t1", model="test-model"):
    return event("turn_context", {"turn_id": turn, "model": model, "cwd": r"C:\Users\测试 用户\项目"}, 1)


def timed_reply(key, tokens, start_ms, end_ms, turn="t1", text="合成回复"):
    return event("event_msg", {"type":"item_completed", "turn_id":turn,
                 "item":{"type":"AgentMessage", "id":key, "content":[{"text":text}]},
                 "content_token_count":tokens, "started_at_ms":start_ms, "completed_at_ms":end_ms}, 5)


def message(role, text):
    return event("response_item", {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}, 2)


BASE = "SYNTHETIC BASE INSTRUCTIONS · 非真实日志 " * 30
META = event("session_meta", {"id": "thread-1", "session_id": "session-1", "cwd": r"C:\Users\测试 用户\项目", "base_instructions": {"text": BASE}, "cli_version": "fixture"})


def save(name, records, crlf=False, tail=b""):
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    sep = b"\r\n" if crlf else b"\n"
    path.write_bytes(sep.join(json.dumps(x, ensure_ascii=False).encode("utf-8") for x in records) + (sep if records else b"") + tail)


def compaction_comparison_events():
    kept = message("user", "保留的书签")["payload"]
    summary = {"type":"compaction", "content":[], "summary":[{"text":"可见摘要。"*100+"摘要结尾"}]}
    opaque = {"type":"compaction", "encrypted_content":"fixture-ciphertext-never-export"}
    first = event("compacted", {"turn_id":"a", "compaction_response_id":"compression-only",
                                "replacement_history":[kept, summary, opaque]})
    second = event("compacted", {"turn_id":"a", "replacement_history":[kept, summary]})
    return [META, context("a","model-a"), event("response_item", kept), event("response_item", kept),
            message("assistant","原记录。" * 100 + "旧记录末尾"), record("a1","a",u(400)), tc(u(400),u(400),1000),
            context("b","model-b"), tc(u(520),u(920),2000), record("compression-only","a",u(1900)), first,
            message("assistant","两次压缩之间的新消息"), record("late-b","b",u(520)), second,
            context("a","model-a"), message("user","第二次压缩后的消息"), record("a2","a",u(150)),
            tc(u(150),u(1070),1000)]


def tool_window_events():
    def call(key, name):
        return {"type": "function_call", "name": name, "call_id": key, "arguments": '{"cmd":"fixture ' + key + '"}'}
    def result(key, text):
        return {"type": "function_call_output", "call_id": key, "output": text}
    text = "共享的工具结果。" * 60
    first, output = call("alpha", "read"), result("alpha", text + "完整 A")
    return [
        META, event("event_msg", {"type":"task_started", "turn_id":"a"}), context("a", "model-a"),
        event("response_item", first), event("response_item", output),
        record("pre", "a", u(850, 800, 5)), tc(u(850, 800, 5), u(850, 800, 5)),
        event("compacted", {"replacement_history":[first, output]}),
        record("post", "a", u(100, 80, 6)), tc(u(100, 80, 6), u(950, 880, 11)),
        event("response_item", call("beta", "read-again")), event("response_item", result("beta", text + "完整 A")),
        event("response_item", call("gamma", "different")), event("response_item", result("gamma", text + "完整 B")),
        record("half", "a", u(550, 300, 7)), tc(u(550, 300, 7), u(1500, 1180, 18)),
        record("hit", "a", u(810, 600, 9)), tc(u(810, 600, 9), u(2310, 1780, 27)),
        event("event_msg", {"type":"task_started", "turn_id":"b"}), context("b", "model-b"),
        event("response_item", call("pending-a", "index-files"), 20),
        event("response_item", call("pending-b", "check-files"), 22),
        event("token_usage_record", {"turn_id":"b", "model":"model-b", "response_id":"b", "usage":u(420, 100, 30)}, 25),
        event("event_msg", {"type":"token_count", "turn_id":"b", "info":{"last_token_usage":u(420, 100, 30),
              "total_token_usage":u(2730, 1880, 57), "model_context_window":2000}}, 26),
    ]


def command_retry_events():
    cwd = META["payload"]["cwd"]
    command = ["probe", "--file", "稿 本"]

    def run(key, start, end, code, *, args=command, folder=cwd, status=None, turn="t1"):
        item = {"type":"CommandExecution", "id":key, "command":args, "cwd":folder, "exit_code":code,
                "status":status, "aggregated_output":"fixture result " + key}
        payload = {"type":"item_completed", "turn_id":turn, "item":item}
        if start is not None:
            payload.update(started_at_ms=start, completed_at_ms=end)
        return event("event_msg", payload, 5)

    fail = run("origin", 1000, 2000, 2)
    return [META, context(), fail, fail, run("parallel", 1500, 4000, 0),
            run("other-dir", 2100, 2200, 0, folder=r"D:\另一 项目"),
            run("other-argv", 2200, 2300, 0, args=["probe", "--file", "稿", "本"]),
            context("t2"), run("again", 4100, 4200, 3, turn="t2"),
            run("success", 4200, 4300, 0, turn="t2"),
            run("cancel", 4301, 4450, -1, status="cancelled", turn="t2"),
            run("latest", 4500, 4800, 4, turn="t2"), run("missing-time", None, None, 0)]


def main():
    save("command-retries.jsonl", command_retry_events(), crlf=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    start = 1767225600000
    first = timed_reply("first", 100, start, start + 1000)
    save("output-speed.jsonl", [META, context(), first, message("assistant", "合成回复"), first,
         timed_reply("second", 200, start + 60000, start + 64000), timed_reply("missing", None, start, start + 500),
         record(), tc(), event("event_msg", {"type":"task_complete", "turn_id":"t1", "duration_ms":90000})], crlf=True)
    save("compaction-comparison.jsonl", compaction_comparison_events(), crlf=True)
    save("tool-window.jsonl", tool_window_events(), crlf=True)
    save("empty.jsonl", [])
    save("无计量 空会话.jsonl", [META, context(), message("user", "中文路径，不含计量"), event("event_msg", {"type": "turn_aborted", "turn_id": "t1"}, 3)])
    save("中文 路径/duplicate CRLF.jsonl", [META, context(), context(), message("developer", BASE), message("user", "你好"),
        event("response_item", {"type": "function_call", "name": "read_file", "call_id": "call-a", "arguments": "{}"}, 3),
        record(), record(), tc(), tc(), event("response_item", {"type": "function_call_output", "call_id": "call-a", "output": "完成"}, 6),
        event("event_msg", {"type": "task_complete", "turn_id": "t1"}, 7)], True, b'{"type":"event_msg","payload":')
    save("records_only.jsonl", [META, context(), record(), record(), record("r2", value=u(200, 100, 30, 10))])
    save("token_count_only.jsonl", [META, context(), tc(), tc(), tc(u(200, 80, 40, 10), u(300, 120, 60, 15))])
    comp=event("compacted", {"compaction_response_id": "rc", "latest_token_usage_record": {"response_id": "rc", "usage": u(900, 800, 40)}, "replacement_history": [
        {"type": "message", "role": "developer", "content": [{"text": BASE}]},
        {"type": "message", "role": "user", "content": [{"text": "retained new context"}]}]}, 7)
    zero=dict(input_tokens=0,cached_input_tokens=0,output_tokens=0,reasoning_output_tokens=0,total_tokens=70)
    save("compaction.jsonl", [META, context(), message("user", "old context"), record(), tc(), record("rc", value=u(900,800,40)), comp, tc(zero,u()), record("r2",value=u(80,40,10)),tc(u(80,40,10),u(180,80,30,10))])
    save("parallel.jsonl", [META, event("event_msg", {"type": "task_started", "turn_id": "a", "model_context_window": 1000}), context("a","model-a"),
        event("event_msg", {"type": "task_started", "turn_id": "b", "model_context_window": 2000},2), context("b","model-b"),
        event("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": "ca", "input": "x", "internal_chat_message_metadata_passthrough": {"turn_id": "a"}},3),
        record("ra","a"), event("event_msg", {"type": "turn_aborted", "turn_id": "a"},5), record("rb","b",u(200)),
        event("event_msg", {"type": "task_complete", "turn_id": "b"},6)])
    save("hostile.jsonl", [META, None, [], "garbage", event("turn_context", []), context(), message("user", '</script><script>window.PWNED=true</script>\x1b[31m'), message("developer", '<skills_instructions>Skill injection only</skills_instructions>'), message("assistant", "SKILL.md mentioned, not injection"), record(), tc()], tail=b'not json\n')


if __name__ == "__main__":
    main()
