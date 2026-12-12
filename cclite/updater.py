"""Zero-dependency cross-platform online updater (Python 3.9+ stdlib only).

Security guarantees:
- Default zero background network: only runs when explicitly invoked by the user.
- Hardcoded repository allowlist (moxi9997/codex-context-lite) and HTTPS GitHub hosts.
- Every redirect hop is re-validated against the trusted host allowlist.
- Mandatory SHA-256 verification on both the gzipped bundle and every extracted file.
- Strict relative path allowlist & boundary checks; preserves platform-specific .mcp.json.
- Atomic backup & automatic rollback on any write failure; never touches rollout logs.
"""
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import __version__

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
GITHUB_REPO = "moxi9997/codex-context-lite"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
LATEST_MANIFEST_URL = f"https://github.com/{GITHUB_REPO}/releases/latest/download/manifest.json"

ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
})

PRESERVED_PATHS = frozenset({".mcp.json"})
MAX_BUNDLE_BYTES = 15 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
FETCH_TIMEOUT_SEC = 15
_UPDATE_LOCK = threading.Lock()
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def get_local_version(plugin_root=None):
    root = Path(plugin_root) if plugin_root else PLUGIN_ROOT
    manifest_path = root / ".codex-plugin" / "plugin.json"
    try:
        parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
        version = str(parsed.get("version") or "").lstrip("vV").strip()
        if version:
            return version
    except (OSError, ValueError, TypeError):
        pass
    return str(__version__).lstrip("vV").strip()


def compare_semver(left, right):
    def parts(value):
        core = str(value or "0.0.0").lstrip("vV").split("-", 1)[0].split("+", 1)[0]
        nums = []
        for token in core.split("."):
            try:
                nums.append(int(token))
            except ValueError:
                nums.append(0)
        while len(nums) < 3:
            nums.append(0)
        return nums

    pa, pb = parts(left), parts(right)
    size = max(len(pa), len(pb))
    pa.extend([0] * (size - len(pa)))
    pb.extend([0] * (size - len(pb)))
    return (pa > pb) - (pa < pb)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def assert_trusted_url(url_str):
    if not isinstance(url_str, str) or not url_str.strip():
        raise ValueError("下载地址为空")
    parsed = urllib.parse.urlsplit(url_str.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"仅允许 HTTPS 下载地址: {parsed.scheme or 'unknown'}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"下载地址域名不在白名单内: {host or 'unknown'}")
    return urllib.parse.urlunsplit(parsed)


def _normalize_proxy_url(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if "://" not in text:
        text = "http://" + text
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    return text


def detect_system_proxy():
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        proxy = _normalize_proxy_url(os.environ.get(key))
        if proxy:
            return proxy
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["scutil", "--proxy"], capture_output=True, text=True, timeout=2, check=False
            )
            out = proc.stdout or ""
            https_on = bool(re.search(r"HTTPSEnable\s*:\s*1", out))
            http_on = bool(re.search(r"HTTPEnable\s*:\s*1", out))
            host_m = re.search(r"HTTPSProxy\s*:\s*(\S+)", out) if https_on else (
                re.search(r"HTTPProxy\s*:\s*(\S+)", out) if http_on else None
            )
            port_m = re.search(r"HTTPSPort\s*:\s*(\d+)", out) if https_on else (
                re.search(r"HTTPPort\s*:\s*(\d+)", out) if http_on else None
            )
            if host_m and port_m:
                return f"http://{host_m.group(1)}:{port_m.group(1)}"
        except (OSError, subprocess.SubprocessError):
            pass
    if sys.platform == "win32":
        proxies = urllib.request.getproxies()
        for key in ("https", "http"):
            proxy = _normalize_proxy_url(proxies.get(key))
            if proxy:
                return proxy
    return None


class _TrustedRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        trusted = assert_trusted_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, trusted)


def _read_bounded(response, max_bytes):
    chunks = []
    total = 0
    while True:
        chunk = response.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"下载内容超出安全上限 ({max_bytes} 字节)")
        chunks.append(chunk)
    return b"".join(chunks)


def fetch_trusted_bytes(url_str, *, accept="*/*", timeout=FETCH_TIMEOUT_SEC, max_bytes=MAX_BUNDLE_BYTES):
    trusted = assert_trusted_url(url_str)
    headers = {
        "User-Agent": f"codex-context-lite/{get_local_version()}",
        "Accept": accept,
    }
    proxy = detect_system_proxy()
    attempts = [proxy, None] if proxy else [None]
    last_exc = None
    for via in attempts:
        handlers = [_TrustedRedirectHandler()]
        if via:
            handlers.append(urllib.request.ProxyHandler({"https": via, "http": via}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(trusted, headers=headers, method="GET")
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status < 200 or status >= 300:
                    raise RuntimeError(f"HTTP {status}")
                return _read_bounded(resp, max_bytes)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} ({trusted})") from exc
        except (OSError, urllib.error.URLError) as exc:
            last_exc = exc
            if via is None:
                break
    raise RuntimeError(f"网络请求失败: {last_exc}")


def _parse_manifest_payload(raw_bytes, *, source, fallback_rel=None):
    manifest = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json 格式无效")
    fallback_rel = fallback_rel or {}
    version = str(manifest.get("version") or fallback_rel.get("tag_name") or "").lstrip("vV").strip()
    if not version:
        raise ValueError("manifest.json 缺少 version 字段")
    tag = str(manifest.get("tag") or fallback_rel.get("tag_name") or f"v{version}")
    bundle_url = assert_trusted_url(manifest["bundle_url"]) if manifest.get("bundle_url") else ""
    bundle_sha = str(manifest.get("bundle_sha256") or "").lower().strip()
    if bundle_url and not _HEX64.match(bundle_sha):
        raise ValueError("manifest.json 缺少有效的 bundle_sha256")
    return {
        "source": source,
        "version": version,
        "tag": tag,
        "published_at": str(fallback_rel.get("published_at") or manifest.get("published_at") or ""),
        "notes": str(fallback_rel.get("body") or manifest.get("notes") or ""),
        "bundle_url": bundle_url,
        "bundle_sha256": bundle_sha,
        "macos_zip_url": assert_trusted_url(manifest["macos_zip_url"]) if manifest.get("macos_zip_url") else "",
        "macos_zip_sha256": str(manifest.get("macos_zip_sha256") or "").lower().strip(),
        "windows_zip_url": assert_trusted_url(manifest["windows_zip_url"]) if manifest.get("windows_zip_url") else "",
        "windows_zip_sha256": str(manifest.get("windows_zip_sha256") or "").lower().strip(),
        "html_url": str(fallback_rel.get("html_url") or manifest.get("html_url") or f"{RELEASES_PAGE}/tag/{tag}"),
    }


def fetch_latest_manifest(fetcher=fetch_trusted_bytes):
    try:
        raw = fetcher(LATEST_MANIFEST_URL, accept="application/json", timeout=FETCH_TIMEOUT_SEC, max_bytes=256 * 1024)
        parsed = _parse_manifest_payload(raw, source="release-manifest")
        if (
            (parsed["bundle_url"] and parsed["bundle_sha256"])
            or (parsed["macos_zip_url"] and parsed["macos_zip_sha256"])
            or (parsed["windows_zip_url"] and parsed["windows_zip_sha256"])
        ):
            return parsed
    except Exception as manifest_err:
        try:
            api_raw = fetcher(LATEST_RELEASE_API, accept="application/vnd.github+json",
                              timeout=FETCH_TIMEOUT_SEC, max_bytes=512 * 1024)
            rel = json.loads(api_raw.decode("utf-8"))
            assets = rel.get("assets") if isinstance(rel, dict) else []
            manifest_asset = next((a for a in (assets or []) if isinstance(a, dict) and a.get("name") == "manifest.json"), None)
            if manifest_asset and manifest_asset.get("browser_download_url"):
                m_raw = fetcher(manifest_asset["browser_download_url"], accept="application/json",
                                timeout=FETCH_TIMEOUT_SEC, max_bytes=256 * 1024)
                return _parse_manifest_payload(m_raw, source="github-api+manifest", fallback_rel=rel)
            tag = str(rel.get("tag_name") or "").strip()
            version = tag.lstrip("vV")
            if not version:
                raise manifest_err
            return {
                "source": "github-api-only",
                "version": version,
                "tag": tag,
                "published_at": str(rel.get("published_at") or ""),
                "notes": str(rel.get("body") or ""),
                "bundle_url": "",
                "bundle_sha256": "",
                "html_url": str(rel.get("html_url") or RELEASES_PAGE),
            }
        except Exception:
            raise manifest_err
    raise ValueError("无法解析远程版本清单 manifest.json")


def sanitize_rel_path(rel_path, plugin_root):
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("更新包包含空文件路径")
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or "\x00" in norm or re.match(r"^[A-Za-z]:", norm):
        raise ValueError(f"非法更新文件路径: {rel_path}")
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"非法更新文件路径: {rel_path}")
    if parts[0] == ".git" or parts[0].startswith(".update-backup-"):
        raise ValueError(f"禁止覆盖保留目录: {rel_path}")
    if norm in PRESERVED_PATHS:
        return None
    root = Path(plugin_root).resolve()
    target = (root / Path(*parts)).resolve()
    if root not in target.parents:
        raise ValueError(f"路径越界: {rel_path}")
    # Reject existing symlinks along the target path
    cursor = root
    for seg in parts:
        cursor = cursor / seg
        if cursor.is_symlink():
            raise ValueError(f"拒绝写入符号链接路径: {rel_path}")
    return norm, target


def _write_atomic(target_path, content_bytes):
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=target_path.parent, prefix=".updating-", suffix=".tmp", delete=False) as stream:
            tmp_path = Path(stream.name)
            stream.write(content_bytes)
        last_err = None
        for attempt in range(3):
            try:
                os.replace(tmp_path, target_path)
                tmp_path = None
                return
            except OSError as exc:
                last_err = exc
                try:
                    shutil.copyfile(tmp_path, target_path)
                    tmp_path.unlink(missing_ok=True)
                    tmp_path = None
                    return
                except OSError as copy_err:
                    last_err = copy_err
                    if attempt < 2:
                        time.sleep(0.06 * (attempt + 1))
        raise last_err or OSError(f"无法写入文件: {target_path}")
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def check_update(*, plugin_root=None, fetcher=fetch_trusted_bytes):
    current = get_local_version(plugin_root)
    checked_at = time.time()
    try:
        remote = fetch_latest_manifest(fetcher=fetcher)
        cmp_val = compare_semver(remote["version"], current)
        return {
            "ok": True,
            "repo": GITHUB_REPO,
            "releases_url": remote["html_url"] or RELEASES_PAGE,
            "current_version": current,
            "latest_version": remote["version"],
            "latest_tag": remote["tag"],
            "published_at": remote["published_at"],
            "notes": remote["notes"],
            "has_update": cmp_val > 0,
            "can_auto_apply": bool(remote["bundle_url"] and remote["bundle_sha256"]),
            "checked_at": checked_at,
        }
    except Exception as exc:
        return {
            "ok": False,
            "repo": GITHUB_REPO,
            "releases_url": RELEASES_PAGE,
            "current_version": current,
            "latest_version": None,
            "has_update": False,
            "can_auto_apply": False,
            "checked_at": checked_at,
            "error": f"检查更新失败: {exc}",
        }


def apply_update(*, force=False, dry_run=False, plugin_root=None, fetcher=fetch_trusted_bytes):
    root = Path(plugin_root).resolve() if plugin_root else PLUGIN_ROOT.resolve()
    if not _UPDATE_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "已有更新任务正在进行中，请稍候"}
    backup_dir = root / f".update-backup-{int(time.time() * 1000)}"
    backed_up = []
    created_new = []
    try:
        current = get_local_version(root)
        remote = fetch_latest_manifest(fetcher=fetcher)
        if not force and compare_semver(remote["version"], current) <= 0:
            return {
                "ok": True,
                "updated": False,
                "current_version": current,
                "latest_version": remote["version"],
                "message": f"当前已是最新版本 v{current}",
            }
        if not remote["bundle_url"] or not remote["bundle_sha256"]:
            raise ValueError("该 Release 未附带可校验的更新包 (codex-context-lite-bundle.json.gz)")

        # 1. Download and verify bundle archive SHA-256
        gz_bytes = fetcher(remote["bundle_url"], accept="application/octet-stream",
                           timeout=30, max_bytes=MAX_BUNDLE_BYTES)
        actual_sha = sha256_hex(gz_bytes)
        if actual_sha != remote["bundle_sha256"]:
            raise ValueError(f"更新包整包 SHA-256 校验失败（期望 {remote['bundle_sha256'][:12]}，实际 {actual_sha[:12]}）")

        # 2. Decompress safely with size cap and validate bundle schema
        raw_json = gzip.decompress(gz_bytes)
        if len(raw_json) > MAX_EXPANDED_BYTES:
            raise ValueError("解压后的更新包超出安全大小上限")
        bundle = json.loads(raw_json.decode("utf-8"))
        if not isinstance(bundle, dict) or bundle.get("format") != 1:
            raise ValueError("更新包格式不受支持")
        if bundle.get("repo") != GITHUB_REPO:
            raise ValueError(f"更新包仓库不匹配: {bundle.get('repo')}")
        files = bundle.get("files")
        if not isinstance(files, dict) or not files:
            raise ValueError("更新包文件清单为空")

        # 3. Verify every single file path and SHA-256 before writing anything
        staged = []
        has_plugin_manifest = False
        for rel_path, meta in files.items():
            checked = sanitize_rel_path(rel_path, root)
            if checked is None:
                continue
            norm_rel, target_abs = checked
            if not isinstance(meta, dict) or not isinstance(meta.get("base64"), str):
                raise ValueError(f"文件条目无效: {norm_rel}")
            expected_file_sha = str(meta.get("sha256") or "").lower().strip()
            if not _HEX64.match(expected_file_sha):
                raise ValueError(f"缺少文件校验和: {norm_rel}")
            payload = base64.b64decode(meta["base64"].encode("ascii"), validate=True)
            if sha256_hex(payload) != expected_file_sha:
                raise ValueError(f"文件 SHA-256 校验失败: {norm_rel}")
            if norm_rel == ".codex-plugin/plugin.json":
                manifest_obj = json.loads(payload.decode("utf-8"))
                if str(manifest_obj.get("version") or "").lstrip("vV").strip() != remote["version"]:
                    raise ValueError("更新包内 plugin.json 版本号与清单不一致")
                has_plugin_manifest = True
            staged.append((norm_rel, target_abs, payload))

        if not has_plugin_manifest:
            raise ValueError("更新包缺少 .codex-plugin/plugin.json")

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "updated": False,
                "current_version": current,
                "latest_version": remote["version"],
                "files_count": len(staged),
                "message": f"校验通过，可更新至 v{remote['version']}（共 {len(staged)} 个文件）",
            }

        # 4. Backup existing files then atomically replace
        backup_dir.mkdir(parents=True, exist_ok=True)
        for norm_rel, target_abs, payload in staged:
            if target_abs.exists():
                backup_target = backup_dir / Path(*norm_rel.split("/"))
                backup_target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target_abs, backup_target)
                backed_up.append((target_abs, backup_target))
            else:
                created_new.append(target_abs)
            _write_atomic(target_abs, payload)

        shutil.rmtree(backup_dir, ignore_errors=True)
        return {
            "ok": True,
            "updated": True,
            "previous_version": current,
            "new_version": remote["version"],
            "files_count": len(staged),
            "needs_restart": True,
            "message": f"已更新至 v{remote['version']}（{len(staged)} 个文件），请重启 Codex 使新版生效。",
        }
    except Exception as exc:
        # Roll back all modified and newly created files
        for target_abs, backup_target in reversed(backed_up):
            try:
                if backup_target.exists():
                    _write_atomic(target_abs, backup_target.read_bytes())
            except OSError:
                pass
        for created in reversed(created_new):
            try:
                created.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(backup_dir, ignore_errors=True)
        return {"ok": False, "updated": False, "error": f"更新失败（已自动回滚）: {exc}"}
    finally:
        _UPDATE_LOCK.release()


def sync_codex_plugin(*, platform=None, install_dir=None, dry_run=False, fetcher=fetch_trusted_bytes, runner=None):
    """Download the SHA-256 verified platform ZIP, extract marketplace and sync via `codex plugin add`."""
    plat = platform or ("windows" if sys.platform == "win32" else "macos")
    if plat not in ("macos", "windows"):
        return {"ok": False, "error": f"不支持的平台: {plat}"}
    target_root = Path(
        install_dir or os.environ.get("CODEX_CONTEXT_INSTALL_DIR") or (Path.home() / ".codex-context-lite")
    ).expanduser().resolve()
    codex_homes = (
        Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser().resolve(),
        (Path.home() / ".codex").resolve(),
    )
    if any(target_root == h or h in target_root.parents for h in codex_homes):
        return {"ok": False, "error": "安装目录不能位于 CODEX_HOME 内部"}

    try:
        remote = fetch_latest_manifest(fetcher=fetcher)
        zip_url = remote.get(f"{plat}_zip_url") or ""
        zip_sha = remote.get(f"{plat}_zip_sha256") or ""
        if not zip_url or not _HEX64.match(zip_sha):
            raise ValueError(f"Release manifest 缺少 {plat} ZIP 下载信息或 SHA-256")

        zip_bytes = fetcher(zip_url, accept="application/octet-stream", timeout=30, max_bytes=MAX_BUNDLE_BYTES)
        actual_sha = sha256_hex(zip_bytes)
        if actual_sha != zip_sha:
            raise ValueError(f"平台 ZIP SHA-256 校验失败（期望 {zip_sha[:12]}，实际 {actual_sha[:12]}）")

        if dry_run:
            return {
                "ok": True, "dry_run": True, "synced": False, "platform": plat,
                "version": remote["version"], "marketplace": str(target_root / "codex-context-lite-marketplace"),
                "message": f"校验通过，可同步 v{remote['version']} ({plat}) 到 Codex 插件缓存。",
            }

        with tempfile.TemporaryDirectory(prefix="cclite-sync-") as tmp:
            tmp_path = Path(tmp)
            zip_file = tmp_path / "plugin.zip"
            zip_file.write_bytes(zip_bytes)
            stage = tmp_path / "stage"
            with zipfile.ZipFile(zip_file) as zf:
                for member in zf.namelist():
                    norm = member.replace("\\", "/")
                    if norm.startswith("/") or ".." in norm.split("/"):
                        raise ValueError(f"压缩包包含非法路径: {member}")
                zf.extractall(stage)
            src_market = stage / "codex-context-lite-marketplace"
            if not src_market.is_dir():
                raise ValueError("压缩包缺少 codex-context-lite-marketplace 目录")
            target_root.mkdir(parents=True, exist_ok=True)
            dst_market = target_root / "codex-context-lite-marketplace"
            backup = target_root / f".marketplace-backup-{int(time.time() * 1000)}"
            if dst_market.exists():
                shutil.move(str(dst_market), str(backup))
            try:
                shutil.move(str(src_market), str(dst_market))
            except OSError:
                if backup.exists() and not dst_market.exists():
                    shutil.move(str(backup), str(dst_market))
                raise
            finally:
                if backup.exists():
                    shutil.rmtree(backup, ignore_errors=True)

        codex_bin = shutil.which("codex")
        exec_fn = runner or subprocess.run
        codex_synced = False
        if codex_bin or runner:
            cmd_bin = codex_bin or "codex"
            def _cmd(args):
                if sys.platform == "win32" and Path(cmd_bin).suffix.lower() in (".cmd", ".bat"):
                    return ["cmd", "/c", cmd_bin, *args]
                return [cmd_bin, *args]
            exec_fn(_cmd(["plugin", "marketplace", "add", str(dst_market)]), capture_output=True, timeout=30, check=False)
            res_add = exec_fn(_cmd(["plugin", "add", "codex-context-lite@codex-context-lite-local"]), capture_output=True, timeout=30, check=False)
            if getattr(res_add, "returncode", 1) != 0:
                stderr = getattr(res_add, "stderr", b"")
                detail = stderr.decode("utf-8", errors="replace").strip() if isinstance(stderr, bytes) else str(stderr)
                raise RuntimeError(f"codex plugin add 失败: {detail or '非零退出码'}")
            codex_synced = True

        return {
            "ok": True,
            "synced": codex_synced,
            "platform": plat,
            "version": remote["version"],
            "marketplace": str(dst_market),
            "needs_restart": True,
            "message": (
                f"已校验并同步 v{remote['version']} 至 Codex 插件缓存，请重启 Codex 生效。"
                if codex_synced
                else f"已校验并解压 v{remote['version']} 到 {dst_market}；未检测到 codex CLI，请手动执行 codex plugin add。"
            ),
        }
    except Exception as exc:
        return {"ok": False, "synced": False, "error": f"同步 Codex 插件失败: {exc}"}
