#!/usr/bin/env python3
"""Skill entry point: reuse the analyzer and emit aggregate-only tool output."""
import argparse
import json
import os
import sys
sys.dont_write_bytecode = True
import webbrowser
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PLUGIN_ROOT))

from cclite.cli import codex_home, configure_console, discover, prompt_input, select_session, validate_output
from cclite.parser import analyze, read_meta
from cclite.report import write_html


def main(argv=None):
    configure_console()
    parser = argparse.ArgumentParser(description='Codex Context Lite plugin runner: compact summary + offline HTML')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--last', action='store_true')
    selection.add_argument('--session', metavar='ID_OR_PATH')
    selection.add_argument('--current', action='store_true', help='Require CODEX_THREAD_ID; never silently fall back to latest')
    selection.add_argument('--list-sessions', action='store_true', help='Show up to 10 recent metadata-only candidates')
    parser.add_argument('--html', type=Path, default=Path('codex-context-report.html'))
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--prompt-input', action='store_true')
    args = parser.parse_args(argv)
    try:
        home = codex_home()
        if args.list_sessions:
            candidates = []
            for path in sorted(discover(home), key=lambda p: p.stat().st_mtime_ns, reverse=True)[:10]:
                meta = read_meta(path)
                candidates.append({'path': str(path), 'thread_id': meta.get('id'),
                                   'session_id': meta.get('session_id'), 'cwd': meta.get('cwd')})
            print(json.dumps({'selection': 'recent_candidates', 'sessions': candidates}, ensure_ascii=False))
            return 0
        selector = args.session
        if args.current:
            selector = os.environ.get('CODEX_THREAD_ID')
            if not selector:
                raise ValueError('CODEX_THREAD_ID 不可用；请用 --list-sessions 定位后传入 --session，不会自动改选最近会话。')
        source = select_session(home, selector)
        output = args.html.expanduser()
        validate_output(output, source, home)
        report = analyze(source)
        if args.prompt_input:
            report['prompt_input'] = prompt_input(report)
        write_html(report, output)
        result = {
            'selection': 'current_thread' if args.current else 'explicit_session' if selector else 'latest_file',
            'source': str(source), 'thread_id': report['meta'].get('id'),
            'session_id': report['meta'].get('session_id'),
            'html': str(output.resolve()), 'summary': report['summary'],
            'warnings': report['warnings'],
            'classification_note': '≈ estimate · 估算值，非官方分类统计',
        }
        if args.prompt_input:
            result['prompt_input'] = {'status': report['prompt_input']['status'], 'note': report['prompt_input']['note']}
        if args.open:
            try:
                result['browser_launch_requested'] = bool(webbrowser.open(output.resolve().as_uri()))
            except (OSError, webbrowser.Error):
                result['browser_launch_requested'] = False
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
