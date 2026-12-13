"""托盘运行时单测：关闭行为、托盘回调、设置持久化。"""

import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

from tray_runtime import (DEFAULT_CLOSE_ACTION, TrayRuntime,
                          build_icon_image)

ROOT = Path(__file__).resolve().parent.parent


class FakeWindow:
    def __init__(self):
        self.hidden = 0
        self.shown = 0
        self.destroyed = 0
        self.hidden_event = threading.Event()
        self.destroyed_event = threading.Event()

    def hide(self):
        self.hidden += 1
        self.hidden_event.set()

    def show(self):
        self.shown += 1

    def destroy(self):
        self.destroyed += 1
        self.destroyed_event.set()


class FakeManager:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.stop_all_calls = 0

    def stop_all(self):
        self.stop_all_calls += 1


class FakeIcon:
    def __init__(self):
        self.started = 0
        self.stopped = 0

    def run_detached(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class TrayRuntimeTests(unittest.TestCase):
    def setUp(self):
        windows = patch('sys.platform', 'win32')
        windows.start()
        self.addCleanup(windows.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.settings = self.base / "tray-settings.json"

    def tearDown(self):
        self.temp.cleanup()

    def _runtime(self, action=None):
        manager = FakeManager(self.base)
        window = FakeWindow()
        created = []

        def factory():
            icon = FakeIcon()
            created.append(icon)
            return icon

        runtime = TrayRuntime(manager, window, settings_path=self.settings,
                              icon_factory=factory)
        if action is not None and action != runtime.close_action:
            runtime.set_close_action(action)
        return runtime, manager, window, created

    def test_default_action_is_quit(self):
        runtime, _, _, _ = self._runtime()
        self.assertEqual(DEFAULT_CLOSE_ACTION, "quit")
        self.assertEqual(runtime.close_action, "quit")
        self.assertFalse(runtime.hides_on_close())

    def test_close_action_persists_and_reloads(self):
        runtime, _, _, _ = self._runtime()
        runtime.set_close_action("minimize")
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"close_action": "minimize"})

        reloaded, _, _, _ = self._runtime()
        self.assertEqual(reloaded.close_action, "minimize")
        self.assertTrue(reloaded.hides_on_close())

    def test_frontend_behavior_maps_to_stored_action(self):
        runtime, _, _, _ = self._runtime()
        self.assertEqual(runtime.get_close_behavior(), "exit")

        runtime.set_close_behavior("tray")
        self.assertEqual(runtime.close_action, "minimize")
        self.assertEqual(runtime.get_close_behavior(), "tray")
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"close_action": "minimize"})

        with self.assertRaises(ValueError):
            runtime.set_close_behavior("minimize")
        self.assertEqual(runtime.close_action, "minimize")

    def test_invalid_action_rejected(self):
        runtime, _, _, _ = self._runtime()
        with self.assertRaises(ValueError):
            runtime.set_close_action("suspend")
        self.assertEqual(runtime.close_action, "quit")

    def test_failed_settings_write_does_not_change_close_action(self):
        runtime, _, _, _ = self._runtime()
        from unittest.mock import patch
        with patch.object(runtime, "_save_close_action", side_effect=OSError("不可写")):
            with self.assertRaises(OSError):
                runtime.set_close_action("minimize")
        self.assertEqual(runtime.close_action, "quit")

    def test_corrupt_settings_falls_back_to_default(self):
        self.settings.write_text("{not json", encoding="utf-8")
        runtime, _, _, _ = self._runtime()
        self.assertEqual(runtime.close_action, "quit")

    def test_quit_close_stops_all_instances(self):
        runtime, manager, window, created = self._runtime("quit")
        runtime.start()

        self.assertTrue(runtime.on_closing())

        self.assertEqual(manager.stop_all_calls, 1)
        self.assertEqual(created[0].stopped, 1)
        self.assertEqual(window.hidden, 0)

    def test_minimize_close_hides_window_and_keeps_instances(self):
        runtime, manager, window, created = self._runtime("minimize")

        # 未预先 start 时，关闭回调应先启动托盘再隐藏窗口。
        self.assertFalse(runtime.on_closing())
        self.assertTrue(window.hidden_event.wait(2))

        self.assertEqual(window.hidden, 1)
        self.assertEqual(manager.stop_all_calls, 0)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].started, 1)

    def test_closing_callback_accepts_window_argument(self):
        runtime, _, _, _ = self._runtime("quit")
        self.assertTrue(runtime.on_closing(FakeWindow()))

    def test_minimize_without_tray_falls_back_to_quit(self):
        self.settings.write_text(json.dumps({"close_action": "minimize"}),
                                 encoding="utf-8")
        manager = FakeManager(self.base)
        window = FakeWindow()

        def failing_factory():
            raise RuntimeError("托盘不可用")

        runtime = TrayRuntime(manager, window, settings_path=self.settings,
                              icon_factory=failing_factory)

        self.assertTrue(runtime.on_closing())

        self.assertEqual(window.hidden, 0)
        self.assertEqual(manager.stop_all_calls, 1)

    def test_default_settings_path_lives_in_manager_data_dir(self):
        runtime = TrayRuntime(FakeManager(self.base), FakeWindow(),
                              icon_factory=FakeIcon)
        runtime.set_close_action("minimize")
        self.assertTrue((self.base / "tray-settings.json").is_file())

    def test_tray_callbacks_show_and_quit(self):
        runtime, manager, window, created = self._runtime()
        runtime.start()
        self.assertEqual(created[0].started, 1)

        runtime._on_show()
        self.assertEqual(window.shown, 1)

        runtime._on_quit()
        self.assertTrue(window.destroyed_event.wait(2))
        self.assertEqual(manager.stop_all_calls, 1)
        self.assertEqual(created[0].stopped, 1)
        self.assertEqual(window.destroyed, 1)

    def test_quit_is_idempotent_and_window_destroy_allows_close(self):
        runtime, manager, window, created = self._runtime()
        runtime.start()

        runtime._on_quit()
        self.assertTrue(window.destroyed_event.wait(2))
        self.assertTrue(runtime.on_closing())

        self.assertEqual(manager.stop_all_calls, 1)
        self.assertEqual(created[0].stopped, 1)
        self.assertEqual(window.destroyed, 1)

    def test_closing_does_not_hide_on_gui_thread(self):
        runtime, _, window, _ = self._runtime("minimize")
        caller = threading.get_ident()
        threads = []
        window.hide = lambda: (threads.append(threading.get_ident()), window.hidden_event.set())
        self.assertFalse(runtime.on_closing())
        self.assertTrue(window.hidden_event.wait(2))
        self.assertNotEqual(threads[0], caller)

    def test_request_exit_only_stops_once_for_repeated_requests(self):
        runtime, manager, window, _ = self._runtime("minimize")
        runtime.request_exit()
        runtime.request_exit()
        self.assertTrue(window.destroyed_event.wait(2))
        self.assertEqual(manager.stop_all_calls, 1)
        self.assertEqual(window.destroyed, 1)

    def test_start_is_idempotent_and_stop_is_safe(self):
        runtime, _, _, created = self._runtime()
        self.assertTrue(runtime.start())
        self.assertTrue(runtime.start())
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].started, 1)

        runtime.stop()
        runtime.stop()
        self.assertEqual(created[0].stopped, 1)


class TrayAssetTests(unittest.TestCase):
    def test_packaged_icon_assets_exist(self):
        from PIL import Image

        ico = ROOT / "assets" / "app.ico"
        png = ROOT / "assets" / "tray.png"
        self.assertTrue(ico.is_file())
        self.assertTrue(png.is_file())

        with Image.open(ico) as image:
            self.assertEqual(image.format, "ICO")
            self.assertIn((256, 256), image.info.get("sizes", set()))
        with Image.open(png) as image:
            self.assertEqual(image.size, (256, 256))

    def test_build_icon_image_returns_square_rgba(self):
        image = build_icon_image(64, supersample=1)
        self.assertEqual(image.size, (64, 64))
        self.assertEqual(image.mode, "RGBA")


if __name__ == "__main__":
    unittest.main()
