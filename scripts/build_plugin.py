#!/usr/bin/env python3
"""Build an offline local marketplace with an explicit, private-data-free allowlist."""
import argparse
import base64
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = 'codex-context-lite-local'
GITHUB_REPO = 'moxi9997/codex-context-lite'
FILES = (
    '.codex-plugin/plugin.json', '.mcp.json',
    'codex_context_lite.py', 'codex_context_mcp.py',
    'cclite/__init__.py', 'cclite/cli.py', 'cclite/ops.py', 'cclite/parser.py', 'cclite/speed.py', 'cclite/residency.py', 'cclite/coldstart.py', 'cclite/health.py', 'cclite/redact.py', 'cclite/updater.py', 'cclite/fleet.py', 'cclite/config.py', 'cclite/burn.py', 'cclite/notes.py', 'cclite/report.py', 'cclite/report.html',
    'cclite/report.css', 'cclite/report.js', 'cclite/activity.py', 'cclite/activity.js', 'cclite/retries.py',
    'cclite/snippet.py', 'cclite/snippet.html', 'cclite/snippet.js',
    'cclite/live.py', 'cclite/mcp.py', 'cclite/panel.js', 'cclite/insights.py', 'cclite/insights.js', 'cclite/lookup.py',
    'cclite/explore.js', 'cclite/diagnostics.js', 'cclite/navigation.js', 'cclite/i18n.js', 'cclite/phases.js', 'cclite/trace.py', 'cclite/comparison.py',
    'skills/context-report/SKILL.md', 'skills/context-report/agents/openai.yaml',
    'skills/context-report/scripts/run_report.py',
)


def build(out_dir, platform=None):
    platform = platform or ('windows' if sys.platform == 'win32' else 'macos')
    if platform not in ('macos', 'windows'):
        raise ValueError('platform must be macos or windows')
    out_dir = Path(out_dir).expanduser().resolve()
    homes = [Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser().resolve(), (Path.home() / '.codex').resolve()]
    if any(out_dir == home or home in out_dir.parents for home in homes):
        raise ValueError('Plugin build output must not be inside Codex home')
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    bundle_name = 'codex-context-lite-marketplace'
    archive = out_dir / ('codex-context-lite-plugin-' + manifest['version'] + '-' + platform + '.zip')
    with tempfile.TemporaryDirectory(prefix='context-plugin-build-') as tmp:
        base = Path(tmp) / bundle_name
        plugin = base / 'plugins' / manifest['name']
        for name in FILES:
            source = ROOT / Path(name)
            if source.is_symlink() or not source.is_file():
                raise ValueError('Expected regular source file: ' + name)
            target = plugin / Path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        config = {'mcpServers': {'context-lite': {
            'command': 'py' if platform == 'windows' else 'python3',
            'args': (['-3'] if platform == 'windows' else []) + ['-B', 'codex_context_mcp.py'],
            'cwd': '.',
            'env_vars': ['CODEX_HOME'],
        }}}
        with (plugin / '.mcp.json').open('w', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(config, indent=2) + '\n')
        market = base / '.agents' / 'plugins'
        market.mkdir(parents=True)
        (market / 'marketplace.json').write_text(json.dumps({
            'name': MARKETPLACE,
            'owner': {'name': 'Local'},
            'plugins': [{'name': manifest['name'], 'source': './' + (Path('plugins') / manifest['name']).as_posix(),
                         'description': manifest['description']}],
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        shutil.copyfile(ROOT / 'PLUGIN.md', base / 'INSTALL.md')
        # Only the declared build files are copied; never walk the user's repo.
        for source in sorted(base.rglob('*')):
            if source.is_file():
                target = out_dir / bundle_name / source.relative_to(base)
                if out_dir not in target.resolve().parents:
                    raise ValueError('Build path escapes output directory: ' + str(target))
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink():
                    raise ValueError('Refusing to overwrite symlink: ' + str(target))
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                    staged = Path(stream.name)
                    stream.write(source.read_bytes())
                os.replace(staged, target)
        if archive.is_symlink() or out_dir not in archive.resolve().parents:
            raise ValueError('Unsafe archive destination')
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for source in sorted(base.rglob('*')):
                if source.is_file():
                    z.write(source, arcname=(Path(bundle_name) / source.relative_to(base)).as_posix())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix('.zip.sha256').write_text(digest + '  ' + archive.name + '\n', encoding='utf-8')
    return {'platform': platform, 'marketplace': str(out_dir / bundle_name), 'archive': str(archive), 'sha256': digest}


def build_release(out_dir, tag=None, notes=''):
    """Build macOS/Windows ZIPs, cross-platform hot-update bundle (.json.gz) and manifest.json."""
    out_dir = Path(out_dir).expanduser().resolve()
    # Build the current host platform second so out_dir/codex-context-lite-marketplace matches this OS.
    if sys.platform == 'win32':
        mac = build(out_dir, 'macos')
        win = build(out_dir, 'windows')
    else:
        win = build(out_dir, 'windows')
        mac = build(out_dir, 'macos')
    manifest_src = json.loads((ROOT / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    version = str(manifest_src['version']).lstrip('vV').strip()
    release_tag = tag or f'v{version}'
    bundle_files = {}
    for name in FILES:
        if name == '.mcp.json':
            continue  # Preserve platform-specific launcher on hot-update
        source = ROOT / Path(name)
        if source.is_symlink() or not source.is_file():
            raise ValueError('Expected regular source file: ' + name)
        raw = source.read_bytes()
        bundle_files[name] = {
            'sha256': hashlib.sha256(raw).hexdigest(),
            'base64': base64.b64encode(raw).decode('ascii'),
        }
    bundle_payload = json.dumps(
        {'format': 1, 'repo': GITHUB_REPO, 'version': version, 'files': bundle_files},
        ensure_ascii=False, sort_keys=True, separators=(',', ':')
    ).encode('utf-8')
    bundle_gz = gzip.compress(bundle_payload, compresslevel=9, mtime=0)
    bundle_name = 'codex-context-lite-bundle.json.gz'
    bundle_path = out_dir / bundle_name
    bundle_path.write_bytes(bundle_gz)
    bundle_sha = hashlib.sha256(bundle_gz).hexdigest()
    bundle_path.with_name(bundle_name + '.sha256').write_text(bundle_sha + '  ' + bundle_name + '\n', encoding='utf-8')

    base_url = f'https://github.com/{GITHUB_REPO}/releases/download/{release_tag}'
    mac_name = Path(mac['archive']).name
    win_name = Path(win['archive']).name
    release_manifest = {
        'version': version,
        'tag': release_tag,
        'published_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'notes': notes,
        'bundle_url': f'{base_url}/{bundle_name}',
        'bundle_sha256': bundle_sha,
        'macos_zip_url': f'{base_url}/{mac_name}',
        'macos_zip_sha256': mac['sha256'],
        'windows_zip_url': f'{base_url}/{win_name}',
        'windows_zip_sha256': win['sha256'],
        'html_url': f'https://github.com/{GITHUB_REPO}/releases/tag/{release_tag}',
        'files_count': len(bundle_files),
    }
    manifest_path = out_dir / 'manifest.json'
    manifest_path.write_text(json.dumps(release_manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {
        'version': version,
        'tag': release_tag,
        'macos': mac,
        'windows': win,
        'bundle': str(bundle_path),
        'bundle_sha256': bundle_sha,
        'manifest': str(manifest_path),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out-dir', type=Path, default=ROOT / 'dist')
    parser.add_argument('--platform', choices=['macos', 'windows'])
    parser.add_argument('--release', action='store_true', help='Build macOS/Windows ZIPs, hot-update bundle and manifest.json')
    parser.add_argument('--tag', default='', help='Release tag for manifest URLs (default: v<version>)')
    parser.add_argument('--notes', default='', help='Optional release notes stored in manifest.json')
    args = parser.parse_args()
    if args.release:
        print(json.dumps(build_release(args.out_dir, tag=args.tag or None, notes=args.notes), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(build(args.out_dir, args.platform), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
