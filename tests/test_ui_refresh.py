import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ui_tk_fallback import ManagerApp


def make_instance():
    return SimpleNamespace(id="one", name="实例", source_type="file", source="config.yaml",
                           proxy_port=17890, controller_port=19090)


def make_app(snapshot, is_running=False):
    item = make_instance()
    return SimpleNamespace(
        instances=[item],
        manager=SimpleNamespace(is_running=lambda _id: is_running),
        refresh_instances=Mock(), _render_instances=Mock(), _render_sidebar_list=Mock(),
        _poll_dynamic=Mock(), _tick=Mock(), after=Mock(),
        winfo_exists=lambda: True,
        _instance_snapshot=snapshot,
    )


class RefreshTests(unittest.TestCase):
    def test_unchanged_instances_do_not_redraw(self):
        unchanged = (("one", "实例", "file", "config.yaml", 17890, 19090, False),)
        app = make_app(lambda: unchanged)

        ManagerApp._tick(app)

        app._render_instances.assert_not_called()
        app._render_sidebar_list.assert_not_called()
        app.after.assert_called_once()

    def test_changed_instance_redraws(self):
        stale = (("one", "实例", "file", "config.yaml", 17890, 19090, False),)
        app = make_app(lambda: stale, is_running=True)
        current = ManagerApp._instance_snapshot(app)
        calls = iter([stale, current])
        app._instance_snapshot = lambda: next(calls)

        ManagerApp._tick(app)

        app._render_instances.assert_called_once()
        app._render_sidebar_list.assert_called_once()


class DynamicPollTests(unittest.TestCase):
    """动态数据只在状态或签名变化时更新文本 / 重绘，避免定时全量重绘。"""

    def _stopped_app(self, signature):
        return SimpleNamespace(
            _selected_item=lambda: None, _is_running=lambda _item: False,
            _dyn_signature=signature, _conn_signature=("stopped",),
            _dyn={"down": 0, "up": 0, "count": 0, "list": []},
            _apply_summary_text=Mock(), _render_view=Mock(), _tab="连接",
        )

    def test_stopped_state_is_marked_once(self):
        app = self._stopped_app(("init",))

        ManagerApp._poll_dynamic(app)
        ManagerApp._poll_dynamic(app)

        self.assertEqual(app._dyn_signature, ("stopped",))
        app._apply_summary_text.assert_called_once()
        app._render_view.assert_called_once()

    def test_already_stopped_poll_does_nothing(self):
        app = self._stopped_app(("stopped",))

        ManagerApp._poll_dynamic(app)

        app._apply_summary_text.assert_not_called()
        app._render_view.assert_not_called()

    def test_apply_dyn_skips_when_signature_unchanged(self):
        data = {"down": 1, "up": 2, "count": 0, "list": []}
        app = SimpleNamespace(
            _gen=1, _dyn=data, _dyn_signature=(1, 2, 0), _conn_signature=("x",),
            _apply_summary_text=Mock(), _render_view=Mock(), _tab="代理",
        )

        ManagerApp._apply_dyn(app, 1, data)

        app._apply_summary_text.assert_not_called()
        app._render_view.assert_not_called()

    def test_apply_dyn_updates_text_on_change(self):
        data = {"down": 5, "up": 6, "count": 3, "list": []}
        app = SimpleNamespace(
            _gen=1, _dyn={}, _dyn_signature=(1, 2, 0), _conn_signature=("x",),
            _apply_summary_text=Mock(), _render_view=Mock(), _tab="代理",
        )

        ManagerApp._apply_dyn(app, 1, data)

        app._apply_summary_text.assert_called_once()
        app._render_view.assert_not_called()

    def test_stale_dyn_response_is_dropped(self):
        data = {"down": 9, "up": 9, "count": 9, "list": []}
        app = SimpleNamespace(
            _gen=2, _dyn={}, _dyn_signature=("init",), _conn_signature=("x",),
            _apply_summary_text=Mock(), _render_view=Mock(), _tab="代理",
        )

        ManagerApp._apply_dyn(app, 1, data)

        app._apply_summary_text.assert_not_called()
        self.assertEqual(app._dyn_signature, ("init",))


if __name__ == "__main__":
    unittest.main()
