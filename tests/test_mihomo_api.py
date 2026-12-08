"""MihomoApi 单元测试：单节点延迟、热加载、策略组选择捕获与恢复。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from instance_manager import Instance, InstanceManager
from mihomo_api import MihomoApi


def make_api() -> tuple[MihomoApi, Path]:
    temp = tempfile.TemporaryDirectory()
    base = Path(temp.name)
    manager = InstanceManager(base)
    manager._save([Instance(id="one", name="实例", source_type="file", source="config.yaml",
                            proxy_port=17890, controller_port=19090)])
    inst_dir = base / "instances" / "one"
    inst_dir.mkdir(parents=True)
    (inst_dir / "config.yaml").write_text(
        "mixed-port: 17890\nexternal-controller: 127.0.0.1:19090\nsecret: s3cret\n",
        encoding="utf-8")
    return MihomoApi(manager, "one"), temp


class NodeDelayTests(unittest.TestCase):
    def setUp(self):
        self.api, self.temp = make_api()

    def tearDown(self):
        self.temp.cleanup()

    def test_ok_delay(self):
        with patch.object(self.api, "request", return_value={"delay": 123}) as req:
            result = self.api.node_delay("香港 01", "http://g/204", 5000)
        self.assertEqual(result, {"status": "ok", "delay": 123})
        path = req.call_args.args[1]
        self.assertIn("/proxies/%E9%A6%99%E6%B8%AF%2001/delay", path)
        self.assertIn("timeout=5000", path)
        self.assertIn("url=http%3A%2F%2Fg%2F204", path)

    def test_http_504_reports_timeout_with_detail(self):
        with patch.object(self.api, "request", side_effect=ValueError(
                'Mihomo API 返回 HTTP 504。 {"message":"An error occurred when testing"}')):
            result = self.api.node_delay("n1", "http://g/204", 5000)
        self.assertEqual(result["status"], "timeout")
        self.assertIn("An error occurred", result["message"])

    def test_other_http_error_reports_error(self):
        with patch.object(self.api, "request",
                          side_effect=ValueError("无法连接该实例的 Mihomo API；请确认实例正在运行。")):
            result = self.api.node_delay("n1", "http://g/204", 5000)
        self.assertEqual(result["status"], "error")
        self.assertIn("无法连接", result["message"])

    def test_missing_delay_reports_timeout(self):
        with patch.object(self.api, "request", return_value={"message": "An error occurred"}):
            result = self.api.node_delay("n1", "http://g/204", 5000)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["message"], "An error occurred")


class ReloadConfigTests(unittest.TestCase):
    def setUp(self):
        self.api, self.temp = make_api()

    def tearDown(self):
        self.temp.cleanup()

    def test_puts_absolute_path_with_force(self):
        target = Path(r"D:\tmp\instances\one\config.yaml")
        with patch.object(self.api, "request") as req:
            self.api.reload_config(target)
        method, path, payload = req.call_args.args
        kwargs = req.call_args.kwargs
        self.assertEqual(method, "PUT")
        self.assertEqual(path, "/configs?force=true")
        self.assertEqual(payload, {"path": str(target)})
        self.assertEqual(kwargs["timeout"], 30)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.api, self.temp = make_api()

    def tearDown(self):
        self.temp.cleanup()

    def test_group_selections_captures_groups_only(self):
        proxies = {
            "节点选择": {"type": "Selector", "now": "n1", "all": ["n1", "n2"]},
            "n1": {"type": "Shadowsocks", "now": "-", "all": []},
        }
        with patch.object(self.api, "request", return_value={"proxies": proxies}):
            self.assertEqual(self.api.group_selections(), {"节点选择": "n1"})

    def test_apply_selections_restores_changed_group(self):
        proxies = {
            "节点选择": {"type": "Selector", "now": "n2", "all": ["n1", "n2"]},
            "已消失组": {"type": "Selector", "now": "n9", "all": ["n8"]},
        }
        with patch.object(self.api, "request", return_value={"proxies": proxies}) as req:
            self.api.apply_selections({"节点选择": "n1", "已消失组": "n9", "未知组": "n1"})
        puts = [c for c in req.call_args_list if c.args[0] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0].args[1], "/proxies/%E8%8A%82%E7%82%B9%E9%80%89%E6%8B%A9")
        self.assertEqual(puts[0].args[2], {"name": "n1"})

    def test_apply_selections_swallows_single_group_failure(self):
        proxies = {"节点选择": {"type": "Selector", "now": "n2", "all": ["n1", "n2"]}}
        responses = [{"proxies": proxies}]

        def fake_request(method, path, payload=None, timeout=6):
            if responses:
                return responses.pop(0)
            raise ValueError("选择恢复失败")

        with patch.object(self.api, "request", side_effect=fake_request):
            # 第一次调用返回组列表；choose 抛错应被吞掉
            self.api.apply_selections({"节点选择": "n1"})


if __name__ == "__main__":
    unittest.main()
