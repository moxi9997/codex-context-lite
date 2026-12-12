"""Pure local independent session stars, tags and review notes store (~/.codex-context-notes.json).

NEVER touches CODEX_HOME, rollout files, or Codex configuration.
"""
import json
import os
import shutil
import tempfile
import time
from pathlib import Path


def get_notes_path(env=None):
    src = os.environ if env is None else env
    custom = str(src.get("CODEX_CONTEXT_NOTES") or "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return Path.home() / ".codex-context-notes.json"


def _normalize_tags(raw):
    if isinstance(raw, str):
        items = raw.replace("，", ",").split(",")
    elif isinstance(raw, (list, tuple)):
        items = raw
    else:
        items = ()
    seen = set()
    out = []
    for item in items:
        clean = str(item or "").strip().lstrip("#")[:32]
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if len(out) >= 12:
            break
    return out


def _normalize_entry(raw):
    src = raw if isinstance(raw, dict) else {}
    starred = bool(src.get("starred"))
    tags = _normalize_tags(src.get("tags"))
    note = str(src.get("note") or "").strip()[:2000]
    try:
        updated_at = int(src.get("updated_at") or 0) or int(time.time())
    except (TypeError, ValueError):
        updated_at = int(time.time())
    return {"starred": starred, "tags": tags, "note": note, "updated_at": updated_at}


def load_notes_store(notes_path=None):
    path = Path(notes_path) if notes_path else get_notes_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        sessions = {}
        if isinstance(raw, dict) and isinstance(raw.get("sessions"), dict):
            for cid, entry in raw["sessions"].items():
                key = str(cid or "").strip()
                if not key:
                    continue
                norm = _normalize_entry(entry)
                if norm["starred"] or norm["tags"] or norm["note"]:
                    sessions[key] = norm
        return {"version": 1, "sessions": sessions}
    except (OSError, ValueError, TypeError):
        return {"version": 1, "sessions": {}}


def get_session_note(session_key, notes_path=None):
    key = str(session_key or "").strip()
    if not key:
        return {"starred": False, "tags": [], "note": "", "updated_at": 0}
    store = load_notes_store(notes_path)
    return store["sessions"].get(key, {"starred": False, "tags": [], "note": "", "updated_at": 0})


def save_session_note(session_key, *, starred=None, tags=None, note=None, notes_path=None):
    key = str(session_key or "").strip()
    if not key or len(key) > 160:
        raise ValueError("无效的会话标识")
    path = Path(notes_path) if notes_path else get_notes_path()
    store = load_notes_store(path)
    prev = store["sessions"].get(key, {"starred": False, "tags": [], "note": "", "updated_at": 0})
    next_entry = _normalize_entry({
        "starred": prev["starred"] if starred is None else bool(starred),
        "tags": prev["tags"] if tags is None else tags,
        "note": prev["note"] if note is None else note,
        "updated_at": int(time.time()),
    })
    if not (next_entry["starred"] or next_entry["tags"] or next_entry["note"]):
        store["sessions"].pop(key, None)
        saved = {"starred": False, "tags": [], "note": "", "updated_at": 0}
    else:
        store["sessions"][key] = next_entry
        saved = next_entry

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=".cclite-notes-", suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps(store, ensure_ascii=False, indent=2) + "\n")
        try:
            os.replace(tmp, path)
            tmp = None
        except OSError:
            shutil.copyfile(tmp, path)
            tmp.unlink(missing_ok=True)
            tmp = None
    finally:
        if tmp and tmp.exists():
            tmp.unlink(missing_ok=True)
    return {"ok": True, "session_key": key, "entry": saved}


def list_noted_sessions(*, starred_only=False, tag="", notes_path=None):
    store = load_notes_store(notes_path)
    needle = str(tag or "").strip().lstrip("#").lower()
    out = []
    for key, entry in store["sessions"].items():
        if starred_only and not entry["starred"]:
            continue
        if needle and not any(t.lower() == needle for t in entry["tags"]):
            continue
        out.append({"session_key": key, **entry})
    out.sort(key=lambda row: row.get("updated_at", 0), reverse=True)
    return out
