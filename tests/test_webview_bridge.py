"""webview 桥接层最小测试：方法存在性、结果包装、代理默认值、设置校验。"""

import inspect
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from instance_manager import DEFAULT_DOWNLOAD_PROXY, Instance, InstanceManager
from webview_app import (Bridge, api_method, config_ports_match,
                         validate_instance_settings)

REQUIRED_METHODS = (
    "list_instances", "create_instance", "delete_instance", "start_instance",
    "stop_instance", "proxies", "set_mode", "choose_node", "test_delay",
    "test_node_delay", "dynamic", "close_connection", "close_all_connections",
    "rules", "read_log", "update_subscription", "save_settings", "open_folder",
    "core_info", "install_core", "choose_core_file", "save_core_path",
    "copy_text", "choose_yaml_file",
)


class ApiMethodTests(unittest.TestCase):
    def test_success_wraps_data(self):
        class Target:
            @api_method
            def value(self):
                return {"n": 1}

        self.assertEqual(Target().value(), {"ok": True, "data": {"n": 1}})

    def test_error_wraps_message(self):
        class Target:
            @api_method
            def boom(self):
                raise ValueError("出错了")

        result = Target().boom()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "出错了")


class BridgeSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = Bridge(InstanceManager(Path(self.temp.name)))

    def tearDown(self):
        self.temp.cleanup()

    def test_required_methods_exist(self):
        for name in REQUIRED_METHODS:
            with self.subTest(method=name):
                self.assertTrue(callable(getattr(self.bridge, name, None)))

    def test_create_failure_hides_subscription_url(self):
        from unittest.mock import patch
        secret_url = "https://example.com/subscribe?token=private-value"
        with patch.object(self.bridge._manager, "create", side_effect=ValueError(secret_url)):
            result = self.bridge.create_instance("订阅", "url", secret_url, 17891, 19093)
        self.assertFalse(result["ok"])
        self.assertNotIn("private-value", result["error"])

    def test_public_attributes_are_methods_only(self):
        """回归：Bridge 不得有公开非方法属性。

        pywebview 生成 JS 桥接时会递归扫描公开属性（util.get_functions），
        公开的 manager/window 等富对象会一路扫进 .NET 类型并崩溃，
        导致 pywebviewready 永不触发、前端报 "bridge[name] is not a function"。
        """
        import inspect
        for name in dir(self.bridge):
            if name.startswith("_"):
                continue
            attr = getattr(self.bridge, name)
            with self.subTest(attribute=name):
                self.assertTrue(inspect.ismethod(attr),
                                f"公开属性 {name} 不是方法，pywebview 扫描器会递归进入它")

    def test_frontend_calls_match_bridge_methods(self):
        """回归：ui-preview.html 里 call('…') 的每个方法名都必须在 Bridge 上可调用。

        曾因 pywebview api 未就绪导致 "bridge[name] is not a function"；
        该类问题一半源于 JS 与 Python 方法名漂移，此测试锁定两侧一致。
        """
        html = Path(__file__).resolve().parent.parent / "ui-preview.html"
        text = html.read_text(encoding="utf-8")
        called = sorted(set(__import__("re").findall(r"call\('([a-z_]+)'", text)))
        self.assertTrue(called, "未在 ui-preview.html 中找到任何 call('…') 调用")
        for name in called:
            with self.subTest(method=name):
                attr = getattr(self.bridge, name, None)
                self.assertTrue(callable(attr), f"前端调用了不存在的桥接方法：{name}")
                self.assertFalse(name.startswith("_"))

    def test_list_instances_includes_running_and_error(self):
        self.bridge._manager._save([
            Instance(id="one", name="实例", source_type="file", source="config.yaml",
                     proxy_port=17890, controller_port=19090),
            Instance(id="two", name="另一实例", source_type="url", source="https://example.com/sub",
                     proxy_port=27890, controller_port=29090),
        ])
        self.bridge._manager._processes["one"] = SimpleNamespace(poll=lambda: None)
        self.bridge._last_error["two"] = "示例错误"

        result = self.bridge.list_instances()
        self.assertTrue(result["ok"])
        rows = {row["id"]: row for row in result["data"]}
        self.assertTrue(rows["one"]["running"])
        self.assertFalse(rows["two"]["running"])
        self.assertEqual(rows["two"]["error"], "示例错误")
        self.assertEqual(rows["one"]["source_label"], "config.yaml")


class ProxyDefaultTests(unittest.TestCase):
    def test_install_core_proxy_defaults_to_saved_setting(self):
        signature = inspect.signature(InstanceManager.install_latest_core)
        self.assertIsNone(signature.parameters["proxy"].default)
        self.assertEqual(DEFAULT_DOWNLOAD_PROXY, "http://127.0.0.1:7890")
        with tempfile.TemporaryDirectory() as temp:
            manager = InstanceManager(Path(temp))
            self.assertEqual(manager.get_download_proxy(), DEFAULT_DOWNLOAD_PROXY)

    def test_core_opener_uses_proxy_handler_when_configured(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = InstanceManager(Path(temp))
            proxied = manager._core_opener("http://127.0.0.1:7890")
            handlers = [h for h in proxied.handlers if isinstance(h, urllib.request.ProxyHandler)]
            self.assertEqual(len(handlers), 1)
            self.assertEqual(handlers[0].proxies, {"http": "http://127.0.0.1:7890",
                                                   "https": "http://127.0.0.1:7890"})
            direct = manager._core_opener("")
            handlers = [h for h in direct.handlers if isinstance(h, urllib.request.ProxyHandler)]
            self.assertEqual(handlers, [], "显式直连必须忽略环境代理")


class ValidateSettingsTests(unittest.TestCase):
    def test_ok_case(self):
        error = validate_instance_settings("实例", 17890, 19090, False,
                                           (17890, 19090), set())
        self.assertEqual(error, "")

    def test_running_rejects_port_change(self):
        error = validate_instance_settings("实例", 11111, 19090, True,
                                           (17890, 19090), set())
        self.assertIn("运行中不可修改端口", error)

    def test_reserved_and_conflicting_ports_rejected(self):
        self.assertIn("保留", validate_instance_settings(
            "实例", 7890, 19090, False, (17890, 19090), set()))
        self.assertIn("不能相同", validate_instance_settings(
            "实例", 17890, 17890, False, (17890, 19090), set()))
        self.assertIn("已由其他实例", validate_instance_settings(
            "实例", 17890, 19090, False, (17890, 19090), {17890}))

    def test_config_ports_match(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "inst").mkdir()
            (base / "inst" / "config.yaml").write_text(
                "mixed-port: 37890\nexternal-controller: 127.0.0.1:19093\n", encoding="utf-8")
            self.assertTrue(config_ports_match(base, "inst", 37890, 19093))
            self.assertFalse(config_ports_match(base, "inst", 1, 2))
            self.assertFalse(config_ports_match(base, "missing", 1, 2))


class GroupOrderTests(unittest.TestCase):
    """回归：策略组展示顺序对齐 Clash Verge——按订阅配置声明顺序，GLOBAL 沉底。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.manager = InstanceManager(self.base)
        self.manager._save([Instance(id="one", name="实例", source_type="file",
                                     source="config.yaml", proxy_port=17890,
                                     controller_port=19090)])
        (self.base / "instances" / "one").mkdir(parents=True)
        (self.base / "instances" / "one" / "config.yaml").write_text(
            "proxy-groups:\n"
            "  - {name: 节点选择, type: select}\n"
            "  - {name: AI, type: select}\n"
            "  - {name: 流媒体, type: select}\n",
            encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_groups_follow_config_declaration_with_global_last(self):
        api_stub = SimpleNamespace(
            mode=lambda: "rule",
            # MihomoApi.proxies() 返回已解包的 {组名: 数据} 字典
            proxies=lambda: {
                "AI": {"type": "Selector", "now": "n1", "all": ["n1", "n2"]},
                "GLOBAL": {"type": "Selector", "now": "DIRECT", "all": ["节点选择", "AI"]},
                "节点选择": {"type": "Selector", "now": "n1", "all": ["n1", "n2"]},
                "流媒体": {"type": "Selector", "now": "n1", "all": ["n1"]},
                "DIRECT": {"type": "Direct", "now": "-", "all": []},
            })
        bridge = Bridge(self.manager)
        with patch("webview_app.MihomoApi", lambda manager, instance_id: api_stub):
            result = bridge.proxies("one")
        names = [g["name"] for g in result["data"]["groups"]]
        self.assertEqual(names, ["节点选择", "AI", "流媒体", "GLOBAL"])


if __name__ == "__main__":
    unittest.main()
