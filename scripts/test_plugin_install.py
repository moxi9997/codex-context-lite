#!/usr/bin/env python3
"""Optional native Codex installation check, exclusively in a temporary home."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite.cli import command_for, decode_output


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--marketplace', type=Path, default=ROOT / 'dist' / 'codex-context-lite-marketplace')
    p.add_argument('--out', type=Path, default=ROOT / 'reports' / 'plugin-check.json')
    args = p.parse_args()
    executable = shutil.which('codex')
    if not executable:
        print('codex unavailable: skipped native installation check')
        return 0
    with tempfile.TemporaryDirectory(prefix='context-plugin-install-') as tmp:
        base = Path(tmp)
        home = base / 'isolated-codex-home'
        home.mkdir()
        (home / 'config.toml').write_text('[analytics]\nenabled = false\n[feedback]\nenabled = false\n', encoding='utf-8')
        env = os.environ.copy()
        env['CODEX_HOME'] = str(home)
        env.pop('OPENAI_API_KEY', None)
        def run(arguments):
            result = subprocess.run(command_for(executable, arguments), env=env, cwd=base,
                                    capture_output=True, timeout=30,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode:
                raise RuntimeError(decode_output(result.stderr))
            return json.loads(decode_output(result.stdout))
        market = run(['plugin', 'marketplace', 'add', str(args.marketplace.resolve()), '--json'])
        installed = run(['plugin', 'add', 'codex-context-lite@codex-context-lite-local', '--json'])
        prompt = run(['debug', 'prompt-input', 'hello'])
        material = json.dumps(prompt, ensure_ascii=False)
        found = 'context-report' in material and 'Analyze local Codex rollout JSONL' in material
        if not found:
            raise AssertionError('Installed skill was not discovered in local prompt-input')
        runner = Path(installed['installedPath']) / 'skills' / 'context-report' / 'scripts' / 'run_report.py'
        proc = subprocess.run([sys.executable, str(runner), '--session', str(ROOT / 'tests' / 'fixtures' / '中文 路径' / 'duplicate CRLF.jsonl'), '--html', str(base / 'report.html')],
                              env=env, cwd=base, capture_output=True, timeout=30)
        if proc.returncode:
            raise RuntimeError(decode_output(proc.stderr))
        summary = json.loads(decode_output(proc.stdout))
        assert summary['summary']['requests'] == 1
        assert (base / 'report.html').is_file()
        result = {'scope': 'temporary CODEX_HOME only; removed after test',
                  'real_codex_home_installation': False,
                  'marketplace_name': market['marketplaceName'],
                  'plugin_id': installed['pluginId'], 'version': installed['version'],
                  'skill_discovered': found, 'installed_runner_requests': summary['summary']['requests'],
                  'installed_runner_html': True}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
