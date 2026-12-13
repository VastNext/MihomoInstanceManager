import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from instance_manager import InstanceManager


class FakeResponse:
    def __init__(self, data, url="https://release-assets.githubusercontent.com/github-production-release-asset/example"):
        self.data = data
        self.url = url
        self.offset = 0

    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, size=-1):
        if size < 0: size = len(self.data)
        chunk = self.data[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk
    def geturl(self): return self.url


def release_zip(members=(("mihomo-windows-amd64-compatible.exe", b"newcore"),)):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members: zf.writestr(name, data)
    return buf.getvalue()


class CoreManagementTests(unittest.TestCase):
    def setUp(self):
        windows = patch('sys.platform', 'win32')
        windows.start()
        self.addCleanup(windows.stop)
        machine = patch('platform.machine', return_value='AMD64')
        machine.start()
        self.addCleanup(machine.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.manager = InstanceManager(Path(self.temp.name))

    def tearDown(self): self.temp.cleanup()

    def test_default_path_is_app_owned(self):
        path = self.manager.core_path()
        self.assertEqual(path.name, "mihomo.exe")
        self.assertNotIn("clash verge", str(path).lower())

    def run_install(self, archive):
        api = json.dumps({"tag_name": "v1", "assets": [{"name": "mihomo-windows-amd64-compatible-v1.zip", "size": len(archive), "browser_download_url": "https://github.com/MetaCubeX/mihomo/releases/download/v1/mihomo-windows-amd64-compatible-v1.zip"}]}).encode()
        with patch("instance_manager._open_with_proxy", side_effect=[FakeResponse(api, "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"), FakeResponse(archive)]):
            return self.manager.install_latest_core()

    def test_rejects_traversal_and_extra_member(self):
        for members in (
            (("../evil.exe", b"bad"),),
            (("mihomo-windows-amd64-compatible.exe", b"ok"), ("extra.txt", b"bad")),
            (("mihomo-windows-amd64-compatible.exe", b"ok"), ("folder/", b"")),
        ):
            with self.subTest(members=members):
                with self.assertRaises(ValueError): self.run_install(release_zip(members))

    def test_installs_core_from_official_asset_redirect(self):
        archive = release_zip()
        installed = self.run_install(archive)

        self.assertEqual(installed, self.manager.core_dir / "mihomo.exe")
        self.assertEqual(installed.read_bytes(), b"newcore")
        self.assertEqual(self.manager.core_path(), installed)

    def test_failed_install_preserves_existing_core_and_cleans_stage(self):
        target = self.manager.core_path()
        target.write_bytes(b"oldcore")
        with patch("instance_manager._open_with_proxy", side_effect=OSError("network down")):
            with self.assertRaises(ValueError): self.manager.install_latest_core()
        self.assertEqual(target.read_bytes(), b"oldcore")
        self.assertFalse((self.manager.core_dir / "mihomo.exe.new").exists())

    def test_failed_core_path_save_rolls_back_replaced_core(self):
        target = self.manager.core_path()
        target.write_bytes(b"oldcore")
        archive = release_zip()
        api = json.dumps({"tag_name": "v1", "assets": [{"name": "mihomo-windows-amd64-compatible-v1.zip", "size": len(archive), "browser_download_url": "https://github.com/MetaCubeX/mihomo/releases/download/v1/mihomo-windows-amd64-compatible-v1.zip"}]}).encode()
        with patch("instance_manager._open_with_proxy", side_effect=[FakeResponse(api, "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"), FakeResponse(archive)]), patch.object(self.manager, "save_core_path", side_effect=OSError("cannot persist path")):
            with self.assertRaises(ValueError): self.manager.install_latest_core()
        self.assertEqual(target.read_bytes(), b"oldcore")


if __name__ == "__main__": unittest.main()
