"""Small, body-free records for comparing two user-selected sessions."""
import re
import shlex
from pathlib import PurePosixPath, PureWindowsPath

from .retries import command_key, observed_ms, starts_after


def task_metrics():
    return {"commands": 0, "identified": 0, "retries": 0, "uncertain_retries": 0,
            "ended_turns": 0, "timed_turns": 0, "duration_ms": 0, "tests": {}}


def add_task_metrics(target, other):
    for key in ("commands", "identified", "retries", "uncertain_retries", "ended_turns", "timed_turns", "duration_ms"):
        target[key] += other.get(key, 0)
    for key, test in other.get("tests", {}).items():
        previous = target["tests"].get(key)
        if previous is None or previous["line"] < test["line"]:
            target["tests"][key] = test


def test_runner(command):
    """Label direct test invocations only. The digest always uses the original argv."""
    args = command
    shells = {"sh", "bash", "zsh", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}
    if (isinstance(args, list) and len(args) == 3 and all(isinstance(arg, str) for arg in args)
            and PureWindowsPath(args[0]).name.lower() in shells and args[1].lower() in ("-c", "-lc", "/c", "-command")):
        args = args[2]
    if isinstance(args, str):
        if any(char in args for char in ";&|\n\r$<>()*?%\x60#!^"):
            return None
        try:
            args = shlex.split(args, posix=False)
        except ValueError:
            return None
        args = [arg.strip("\"'") for arg in args]
    if not isinstance(args, list) or not args or not all(isinstance(arg, str) for arg in args):
        return None
    if any(arg in ("--help", "-h", "--version", "--collect-only", "--co", "--list-tests", "--listTests") for arg in args):
        return None
    program = PureWindowsPath(args[0]).name.lower().removesuffix(".exe").removesuffix(".cmd")
    rest = args[1:]
    if program in ("pytest", "py.test"):
        return "pytest"
    if program in ("python", "python3", "py"):
        while rest and rest[0] in ("-3", "-B", "-I", "-u"):
            rest = rest[1:]
        if len(rest) >= 2 and rest[0] == "-m" and rest[1] in ("pytest", "unittest"):
            return rest[1]
        if rest and PureWindowsPath(rest[0]).name == "selftest.py":
            return "selftest.py"
    if program in ("gradle", "gradlew", "gradlew.bat"):
        target = next((arg for arg in rest if not arg.startswith("-")), "")
        if re.fullmatch(r"(?::(?:[\w.-]+:)*)?(?:test(?:[A-Z]\w*UnitTest)?|connected(?:[A-Z]\w*)?AndroidTest)", target):
            return "Gradle test"
    if program in ("go", "cargo", "dotnet", "npm", "pnpm", "yarn", "mvn", "mvnw"):
        if rest[:1] == ["test"] or program in ("npm", "pnpm", "yarn") and rest[:2] == ["run", "test"]:
            return program + " test"
    return None


class CommandEvidence:
    def __init__(self):
        self.root = None
        self.turn_dirs = {}
        self.pending_failures = {}
        self.starts = {}

    def completed(self, payload, item, turn, line, timestamp, status, exit_code):
        delta = {"commands": 1}
        identity = item.get("id")
        started = self.starts.pop((turn, identity), None) if isinstance(identity, str) else None
        command = item.get("command")
        if command is None and started:
            command = started[1]
        base = self.turn_dirs.get(turn) or self.root
        cwd = item.get("cwd") or (started[2] if started else None) or base
        if not isinstance(cwd, str):
            return delta
        windows = PureWindowsPath(cwd).drive or (not PurePosixPath(cwd).is_absolute() and base and PureWindowsPath(base).drive)
        path_type = PureWindowsPath if windows else PurePosixPath
        path = path_type(cwd)
        if not path.is_absolute() and base:
            path = path_type(base) / path
        if not path.is_absolute():
            return delta
        key = command_key(str(path), command)
        if key is None:
            return delta
        delta["identified"] = 1
        start_ms, end_ms = payload.get("started_at_ms"), payload.get("completed_at_ms")
        timed = type(start_ms) is int and type(end_ms) is int and 0 <= start_ms <= end_ms
        run = {"result_line": line}
        if timed:
            run.update(start_ms=start_ms, end_ms=end_ms)
        else:
            observed = observed_ms(timestamp)
            if observed is not None:
                run["end_ms"] = observed
        if started:
            run["start_line"] = started[0]
        prior = self.pending_failures.get(key)
        if prior:
            if starts_after(run, prior):
                delta["retries"] = 1
                delta["retry_of"] = prior["result_line"]
                del self.pending_failures[key]
            elif (not timed or "end_ms" not in prior) and not started:
                delta["uncertain_retries"] = 1
                delta["uncertain_of"] = prior["result_line"]
        if status == "failed":
            self.pending_failures[key] = run
        label = test_runner(command)
        if label:
            # Compare the same invocation from corresponding project subdirectories.
            scope = str(path)
            if self.root and path.is_relative_to(path_type(self.root)):
                scope = ["project", path.relative_to(path_type(self.root)).as_posix()]
            test_id = command_key(scope, command)
            if status == "completed" and exit_code is None and item.get("status") not in ("success", "succeeded"):
                status = None
            delta["tests"] = {test_id: {"label": label, "status": status, "exit_code": exit_code, "line": line}}
        return delta
