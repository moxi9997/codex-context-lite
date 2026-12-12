import base64
import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cclite import __version__
from cclite.mcp import Server
from cclite.updater import (
    GITHUB_REPO,
    LATEST_MANIFEST_URL,
    apply_update,
    assert_trusted_url,
    check_update,
    compare_semver,
    get_local_version,
    sanitize_rel_path,
    sha256_hex,
)
from scripts.build_plugin import build_release


def _make_bundle(version, files_map, *, repo=GITHUB_REPO, corrupt_file=None):
    files = {}
    for rel, content in files_map.items():
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        digest = sha256_hex(raw)
        if corrupt_file == rel:
            digest = "0" * 64
        files[rel] = {"sha256": digest, "base64": base64.b64encode(raw).decode("ascii")}
    payload = json.dumps({"format": 1, "repo": repo, "version": version, "files": files}).encode("utf-8")
    gz = gzip.compress(payload, mtime=0)
    return gz, sha256_hex(gz)


class UpdaterSecurityTests(unittest.TestCase):
    def test_compare_semver_and_url_allowlist(self):
        self.assertEqual(compare_semver("v0.7.0", "0.7.0"), 0)
        self.assertEqual(compare_semver("0.7.1", "0.7.0"), 1)
        self.assertEqual(compare_semver("0.6.9", "0.7.0"), -1)
        self.assertEqual(compare_semver("1.0", "0.9.9"), 1)

        self.assertTrue(assert_trusted_url(LATEST_MANIFEST_URL).startswith("https://github.com/"))
        for bad in (
            "http://github.com/moxi9997/codex-context-lite",
            "https://evil.example.com/manifest.json",
            "file:///etc/passwd",
            "",
        ):
            with self.assertRaises(ValueError):
                assert_trusted_url(bad)

    def test_sanitize_rel_path_blocks_traversal_and_preserves_mcp_json(self):
        with tempfile.TemporaryDirectory(prefix="cclite-path-") as tmp:
            root = Path(tmp)
            self.assertIsNone(sanitize_rel_path(".mcp.json", root))
            norm, target = sanitize_rel_path("cclite/cli.py", root)
            self.assertEqual(norm, "cclite/cli.py")
            self.assertEqual(target, (root / "cclite" / "cli.py").resolve())
            for bad in ("../escape.py", "/etc/passwd", "C:\\Windows\\a.py", ".git/config", "a/../b.py", "bad\x00name"):
                with self.assertRaises(ValueError):
                    sanitize_rel_path(bad, root)

    def test_release_bundle_build_and_hot_update_with_preserved_mcp_json(self):
        with tempfile.TemporaryDirectory(prefix="cclite-rel-") as tmp:
            tmp_path = Path(tmp)
            release = build_release(tmp_path / "dist", tag=f"v{__version__}", notes="Test release")
            manifest_bytes = Path(release["manifest"]).read_bytes()
            bundle_bytes = Path(release["bundle"]).read_bytes()
            manifest = json.loads(manifest_bytes.decode("utf-8"))
            self.assertEqual(manifest["version"], __version__)
            self.assertEqual(manifest["bundle_sha256"], sha256_hex(bundle_bytes))
            unpacked = json.loads(gzip.decompress(bundle_bytes).decode("utf-8"))
            self.assertNotIn(".mcp.json", unpacked["files"])
            self.assertIn("cclite/updater.py", unpacked["files"])

            # Simulate an installed older plugin directory (0.6.8) with custom platform .mcp.json
            installed = tmp_path / "installed"
            (installed / ".codex-plugin").mkdir(parents=True)
            (installed / ".codex-plugin" / "plugin.json").write_text('{"name":"codex-context-lite","version":"0.6.8"}\n', encoding="utf-8")
            (installed / ".mcp.json").write_text('{"custom":"windows-launcher"}\n', encoding="utf-8")

            def fake_fetch(url, **_kw):
                if url == LATEST_MANIFEST_URL:
                    return manifest_bytes
                if url == manifest["bundle_url"]:
                    return bundle_bytes
                raise RuntimeError("unexpected url: " + url)

            check = check_update(plugin_root=installed, fetcher=fake_fetch)
            self.assertTrue(check["ok"])
            self.assertTrue(check["has_update"])
            self.assertTrue(check["can_auto_apply"])
            self.assertEqual(check["current_version"], "0.6.8")
            self.assertEqual(check["latest_version"], __version__)

            dry = apply_update(dry_run=True, plugin_root=installed, fetcher=fake_fetch)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(get_local_version(installed), "0.6.8")

            applied = apply_update(plugin_root=installed, fetcher=fake_fetch)
            self.assertTrue(applied["ok"], applied)
            self.assertTrue(applied["updated"])
            self.assertEqual(get_local_version(installed), __version__)
            self.assertEqual((installed / ".mcp.json").read_text(encoding="utf-8"), '{"custom":"windows-launcher"}\n')
            self.assertFalse(list(installed.glob(".update-backup-*")))

            # Second call is a clean no-op
            noop = apply_update(plugin_root=installed, fetcher=fake_fetch)
            self.assertTrue(noop["ok"])
            self.assertFalse(noop["updated"])

    def test_tampered_sha_and_rollback_on_write_failure(self):
        with tempfile.TemporaryDirectory(prefix="cclite-rb-") as tmp:
            installed = Path(tmp) / "installed"
            (installed / ".codex-plugin").mkdir(parents=True)
            (installed / "cclite").mkdir(parents=True)
            (installed / ".codex-plugin" / "plugin.json").write_text('{"version":"0.6.8"}\n', encoding="utf-8")
            (installed / "cclite" / "a.py").write_text("old-a\n", encoding="utf-8")

            gz_bad, _ = _make_bundle("0.7.0", {".codex-plugin/plugin.json": '{"version":"0.7.0"}'})
            manifest_bad_bundle = json.dumps({
                "version": "0.7.0",
                "bundle_url": "https://github.com/moxi9997/codex-context-lite/releases/download/v0.7.0/b.json.gz",
                "bundle_sha256": "a" * 64,
            }).encode("utf-8")
            res = apply_update(
                plugin_root=installed,
                fetcher=lambda url, **_kw: manifest_bad_bundle if url == LATEST_MANIFEST_URL else gz_bad,
            )
            self.assertFalse(res["ok"])
            self.assertIn("SHA-256", res["error"])
            self.assertEqual(get_local_version(installed), "0.6.8")

            gz_bad_file, gz_bad_file_sha = _make_bundle(
                "0.7.0",
                {".codex-plugin/plugin.json": '{"version":"0.7.0"}', "cclite/a.py": "new-a\n"},
                corrupt_file="cclite/a.py",
            )
            manifest_bad_file = json.dumps({
                "version": "0.7.0",
                "bundle_url": "https://github.com/moxi9997/codex-context-lite/releases/download/v0.7.0/b.json.gz",
                "bundle_sha256": gz_bad_file_sha,
            }).encode("utf-8")
            res2 = apply_update(
                plugin_root=installed,
                fetcher=lambda url, **_kw: manifest_bad_file if url == LATEST_MANIFEST_URL else gz_bad_file,
            )
            self.assertFalse(res2["ok"])
            self.assertIn("cclite/a.py", res2["error"])
            self.assertEqual((installed / "cclite" / "a.py").read_text(encoding="utf-8"), "old-a\n")

            # Simulate mid-write failure on the 2nd file and verify rollback restores file 1 & removes new files
            gz_ok, gz_ok_sha = _make_bundle(
                "0.7.0",
                {
                    ".codex-plugin/plugin.json": '{"version":"0.7.0"}',
                    "cclite/a.py": "new-a\n",
                    "cclite/brand_new.py": "new-file\n",
                },
            )
            manifest_ok = json.dumps({
                "version": "0.7.0",
                "bundle_url": "https://github.com/moxi9997/codex-context-lite/releases/download/v0.7.0/b.json.gz",
                "bundle_sha256": gz_ok_sha,
            }).encode("utf-8")
            from cclite import updater as updater_mod
            real_write = updater_mod._write_atomic
            calls = {"n": 0}

            def flaky_write(target_path, content_bytes):
                calls["n"] += 1
                if target_path.name == "brand_new.py":
                    raise OSError("disk full simulated")
                return real_write(target_path, content_bytes)

            with mock.patch.object(updater_mod, "_write_atomic", side_effect=flaky_write):
                res3 = apply_update(
                    plugin_root=installed,
                    fetcher=lambda url, **_kw: manifest_ok if url == LATEST_MANIFEST_URL else gz_ok,
                )
            self.assertFalse(res3["ok"])
            self.assertIn("已自动回滚", res3["error"])
            self.assertEqual(get_local_version(installed), "0.6.8")
            self.assertEqual((installed / "cclite" / "a.py").read_text(encoding="utf-8"), "old-a\n")
            self.assertFalse((installed / "cclite" / "brand_new.py").exists())
            self.assertFalse(list(installed.glob(".update-backup-*")))

    def test_mcp_exposes_app_only_update_tools_with_explicit_annotations(self):
        with tempfile.TemporaryDirectory(prefix="cclite-mcp-") as tmp:
            server = Server(Path(tmp))
            tools = {t["name"]: t for t in server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
            self.assertIn("context_update_check", tools)
            self.assertIn("context_update_apply", tools)
            self.assertEqual(tools["context_update_check"]["_meta"]["ui"]["visibility"], ["app"])
            self.assertEqual(tools["context_update_apply"]["_meta"]["ui"]["visibility"], ["app"])
            self.assertTrue(tools["context_update_check"]["annotations"]["readOnlyHint"])
            self.assertTrue(tools["context_update_check"]["annotations"]["openWorldHint"])
            self.assertFalse(tools["context_update_apply"]["annotations"]["readOnlyHint"])
            self.assertTrue(tools["context_update_apply"]["annotations"]["openWorldHint"])
            # All analytics tools remain strictly read-only and offline
            self.assertTrue(tools["context_snapshot"]["annotations"]["readOnlyHint"])
            self.assertFalse(tools["context_snapshot"]["annotations"]["openWorldHint"])


if __name__ == "__main__":
    unittest.main()
