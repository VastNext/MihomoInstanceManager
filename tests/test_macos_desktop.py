import gzip
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import desktop_platform as desktop
import webview_app
from instance_manager import InstanceManager
from language_settings import system_ui_language
from portable_config import default_data_dir
from tray_runtime import TrayRuntime


class MacDesktopTests(unittest.TestCase):
    def setUp(self):
        platform = patch.object(sys, 'platform', 'darwin')
        platform.start()
        self.addCleanup(platform.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_native_assets_and_import(self):
        self.assertEqual(default_data_dir(), Path.home() / 'Library/Application Support/MihomoInstanceManager')
        manager = InstanceManager(self.root)
        self.assertEqual(manager.core_path().name, 'mihomo')
        for machine, asset, cpu in [('arm64', 'arm64', 0x100000c), ('x86_64', 'amd64-compatible', 0x1000007)]:
            with self.subTest(machine=machine), patch('platform.machine', return_value=machine):
                self.assertEqual(desktop.core_asset_name('1'), f'mihomo-darwin-{asset}-v1.gz')
                binary = b'\xcf\xfa\xed\xfe' + cpu.to_bytes(4, 'little') + bytes(4) + b'\x02' + bytes(19)
                source = self.root / '中文 核心'
                desktop.extract_unix_core(io.BytesIO(gzip.compress(binary)), source)
                self.assertEqual(manager.import_core(source).read_bytes(), binary)
                for bad in [b'MZ', binary[:4] + bytes(4) + binary[8:], binary[:12] + bytes(20)]:
                    source.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        manager.import_core(source)
                    self.assertEqual(manager.core_path().read_bytes(), binary)

    def test_desktop_services(self):
        with patch('subprocess.run') as run:
            run.return_value.stdout = '中文'.encode()
            self.assertEqual(webview_app.read_clipboard_text(), '中文')
            webview_app.copy_to_clipboard('中文')
            self.assertEqual(run.call_args.kwargs['input'], '中文'.encode())
            desktop.open_directory(self.root)
            self.assertEqual(run.call_args.args[0], ['/usr/bin/open', str(self.root)])
        bridge = webview_app.Bridge(Mock(data_dir=self.root))
        bridge._window = Mock()
        bridge._window.create_file_dialog.return_value = None
        self.assertEqual(bridge.choose_core_file()['data'], '')
        self.assertFalse(bridge._window.create_file_dialog.call_args.kwargs.get('file_types'))
        manager = Mock(data_dir=self.root)
        tray = TrayRuntime(manager, Mock())
        self.assertFalse(tray.start())
        self.assertTrue(tray.on_closing())
        manager.stop_all.assert_called_once()

    def test_macos_system_language_and_window_activation(self):
        preferred = SimpleNamespace(NSLocale=SimpleNamespace(preferredLanguages=lambda: ['zh-Hans-CN', 'en-US']))
        with patch('language_settings.os.name', 'posix'), patch.dict(sys.modules, {'Foundation': preferred}):
            self.assertEqual(system_ui_language(), 'zh-CN')
        window = Mock()
        helper = SimpleNamespace(callAfter=Mock())
        with patch.dict(sys.modules, {'PyObjCTools': SimpleNamespace(AppHelper=helper)}):
            TrayRuntime(Mock(data_dir=self.root), window).show_window()
        helper.callAfter.assert_called_once_with(window.restore)
        window.show.assert_called_once()

    def test_cocoa_gui_is_selected_for_shared_window(self):
        manager = Mock(data_dir=self.root)
        window = MagicMock()
        tray = Mock()
        token = webview_app._language.set('zh-CN')
        self.addCleanup(webview_app._language.reset, token)
        with patch.object(webview_app, 'InstanceManager', return_value=manager), \
             patch.object(webview_app.webview, 'create_window', return_value=window), \
             patch.object(webview_app.webview, 'start') as start, \
             patch.object(webview_app, 'TrayRuntime', return_value=tray), \
             patch.object(webview_app, 'load_language', return_value='auto'), \
             patch.object(webview_app, 'resolve_language', return_value='en'):
            webview_app._run_window(Mock())
        self.assertEqual(start.call_args.kwargs['gui'], 'cocoa')
        tray.start.assert_called_once()
        manager.stop_all.assert_called_once()

    def test_clipboard_failure_is_localized(self):
        with patch('subprocess.run', side_effect=OSError('unavailable')):
            with self.assertRaises(ValueError) as error:
                webview_app.copy_to_clipboard('hello')
        self.assertIn('剪贴板', str(error.exception))
