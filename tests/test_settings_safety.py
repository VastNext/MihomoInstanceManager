import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from ui_tk_fallback import ManagerApp


def make_item(**overrides):
    fields = dict(id="one", name="实例", source_type="file", source="config.yaml",
                  proxy_port=17890, controller_port=19090, dns_port=0)
    fields.update(overrides)
    return SimpleNamespace(**fields)


class GroupCommandTests(unittest.TestCase):
    """回归：策略组 chip 命令必须各自绑定各自组名（循环晚绑定曾导致全选最后一组）。"""

    def test_each_chip_command_binds_its_own_group(self):
        app = SimpleNamespace(_choose_group=Mock())
        commands = {name: ManagerApp._group_chip_command(app, name)
                    for name in ("节点选择", "流媒体", "AI 服务")}
        for name, command in commands.items():
            with self.subTest(group=name):
                command()
                app._choose_group.assert_called_once_with(name)
                app._choose_group.reset_mock()


class SelectInstanceTests(unittest.TestCase):
    """回归：侧栏切换实例必须重置视图态并触发重绘。"""

    def _app(self, first):
        return SimpleNamespace(
            selected_id=first,
            _gen=0,
            _selected_item=lambda: None,
            _render_sidebar_list=Mock(),
            _render_instances=Mock(),
        )

    def test_switch_resets_view_state(self):
        app = self._app("one")
        app._tab = "连接"
        app._query = "香港"
        app._group = "节点选择"
        app._latency = {"n1": 30}
        app._proxy_data = {"groups": []}
        app._rules = []
        app._dyn_signature = ("stopped",)

        ManagerApp._select_instance(app, "two")

        self.assertEqual(app.selected_id, "two")
        self.assertEqual(app._tab, "代理")
        self.assertEqual(app._query, "")
        self.assertEqual(app._group, "")
        self.assertEqual(app._latency, {})
        self.assertIsNone(app._proxy_data)
        self.assertIsNone(app._rules)
        self.assertEqual(app._dyn_signature, ("init",))
        app._render_sidebar_list.assert_called_once()
        app._render_instances.assert_called_once()

    def test_switch_to_same_instance_is_noop(self):
        app = self._app("one")
        ManagerApp._select_instance(app, "one")
        app._render_sidebar_list.assert_not_called()
        app._render_instances.assert_not_called()


class ConfigPortsMatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        (self.base / "inst1").mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def _app(self):
        return SimpleNamespace(manager=SimpleNamespace(instances_dir=self.base))

    def _write(self, text):
        (self.base / "inst1" / "config.yaml").write_text(text, encoding="utf-8")

    def test_matching_ports_report_ok(self):
        self._write("mixed-port: 37890\nexternal-controller: 127.0.0.1:19093\n")
        self.assertTrue(ManagerApp._config_ports_match(self._app(), "inst1", 37890, 19093))

    def test_mismatched_ports_report_bad(self):
        self._write("mixed-port: 17890\nexternal-controller: 127.0.0.1:19090\n")
        self.assertFalse(ManagerApp._config_ports_match(self._app(), "inst1", 37890, 19093))

    def test_missing_config_reports_bad(self):
        self.assertFalse(ManagerApp._config_ports_match(self._app(), "inst1", 37890, 19093))


class SaveSettingsTests(unittest.TestCase):
    """回归：运行中的实例即使绕过禁用输入也必须拒绝修改端口。"""

    def _save(self, item, port, control):
        captured = {}

        def make_var(value):
            return SimpleNamespace(get=lambda: value)

        app = SimpleNamespace(
            _is_running=lambda _item: True,
            manager=SimpleNamespace(list_instances=lambda: [item]),
            _mutate_instance=lambda instance_id, **fields: captured.setdefault("mutated", fields),
            refresh_instances=Mock(), _render_sidebar_list=Mock(),
            _goto_tab=Mock(), _toast=Mock(),
        )
        error_label = SimpleNamespace(configure=Mock(
            side_effect=lambda **kw: captured.setdefault("error", kw.get("text", ""))))
        ManagerApp._save_settings(app, item,
                                  make_var(item.name), make_var(str(port)), make_var(str(control)),
                                  error_label)
        return captured

    def test_running_instance_rejects_port_change(self):
        item = make_item()
        captured = self._save(item, 11111, 19090)

        self.assertNotIn("mutated", captured)
        self.assertIn("运行中不可修改端口", captured.get("error", ""))

    def test_running_instance_allows_same_ports(self):
        item = make_item()
        # 端口与当前一致时不应触发拒绝
        app = SimpleNamespace(
            _is_running=lambda _item: True,
            manager=SimpleNamespace(list_instances=lambda: [item]),
            _mutate_instance=Mock(side_effect=AssertionError("端口未变不应写清单")),
            refresh_instances=Mock(), _render_sidebar_list=Mock(),
            _goto_tab=Mock(), _toast=Mock(),
        )
        error_label = SimpleNamespace(configure=Mock())
        name_var = SimpleNamespace(get=lambda: "实例")
        port_var = SimpleNamespace(get=lambda: str(item.proxy_port))
        control_var = SimpleNamespace(get=lambda: str(item.controller_port))
        ManagerApp._save_settings(app, item, name_var, port_var, control_var, error_label)
        error_label.configure.assert_not_called()


class RequestDynamicTests(unittest.TestCase):
    """回归：动态请求必须绑定当前选中实例的 API（线程外捕获）。"""

    def test_request_binds_selected_instance(self):
        item = make_item()
        api = SimpleNamespace(request=Mock(return_value={
            "downloadTotal": 1, "uploadTotal": 2, "connections": []}))
        captured = []

        def fake_api_for(instance_id):
            captured.append(instance_id)
            return api

        app = SimpleNamespace(
            _selected_item=lambda: item,
            manager=SimpleNamespace(is_running=lambda _id: True),
            _api_for_instance=fake_api_for,
            _gen=0, _dyn={}, _dyn_signature=("init",), _conn_signature=("x",),
            _apply_summary_text=Mock(), _render_view=Mock(), _tab="代理",
            after=Mock(),
        )

        ManagerApp._request_dynamic(app)

        deadline = time.time() + 2
        while not api.request.called and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(captured, ["one"])
        app.after.assert_called_once()


if __name__ == "__main__":
    unittest.main()
