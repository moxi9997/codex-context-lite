#!/usr/bin/env python3
"""Run optional real-file acceptance without embedding any user's absolute path."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite.parser import analyze


def prefix_digest(stream, length, copy_to=None):
    digest = hashlib.sha256()
    remaining = length
    while remaining:
        chunk = stream.read(min(remaining, 1 << 20))
        if not chunk:
            raise ValueError('Rollout was truncated during acceptance')
        digest.update(chunk)
        if copy_to is not None:
            copy_to.write(chunk)
        remaining -= len(chunk)
    return digest.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('session', type=Path)
    p.add_argument('--out-dir', type=Path, default=ROOT / 'reports')
    p.add_argument('--historical-checkpoint', action='store_true', help='Find and verify the supplied historical total 758619941')
    args = p.parse_args()
    args.out_dir = args.out_dir.resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='context-snapshot-') as tmp:
        source = Path(tmp) / args.session.name
        with args.session.open('rb') as original, source.open('xb') as dest:
            before = os.fstat(original.fileno())
            digest = prefix_digest(original, before.st_size, dest)
        result = measure(args, source)
        with args.session.open('rb') as original:
            if prefix_digest(original, before.st_size) != digest:
                raise ValueError('Original rollout prefix changed during acceptance')
            after = os.fstat(original.fileno())
        result['source_unchanged'] = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        result['snapshot'] = {'bytes': before.st_size, 'sha256': digest, 'source_prefix_verified': True,
                              'appended_bytes': after.st_size - before.st_size}
    (args.out_dir / 'acceptance.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


def measure(args, source):
    command = [sys.executable, str(ROOT / 'codex_context_lite.py'), '--session', source.name, '--no-color']
    start = time.perf_counter()
    proc = subprocess.run(command + ['--json'], cwd=source.parent, capture_output=True, timeout=60)
    json_seconds = time.perf_counter() - start
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode('utf-8', errors='replace'))
    report = json.loads(proc.stdout.decode('utf-8'))
    out = args.out_dir / 'context-report.html'
    start = time.perf_counter()
    proc = subprocess.run(command + ['--html', str(out)], cwd=source.parent, capture_output=True, timeout=60)
    html_seconds = time.perf_counter() - start
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode('utf-8', errors='replace'))
    (args.out_dir / 'terminal.txt').write_text(proc.stdout.decode('utf-8'), encoding='utf-8')
    result = {'platform': sys.platform, 'python': sys.version.split()[0], 'summary': report['summary'],
              'diagnostics': report['diagnostics'], 'json_cli_seconds': json_seconds,
              'html_cli_seconds': html_seconds, 'html_bytes': out.stat().st_size,
              'html': str(out.resolve())}
    if args.historical_checkpoint:
        # Write a read-only source prefix to a temporary test file. Never truncate source.
        with tempfile.TemporaryDirectory(prefix='context-acceptance-') as tmp:
            prefix = Path(tmp) / 'historical.jsonl'
            found = False
            with source.open(encoding='utf-8', errors='replace') as inp, prefix.open('w', encoding='utf-8', newline='\n') as dest:
                for n, line in enumerate(inp, 1):
                    dest.write(line)
                    try:
                        e = json.loads(line.strip())
                    except json.JSONDecodeError:
                        continue
                    info = e.get('payload', {}).get('info') or {}
                    if e.get('type') == 'event_msg' and info.get('total_token_usage', {}).get('total_tokens') == 758619941:
                        found = True
                        break
            if not found:
                raise AssertionError('Historical checkpoint not found')
            historic = analyze(prefix)
            s = historic['summary']
            expected = {'turn_context_records':136, 'turns':113, 'metered_turns':113, 'response_ids':5008, 'requests':5008, 'tool_calls':4873, 'compactions':24}
            for key, value in expected.items():
                assert s[key] == value, (key, s[key], value)
            assert s['peak']['input_tokens'] == 448590
            assert s['peak']['window'] == 475000
            assert s['totals'] == {'input_tokens':756505569, 'cached_input_tokens':749959680, 'output_tokens':2114372, 'reasoning_output_tokens':780648, 'total_tokens':758619941}
            result['historical_checkpoint'] = {'line':n, 'summary':s, 'passed':True}
    return result


if __name__ == '__main__':
    main()
