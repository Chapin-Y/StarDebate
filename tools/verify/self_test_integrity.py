"""文件完整性注入式自检：只操作临时目录，不触碰真实安装物。"""

from __future__ import annotations

TOOL_META = {
    "cmd": "integ",
    "desc": "文件完整性注入式自检",
    "timeout": 120,
}

import hashlib
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.build import gen_release
from workers.platform.integrity import repairer
from workers.platform.integrity.cache import save_result
from workers.platform.integrity.scanner import (
    IntegrityError, is_safe_app_path, load_local_manifest, scan_files,
    scan_orphans, scan_runtime,
)
from workers.platform.updater import update_utils


def entry(root: str, rel: str, data: bytes) -> dict:
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as stream:
        stream.write(data)
    return {"path": rel, "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data), "zoff": 0, "zsize": len(data)}


def manifest(root: str) -> dict:
    return {
        "kind": "full_release", "version": "6.7.0-beta.6",
        "zip_file": "StarDebate_v6.7.0-beta.6_full.zip", "zip_size": 20,
        "files": [entry(root, "workers/good.py", b"good"),
                  entry(root, "workers/bad.py", b"original"),
                  entry(root, "workers/missing.py", b"restore"),
                  entry(root, "config/config.json", b'{"theme":"mine"}'),
                  entry(root, "config/api_config.json", b"secret"),
                  entry(root, "config/web_ai_sessions/a.json", b"session")],
    }


class IntegritySelfTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = self.temporary.name
        self.manifest = manifest(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_scan_detects_missing_corrupt_and_skips_user_state(self):
        with open(os.path.join(self.root, "workers", "bad.py"), "wb") as stream:
            stream.write(b"broken")
        os.remove(os.path.join(self.root, "workers", "missing.py"))
        result = scan_files(self.manifest, self.root)
        self.assertEqual({item["path"] for item in result["issues"]},
                         {"workers/bad.py", "workers/missing.py"})
        self.assertEqual(result["skipped_user_state"], 3)

    def test_manifest_chain_and_runtime(self):
        os.makedirs(os.path.join(self.root, "backups"))
        with open(os.path.join(self.root, "backups", "_installed_manifest.json"),
                  "w", encoding="utf-8") as stream:
            json.dump(self.manifest, stream)
        loaded, source = load_local_manifest(self.root)
        self.assertEqual(source, "installed")
        self.assertEqual(loaded["version"], "6.7.0-beta.6")
        # 旧版清单中残留的用户态条目应被剔除，其余条目保留
        self.assertEqual({item["path"] for item in loaded["files"]},
                         {"workers/good.py", "workers/bad.py", "workers/missing.py"})
        self.assertEqual(scan_runtime(self.root), [])
        os.makedirs(os.path.join(self.root, "_internal"))
        runtime = scan_runtime(self.root)
        self.assertTrue(runtime)
        self.assertTrue(all(not item["exists"] for item in runtime))

    def test_orphans_only_release_artifacts(self):
        for name in ("StarDebate_v6.7.0-beta.5_full.zip", "manifest.json",
                     "notes.txt", "config.json"):
            with open(os.path.join(self.root, name), "wb") as stream:
                stream.write(b"x")
        result = scan_orphans(self.manifest, self.root)
        self.assertEqual({item["path"] for item in result["files"]},
                         {"StarDebate_v6.7.0-beta.5_full.zip"})
        self.assertFalse(scan_orphans(None, self.root)["available"])

    def test_repair_backups_rotation_and_user_data_unchanged(self):
        with open(os.path.join(self.root, "workers", "bad.py"), "wb") as stream:
            stream.write(b"broken")
        staging = os.path.join(self.root, "_update_staging", "integrity")
        os.makedirs(os.path.join(staging, "new_files", "workers"))
        with open(os.path.join(staging, "new_files", "workers", "bad.py"), "wb") as stream:
            stream.write(b"original")
        for index in range(3):
            result = repairer.apply_staged(self.manifest, staging, self.root)
            self.assertTrue(result["replaced"])
            backup_dir = os.path.join(self.root, "backups", "integrity", "workers", "bad.py")
            self.assertEqual(len([name for name in os.listdir(backup_dir) if name.endswith(".bak")]), min(index + 1, 2))
        self.assertEqual(result["applied"][0]["status"], "repaired")
        with open(os.path.join(self.root, "config", "config.json"), "rb") as stream:
            self.assertEqual(stream.read(), b'{"theme":"mine"}')

    def test_repair_failure_does_not_abort_other_files(self):
        staging = os.path.join(self.root, "_update_staging", "integrity")
        os.makedirs(os.path.join(staging, "new_files", "workers"))
        for name in ("bad.py", "missing.py"):
            with open(os.path.join(staging, "new_files", "workers", name), "wb") as stream:
                stream.write(b"restored")
        real_replace = repairer.replace_locked_file

        def replace(source, destination):
            if destination.endswith("bad.py"):
                return False, ""
            return real_replace(source, destination)

        with patch.object(repairer, "replace_locked_file", side_effect=replace):
            result = repairer.apply_staged(self.manifest, staging, self.root)
        self.assertEqual([item["status"] for item in result["applied"]],
                         ["failed", "repaired"])

    def test_path_safety_and_exclusion_alignment(self):
        self.assertFalse(is_safe_app_path("../escape.py"))
        self.assertFalse(is_safe_app_path("config/config.json"))
        self.assertFalse(is_safe_app_path("plugins/user/data.json"))
        self.assertFalse(is_safe_app_path("extensions/user/data.json"))
        self.assertTrue(update_utils.is_excluded_path("extensions/user/data.json"))
        # 发布物 config/ 只允许静态白名单，所有用户状态路径均被排除
        for rel in update_utils.USER_STATE_PATHS:
            self.assertFalse(is_safe_app_path(rel), rel)
            self.assertTrue(gen_release.is_excluded(rel), rel)
        self.assertFalse(gen_release.is_excluded("config/config.defaults.json"))
        self.assertTrue(gen_release.is_excluded("config/config.json"))
        self.assertTrue(gen_release.is_excluded("config/web_ai_sessions/a.json"))
        self.assertEqual(
            gen_release.STATIC_CONFIG_FILES,
            {"config.defaults.json", "changelog.json", "command_defs.json",
             "menu_main_window.json", "nav_registry.json", "top_nav_registry.json"},
        )
        ok, msg = update_utils.validate_full_manifest({
            "kind": "full_release", "version": "1.0.0",
            "files": [{"path": "config/config.json", "sha256": "a",
                       "size": 1, "zoff": 0, "zsize": 1}],
        })
        self.assertFalse(ok)
        self.assertIn("用户状态", msg)

    def test_cache_preserves_config_fields(self):
        config_path = os.path.join(self.root, "config", "config.json")
        with open(config_path, "r", encoding="utf-8") as stream:
            before = json.load(stream)
        result = scan_files(self.manifest, self.root)
        with patch("workers.platform.app_config.config_paths.get_config_path",
                   return_value=config_path):
            save_result(result, self.manifest, "installed")
        with open(config_path, "r", encoding="utf-8") as stream:
            after = json.load(stream)
        self.assertEqual(after["theme"], before["theme"])
        self.assertEqual(after.get("version"), before.get("version"))
        self.assertIn("integrity_cache", after)

    def test_repair_worker_end_to_end_local_http(self):
        import functools
        import http.server
        import threading
        import zipfile
        from PyQt5.QtCore import Qt
        from workers.platform.integrity.workers import IntegrityRepairWorker

        with open(os.path.join(self.root, "workers", "bad.py"), "wb") as stream:
            stream.write(b"broken")
        os.remove(os.path.join(self.root, "workers", "missing.py"))
        zip_path = os.path.join(self.root, "release.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel in ("workers/good.py", "workers/bad.py", "workers/missing.py"):
                source = os.path.join(self.root, rel)
                if rel == "workers/bad.py":
                    archive.writestr(rel, b"original")
                elif os.path.isfile(source):
                    archive.write(source, rel)
                else:
                    archive.writestr(rel, b"restore")
        with zipfile.ZipFile(zip_path) as archive:
            for item in self.manifest["files"]:
                if item["path"].startswith("workers/"):
                    info = archive.getinfo(item["path"])
                    item["zoff"] = info.header_offset
                    item["zsize"] = info.compress_size
        range_requests = []

        class RangeHandler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                range_header = self.headers.get("Range")
                if not range_header:
                    self.log_message = lambda *_args: None
                    return super().do_GET()
                range_requests.append(range_header)
                start_text, end_text = range_header.removeprefix("bytes=").split("-", 1)
                full = os.path.join(self.directory, "release.zip")
                size = os.path.getsize(full)
                start = int(start_text)
                end = min(int(end_text), size - 1)
                self.send_response(206)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                with open(full, "rb") as stream:
                    stream.seek(start)
                    self.wfile.write(stream.read(end - start + 1))

            def log_message(self, _format, *_args):
                pass

        handler = functools.partial(RangeHandler, directory=self.root)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = {"manifest": self.manifest, "issues": scan_files(self.manifest, self.root)["issues"],
                      "release": {"zip_url": f"http://127.0.0.1:{server.server_port}/release.zip"}}
            outcomes, errors = [], []
            worker = IntegrityRepairWorker(result)
            worker.finished.connect(outcomes.append, Qt.DirectConnection)
            worker.failed.connect(errors.append, Qt.DirectConnection)
            with patch("workers.platform.integrity.workers.get_resource_root", return_value=self.root):
                worker.start()
                self.assertTrue(worker.wait(30000))
            self.assertEqual(errors, [])
            self.assertEqual(len(outcomes), 1)
            self.assertEqual({item["status"] for item in outcomes[0]["applied"]}, {"repaired"})
            self.assertEqual(len(range_requests), 2)
            self.assertFalse(scan_files(self.manifest, self.root)["issues"])
        finally:
            server.shutdown()
            server.server_close()

    def test_ui_smoke_offscreen(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt5.QtWidgets import QApplication, QWidget
        from components.graphics.svg_renderer import SvgRenderer
        from workers.platform.crash_monitor.crash_monitor import CrashPopup
        from workers.platform.integrity.integrity_dialog import (
            IntegrityProgressDialog, IntegrityResultDialog,
        )
        app = QApplication.instance() or QApplication([])
        SvgRenderer.init(ROOT)

        class Manager:
            available = True

            def start_repair(self, result, parent):
                return True

        progress = IntegrityProgressDialog(repairing=True)
        progress.set_status("测试")
        progress.set_progress(1, 2, "workers/test.py")
        result_dialog = IntegrityResultDialog({"issues": [], "checked": 3,
                                               "manifest_version": "test"}, Manager())
        crash = CrashPopup("", self.root)
        self.assertIsNotNone(crash)
        for widget in (progress, result_dialog, crash):
            widget.close()
        app.processEvents()

        try:
            import importlib
            build_page = importlib.import_module(
                "workers.shell.settings.pages.about_page").build_page
        except ImportError as exc:
            if "win32api" in str(exc):
                self.skipTest("关于页 Fluent 冒烟需要 pywin32，当前 venv 未安装")
            raise
        main_window = QWidget()
        settings_parent = QWidget(main_window)
        page = build_page(settings_parent, {"version": "6.7.0-beta.6"})
        self.assertIsNotNone(getattr(page, "_integrity_summary", None))
        for widget in (page, settings_parent, main_window):
            widget.close()
        app.processEvents()

    def test_cancel_is_explicit(self):
        with self.assertRaises(IntegrityError):
            scan_files(self.manifest, self.root, lambda: True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
