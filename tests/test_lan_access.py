"""按实例开放局域网代理时不得暴露控制端口或影响其他实例。"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from instance_manager import Instance, InstanceManager
from webview_app import Bridge


class LanAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = InstanceManager(Path(self.temp.name))
        self.instance = Instance("first", "第一个", "file", "", 17891, 19091)
        self.other = Instance("second", "第二个", "file", "", 17892, 19092)
        self.manager._save([self.instance, self.other])
        self.config = self.manager.instances_dir / "first" / "config.yaml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(yaml.safe_dump({
            "mixed-port": 17891, "allow-lan": False, "bind-address": "127.0.0.1",
            "external-controller": "127.0.0.1:19091", "secret": "test-secret"}), encoding="utf-8")
        self.bridge = Bridge(self.manager)

    def tearDown(self):
        self.temp.cleanup()

    def test_old_catalog_defaults_to_loopback(self):
        rows = json.loads(self.manager.catalog_path.read_text(encoding="utf-8"))
        for row in rows:
            row.pop("allow_lan")
        self.manager.catalog_path.write_text(json.dumps(rows), encoding="utf-8")
        self.assertFalse(self.manager.get("first").allow_lan)
        config = self.manager._patched_config({"proxies": []}, 17891, 19091)
        self.assertFalse(config["allow-lan"])
        self.assertEqual(config["bind-address"], "127.0.0.1")

    def test_stopped_toggle_is_per_instance_and_keeps_controller_local(self):
        with patch("webview_app.lan_ipv4_addresses", return_value=["192.168.1.5"]):
            result = self.bridge.set_instance_lan("first", True)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["data"]["lan_ipv4"], ["192.168.1.5"])
            self.assertEqual(self.bridge.list_instances()["data"][0]["lan_ipv4"], ["192.168.1.5"])
        config = yaml.safe_load(self.config.read_text(encoding="utf-8"))
        self.assertTrue(config["allow-lan"])
        self.assertEqual(config["bind-address"], "*")
        self.assertEqual(config["external-controller"], "127.0.0.1:19091")
        self.assertEqual(config["secret"], "test-secret")
        self.assertFalse(self.manager.get("second").allow_lan)
        self.assertTrue(self.bridge.set_instance_lan("first", False)["ok"])
        self.assertEqual(yaml.safe_load(self.config.read_text(encoding="utf-8"))["bind-address"], "127.0.0.1")

    def test_runtime_rejects_missing_confirmation_and_restores_config(self):
        self.manager._processes["first"] = SimpleNamespace(poll=lambda: None)
        api = SimpleNamespace(set_lan=lambda enabled: None,
                              request=lambda *args, **kwargs: {"allow-lan": False, "bind-address": "127.0.0.1"})
        original = self.config.read_bytes()
        with patch.object(self.bridge, "_api_for", return_value=api):
            result = self.bridge.set_instance_lan("first", True)
        self.assertFalse(result["ok"])
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.manager.get("first").allow_lan)

    def test_subscription_patch_forces_controller_local_even_if_source_is_wide(self):
        config = self.manager._patched_config({
            "allow-lan": True, "bind-address": "*", "external-controller": "0.0.0.0:19091"},
            17891, 19091, allow_lan=False)
        self.assertFalse(config["allow-lan"])
        self.assertEqual(config["external-controller"], "127.0.0.1:19091")


if __name__ == "__main__":
    unittest.main()
