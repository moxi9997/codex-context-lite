import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.build_plugin import build, FILES

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests' / 'fixtures' / '中文 路径' / 'duplicate CRLF.jsonl'


class PluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='context-plugin-test-')
        cls.root = Path(cls.temp.name)
        cls.result = build(cls.root / 'build')
        cls.extracted = cls.root / '独立 解压路径'
        with zipfile.ZipFile(cls.result['archive']) as archive:
            cls.names = archive.namelist()
            archive.extractall(cls.extracted)
        cls.plugin = cls.extracted / 'codex-context-lite-marketplace' / 'plugins' / 'codex-context-lite'
        cls.runner = cls.plugin / 'skills' / 'context-report' / 'scripts' / 'run_report.py'
        cls.work = cls.root / '工作 目录'
        cls.work.mkdir()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_plugin(self, *args, env=None):
        environ = os.environ.copy()
        environ.pop('CODEX_THREAD_ID', None)
        environ['CODEX_HOME'] = str(self.root / 'fake-home')
        if env:
            environ.update(env)
        return subprocess.run([sys.executable, str(self.runner), *map(str, args)],
                              cwd=self.work, env=environ, capture_output=True, timeout=30)

    def test_archive_allowlist_excludes_real_reports_and_logs(self):
        prefix = 'codex-context-lite-marketplace/plugins/codex-context-lite/'
        actual = {x[len(prefix):] for x in self.names if x.startswith(prefix)}
        self.assertEqual(actual, set(FILES))
        self.assertFalse(any(x.endswith('.jsonl') or '/reports/' in x or '__pycache__' in x for x in self.names))
        self.assertEqual(len(self.names), len(FILES) + 2)

    def test_extracted_plugin_runs_independently_with_compact_output(self):
        out = self.work / '中文 report.html'
        proc = self.run_plugin('--session', FIXTURE, '--html', out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.decode('utf-8'))
        self.assertEqual(data['summary']['requests'], 1)
        self.assertEqual(data['selection'], 'explicit_session')
        self.assertTrue(out.is_file())
        self.assertNotIn('SYNTHETIC BASE', proc.stdout.decode('utf-8'))
        self.assertNotIn('items', data)
        self.assertNotIn('preview', proc.stdout.decode('utf-8'))
        self.assertLess(len(proc.stdout), 4000)

    def test_packaged_cli_reads_crlf_and_partial_utf8_from_a_unicode_workdir(self):
        source = self.work / '中文 会话.jsonl'
        raw = FIXTURE.read_bytes()
        self.assertIn(b'\r\n', raw)
        source.write_bytes(raw)
        cmd = [sys.executable, '-B', str(self.plugin / 'codex_context_lite.py'), '--session', source.name]
        env = dict(os.environ, CODEX_HOME=str(self.root / '只读 home'))
        run = subprocess.run(cmd + ['--json'], cwd=self.work, env=env, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout.decode('utf-8'))
        self.assertEqual(report['summary']['requests'], 1)
        self.assertGreaterEqual(report['diagnostics']['bad_lines'], 1)
        self.assertIn('测试 用户', report['meta']['cwd'])
        run = subprocess.run(cmd + ['--html', '离线 CLI.html'], cwd=self.work, env=env, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        page = (self.work / '离线 CLI.html').read_bytes()
        self.assertNotIn(b'\r\n', page)
        self.assertIn('命令与文件历史', page.decode('utf-8'))
        self.assertEqual(source.read_bytes(), raw)

    def test_current_chat_does_not_fall_back(self):
        proc = self.run_plugin('--current')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('CODEX_THREAD_ID', json.loads(proc.stderr.decode('utf-8'))['error'])

    def test_current_thread_and_metadata_listing(self):
        home = self.root / 'current-home'
        day = home / 'sessions' / '2026' / '01' / '01'
        day.mkdir(parents=True, exist_ok=True)
        path = day / 'rollout-test.jsonl'
        path.write_bytes(FIXTURE.read_bytes())
        env = {'CODEX_HOME': str(home), 'CODEX_THREAD_ID': 'thread-1'}
        proc = self.run_plugin('--current', '--html', self.work / 'current.html', env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.decode('utf-8'))
        self.assertEqual(data['thread_id'], 'thread-1')
        self.assertEqual(data['selection'], 'current_thread')
        listing = self.run_plugin('--list-sessions', env=env)
        data = json.loads(listing.stdout.decode('utf-8'))
        self.assertEqual(len(data['sessions']), 1)
        self.assertNotIn('base_instructions', data['sessions'][0])

    def test_plugin_cannot_write_report_inside_codex_home(self):
        home = self.root / 'protected-home'
        home.mkdir(exist_ok=True)
        proc = self.run_plugin('--session', FIXTURE, '--html', home / 'report.html', env={'CODEX_HOME': str(home)})
        self.assertEqual(proc.returncode, 1)
        self.assertFalse((home / 'report.html').exists())

    def test_mcp_launchers_are_portable_and_explicitly_forward_home(self):
        mac = build(self.root / 'mac-bundle', 'macos')
        windows = build(self.root / 'win-bundle', 'windows')
        for result, command, args in [(mac, 'python3', ['-B','codex_context_mcp.py']),
                                      (windows, 'py', ['-3','-B','codex_context_mcp.py'])]:
            config_path = Path(result['marketplace']) / 'plugins' / 'codex-context-lite' / '.mcp.json'
            config = json.loads(config_path.read_text(encoding='utf-8'))['mcpServers']['context-lite']
            self.assertEqual(config, {'command':command,'args':args,'cwd':'.','env_vars':['CODEX_HOME']})

    def test_extracted_mcp_server_can_handshake_without_source_repo(self):
        request = {'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}}
        env = dict(os.environ, CODEX_HOME=str(self.root/'unwritten-home'))
        result = subprocess.run([sys.executable,'-B',str(self.plugin/'codex_context_mcp.py')],cwd=self.work,env=env,
                                input=(json.dumps(request)+'\n').encode(),capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['result']['serverInfo']['name'],'codex-context-lite')
        self.assertFalse((self.plugin/'cclite'/'__pycache__').exists())
        self.assertFalse((self.root/'unwritten-home').exists())


if __name__ == '__main__':
    unittest.main()
