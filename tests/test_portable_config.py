"""绿色版持久路径与下载代理配置测试。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import portable_config
from instance_manager import InstanceManager
from portable_config import (DEFAULT_DOWNLOAD_PROXY, DataDirectoryError,
                             default_data_dir, ensure_writable_dir,
                             load_download_proxy, normalize_proxy_url,
                             resolve_data_dir, save_download_proxy)


class FakeResponse:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    def __enter__(self): return self
    def __exit__(self, *args): pass

    def read(self, size=-1):
        if size < 0:
            size = len(self.data)
        chunk = self.data[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk

    def geturl(self):
        return "https://github.com/MetaCubeX/mihomo/releases/download/v1/asset.zip"


class DataDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_source_run_uses_project_data_dir(self):
        project_root = Path(portable_config.__file__).resolve().parent
        with patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", False, create=True):
            self.assertEqual(default_data_dir(), project_root / "data")

    def test_frozen_run_uses_executable_dir_not_meipass(self):
        exe = self.base / "portable" / "MihomoInstanceManager.exe"
        meipass = self.base / "temp" / "_MEI123"
        with patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", str(exe)), \
                patch.object(sys, "_MEIPASS", str(meipass), create=True):
            self.assertEqual(default_data_dir(), exe.resolve().parent / "data")

    def test_explicit_data_dir_wins(self):
        self.assertEqual(resolve_data_dir(self.base), self.base)

    def test_writable_probe_does_not_touch_existing_data(self):
        target = self.base / "data"
        target.mkdir()
        marker = target / "instances.json"
        marker.write_text("keep-me", encoding="utf-8")

        ensure_writable_dir(target)

        self.assertEqual(marker.read_text(encoding="utf-8"), "keep-me")
        self.assertEqual([p.name for p in target.iterdir()], ["instances.json"])

    def test_path_blocked_by_file_raises_chinese_error(self):
        blocked = self.base / "blocked"
        blocked.write_text("not a directory", encoding="utf-8")

        with self.assertRaises(DataDirectoryError) as ctx:
            ensure_writable_dir(blocked)
        self.assertIn("数据目录", str(ctx.exception))


class ProxyNormalizeTests(unittest.TestCase):
    def test_default_is_local_proxy(self):
        self.assertEqual(DEFAULT_DOWNLOAD_PROXY, "http://127.0.0.1:7890")

    def test_accepts_common_local_forms(self):
        cases = {
            "127.0.0.1:17890": "http://127.0.0.1:17890",
            "http://127.0.0.1:17890": "http://127.0.0.1:17890",
            "localhost:7890": "http://localhost:7890",
            "  http://LOCALHOST:7890/  ": "http://localhost:7890",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_proxy_url(raw), expected)

    def test_direct_values_normalize_to_none(self):
        for raw in ("", "   ", "direct", "NONE", "off", None):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_proxy_url(raw))

    def test_rejects_remote_or_non_http_proxy(self):
        for raw in ("http://10.0.0.1:7890", "https://127.0.0.1:7890",
                    "socks5://127.0.0.1:7890", "127.0.0.1", "127.0.0.1:70000",
                    "http://127.0.0.1:7890/path"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    normalize_proxy_url(raw)


class ProxyPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.path = self.base / "proxy-settings.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_file_uses_default(self):
        self.assertEqual(load_download_proxy(self.path), DEFAULT_DOWNLOAD_PROXY)

    def test_roundtrip_proxy_and_direct(self):
        save_download_proxy(self.path, "127.0.0.1:17890")
        self.assertEqual(load_download_proxy(self.path), "http://127.0.0.1:17890")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"download_proxy": "http://127.0.0.1:17890"})

        save_download_proxy(self.path, "")
        self.assertIsNone(load_download_proxy(self.path))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"download_proxy": None})

    def test_corrupt_file_falls_back_to_default(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_download_proxy(self.path), DEFAULT_DOWNLOAD_PROXY)

    def test_object_without_proxy_key_uses_default(self):
        self.path.write_text('{"other": 1}', encoding="utf-8")
        self.assertEqual(load_download_proxy(self.path), DEFAULT_DOWNLOAD_PROXY)


class ManagerProxyTests(unittest.TestCase):
    def setUp(self):
        windows = patch('sys.platform', 'win32')
        windows.start()
        self.addCleanup(windows.stop)
        machine = patch('platform.machine', return_value='AMD64')
        machine.start()
        self.addCleanup(machine.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_manager_persists_proxy_and_direct(self):
        manager = InstanceManager(self.base)
        self.assertEqual(manager.get_download_proxy(), DEFAULT_DOWNLOAD_PROXY)
        self.assertTrue(manager.instances_dir.is_dir())
        self.assertTrue(manager.core_dir.is_dir())

        self.assertEqual(manager.set_download_proxy("127.0.0.1:17890"),
                         "http://127.0.0.1:17890")
        reloaded = InstanceManager(self.base)
        self.assertEqual(reloaded.get_download_proxy(), "http://127.0.0.1:17890")

        self.assertEqual(manager.set_download_proxy(""), "")
        reloaded = InstanceManager(self.base)
        self.assertEqual(reloaded.get_download_proxy(), "")

    def test_manager_rejects_remote_proxy_without_changing_saved_value(self):
        manager = InstanceManager(self.base)
        with self.assertRaises(ValueError):
            manager.set_download_proxy("http://10.0.0.1:7890")
        self.assertEqual(manager.get_download_proxy(), DEFAULT_DOWNLOAD_PROXY)

    def test_core_install_uses_configured_proxy(self):
        manager = InstanceManager(self.base)
        manager.set_download_proxy("127.0.0.1:17890")
        archive = _release_zip()
        api = _release_api(archive)
        with patch("instance_manager._open_with_proxy",
                   side_effect=[FakeResponse(api), FakeResponse(archive)]) as open_mock:
            manager.install_latest_core()

        self.assertTrue(open_mock.call_args_list)
        for call in open_mock.call_args_list:
            self.assertEqual(call.kwargs["proxy"], "http://127.0.0.1:17890")

    def test_geodata_uses_configured_proxy_and_direct(self):
        manager = InstanceManager(self.base)
        (manager.instances_dir / "one").mkdir(parents=True)

        manager.set_download_proxy("127.0.0.1:17891")
        with patch("instance_manager._open_with_proxy",
                   side_effect=[FakeResponse(b"geoip"), FakeResponse(b"geosite")]) as open_mock:
            manager._ensure_geodata("one")
        for call in open_mock.call_args_list:
            self.assertEqual(call.kwargs["proxy"], "http://127.0.0.1:17891")

        directory = manager.instances_dir / "one"
        self.assertEqual((directory / "geoip.metadb").read_bytes(), b"geoip")
        self.assertEqual((directory / "geosite.dat").read_bytes(), b"geosite")

        (directory / "geoip.metadb").write_bytes(b"")
        (directory / "geosite.dat").write_bytes(b"")
        manager.set_download_proxy("")
        with patch("instance_manager._open_with_proxy",
                   side_effect=[FakeResponse(b"geoip2"), FakeResponse(b"geosite2")]) as open_mock:
            manager._ensure_geodata("one")
        for call in open_mock.call_args_list:
            self.assertIsNone(call.kwargs["proxy"])


class PortableCoreTests(unittest.TestCase):
    def test_instance_without_geo_rules_skips_download_on_start(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = InstanceManager(Path(temp))
            manager._save([__import__("instance_manager").Instance(
                id="plain", name="本地", source_type="file", source="",
                proxy_port=17891, controller_port=19093)])
            directory = manager.instances_dir / "plain"
            directory.mkdir()
            (directory / "config.yaml").write_text("rules: ['MATCH,DIRECT']\n", encoding="utf-8")
            core = Path(temp) / "mihomo.exe"
            core.write_bytes(b"core")
            with patch.object(manager, "_ensure_geodata") as geo, \
                 patch("instance_manager.subprocess.run", return_value=type("Result", (), {"returncode": 1, "stdout": "验证到达"})()):
                with self.assertRaisesRegex(ValueError, "验证到达"):
                    manager.start("plain", core)
            geo.assert_not_called()

    def test_import_core_keeps_copy_in_portable_data(self):
        windows = patch('sys.platform', 'win32')
        windows.start()
        self.addCleanup(windows.stop)
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "external.exe"
            source.write_bytes(b"portable-core")
            manager = InstanceManager(base / "data")
            target = manager.import_core(source)
            self.assertEqual(target, manager.core_dir / "mihomo.exe")
            self.assertEqual(target.read_bytes(), b"portable-core")
            self.assertEqual(source.read_bytes(), b"portable-core")

    def test_legacy_absolute_core_path_is_not_reused(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            manager = InstanceManager(base / "data")
            outside = base / "old.exe"
            outside.write_bytes(b"old")
            manager.core_path_file.write_text(str(outside), encoding="utf-8")
            self.assertEqual(manager.core_path(), manager.core_dir / ("mihomo" if sys.platform == "linux" else "mihomo.exe"))

    def test_occupied_proxy_port_is_rejected_during_create(self):
        import socket
        with tempfile.TemporaryDirectory() as temp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            manager = InstanceManager(Path(temp))
            source = Path(temp) / "local.yaml"
            source.write_text("proxies: [{name: test, type: direct}]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "已被其他程序占用"):
                manager.create("实例", "file", str(source), listener.getsockname()[1], 19093)


def _release_zip() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mihomo-windows-amd64-compatible.exe", b"newcore")
    return buf.getvalue()


def _release_api(archive: bytes) -> bytes:
    return json.dumps({
        "tag_name": "v1",
        "assets": [{
            "name": "mihomo-windows-amd64-compatible-v1.zip",
            "size": len(archive),
            "browser_download_url": (
                "https://github.com/MetaCubeX/mihomo/releases/download/v1/"
                "mihomo-windows-amd64-compatible-v1.zip"),
        }],
    }).encode()


if __name__ == "__main__":
    unittest.main()
