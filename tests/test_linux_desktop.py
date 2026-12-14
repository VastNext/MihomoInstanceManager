"""Linux 分支契约；真实 GTK/Wayland 验收必须另做。"""

import gzip
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import portable_config
from instance_manager import InstanceManager
from tray_runtime import TrayRuntime
from test_core_management import FakeResponse


def elf_core(machine=62):
    return b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x02\x00' + machine.to_bytes(2, 'little') + bytes(44)


class LinuxDesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        machine = patch('platform.machine', return_value='x86_64')
        machine.start()
        self.addCleanup(machine.stop)

    def test_xdg_data_path_and_relative_variable_fallback(self):
        with patch.object(sys, 'platform', 'linux'), patch.dict(os.environ, {'XDG_DATA_HOME': str(self.base)}):
            self.assertEqual(portable_config.default_data_dir(), self.base / 'mihomo-instance-manager')
        with patch.object(sys, 'platform', 'linux'), patch.dict(os.environ, {'XDG_DATA_HOME': 'relative'}):
            self.assertEqual(portable_config.default_data_dir(), Path.home() / '.local/share/mihomo-instance-manager')

    def test_linux_import_checks_elf_and_adds_execute_permission(self):
        with patch.object(sys, 'platform', 'linux'):
            manager = InstanceManager(self.base / 'state')
            self.assertEqual(manager.core_path().name, 'mihomo')
            source = self.base / '核心 文件'
            source.write_bytes(elf_core())
            target = manager.import_core(source)
            self.assertEqual(target.read_bytes(), elf_core())
            if os.name != 'nt':
                self.assertTrue(target.stat().st_mode & 0o100)
            for data in (b'MZwindows', elf_core(183), b''):
                source.write_bytes(data)
                with self.assertRaises(ValueError):
                    manager.import_core(source)
                self.assertEqual(target.read_bytes(), elf_core())

    def test_linux_same_path_is_validated_and_executable(self):
        with patch.object(sys, 'platform', 'linux'):
            manager = InstanceManager(self.base)
            target = manager.core_path()
            target.write_bytes(b'MZ')
            with self.assertRaises(ValueError):
                manager.import_core(target)
            target.write_bytes(elf_core())
            target.chmod(0o600)
            manager.import_core(target)
            if os.name != 'nt':
                self.assertTrue(target.stat().st_mode & 0o100)

    def test_linux_activation_schedules_all_window_operations(self):
        with patch.object(sys, 'platform', 'linux'):
            window = Mock()
            runtime = TrayRuntime(Mock(data_dir=self.base), window)
            with patch('linux_desktop.gtk_call') as schedule:
                runtime.show_window()
                window.show.assert_not_called()
                schedule.assert_called_once()
                schedule.call_args.args[0]()
                window.show.assert_called_once()
                window.restore.assert_called_once()

    def test_linux_download_exact_gzip_asset_and_rollback(self):
        with patch.object(sys, 'platform', 'linux'):
            manager = InstanceManager(self.base)
            archive = gzip.compress(elf_core())
            name = 'mihomo-linux-amd64-compatible-v1.gz'
            release = json.dumps({'tag_name': 'v1', 'assets': [{'name': name, 'size': len(archive),
                'browser_download_url': 'https://github.com/MetaCubeX/mihomo/releases/download/v1/' + name}]}).encode()
            for failure in (False, True):
                with patch('instance_manager._open_with_proxy', side_effect=[FakeResponse(release), FakeResponse(archive)]):
                    if failure:
                        with patch.object(manager, 'save_core_path', side_effect=OSError('失败')):
                            with self.assertRaises(ValueError):
                                manager.install_latest_core()
                    else:
                        self.assertEqual(manager.install_latest_core().name, 'mihomo')
                self.assertEqual(manager.core_path().read_bytes(), elf_core())

    def test_linux_tray_never_claims_unverified_icon_visible(self):
        with patch.object(sys, 'platform', 'linux'):
            manager, window = Mock(data_dir=self.base), Mock()
            runtime = TrayRuntime(manager, window)
            with patch.object(runtime, '_create_icon') as create:
                self.assertFalse(runtime.start())
                create.assert_not_called()
            with self.assertRaises(ValueError):
                runtime.set_close_behavior('tray')
            runtime._close_action = 'minimize'
            self.assertEqual(runtime.get_close_behavior(), 'exit')
            self.assertTrue(runtime.on_closing())
            window.hide.assert_not_called()
            manager.stop_all.assert_called_once()

    def test_open_folder_uses_argument_list(self):
        with patch.object(sys, 'platform', 'linux'):
            manager = InstanceManager(self.base)
            folder = manager.instances_dir / 'synthetic'
            folder.mkdir()
            with patch('instance_manager.subprocess.run') as run:
                manager.open_folder('synthetic')
                self.assertEqual(run.call_args.args[0], ['xdg-open', str(folder)])


@unittest.skipUnless(sys.platform in ('linux', 'darwin'), '需要原生文件锁与 Unix socket')
class LinuxSingleInstanceTests(unittest.TestCase):
    def test_activation_before_listen_and_separate_process(self):
        import subprocess
        import uuid
        from single_instance import SingleInstance
        name = 'test-' + uuid.uuid4().hex
        primary = SingleInstance(name)
        self.addCleanup(primary.close)
        script = ('import sys; from single_instance import SingleInstance; '
                  'g=SingleInstance(sys.argv[1]); assert not g.is_primary; g.activate(); g.close()')
        result = subprocess.run([sys.executable, '-c', script, name], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        event = threading.Event()
        primary.listen(event.set)
        self.assertTrue(event.wait(3))

    def test_crashed_primary_releases_lock_and_stale_socket(self):
        import subprocess
        import uuid
        from single_instance import SingleInstance
        name = 'test-' + uuid.uuid4().hex
        script = ('import os,sys; from single_instance import SingleInstance; '
                  'g=SingleInstance(sys.argv[1]); assert g.is_primary; os._exit(0)')
        result = subprocess.run([sys.executable, '-c', script, name], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        primary = SingleInstance(name)
        self.addCleanup(primary.close)
        self.assertTrue(primary.is_primary)

    def test_competing_handles_activate_and_reacquire(self):
        from single_instance import SingleInstance
        import uuid
        name = 'test-' + uuid.uuid4().hex
        first = SingleInstance(name)
        self.addCleanup(first.close)
        second = SingleInstance(name)
        self.addCleanup(second.close)
        self.assertTrue(first.is_primary)
        self.assertFalse(second.is_primary)
        event = threading.Event()
        first.listen(event.set)
        second.activate()
        self.assertTrue(event.wait(3))
        second.close()
        first.close()
        third = SingleInstance(name)
        self.addCleanup(third.close)
        self.assertTrue(third.is_primary)


class LinuxArchiveTests(unittest.TestCase):
    def test_gtk_clipboard_dispatches_and_propagates_errors(self):
        from linux_desktop import gtk_call, clipboard_text
        from types import SimpleNamespace
        clipboard = Mock()
        clipboard.wait_for_text.return_value = '中文'
        gtk = SimpleNamespace(Clipboard=SimpleNamespace(get=lambda selection: clipboard))
        glib = SimpleNamespace(idle_add=lambda fn: fn(), MainContext=SimpleNamespace(
            default=lambda: SimpleNamespace(is_owner=lambda: False)))
        gdk = SimpleNamespace(SELECTION_CLIPBOARD=1)
        with patch('linux_desktop._gtk', return_value=(gtk, gdk, glib)):
            self.assertEqual(clipboard_text(), '中文')
            clipboard_text('复制')
            clipboard.set_text.assert_called_once_with('复制', -1)
            clipboard.store.assert_called_once()
            with self.assertRaises(ValueError):
                gtk_call(lambda: (_ for _ in ()).throw(ValueError('失败')))

    def test_linux_bridge_uses_native_helpers_and_filter(self):
        import webview_app
        with patch.object(sys, 'platform', 'linux'), patch('linux_desktop.clipboard_text') as clipboard:
            webview_app.copy_to_clipboard('中文')
            webview_app.read_clipboard_text()
            self.assertEqual(clipboard.call_count, 2)
            bridge = webview_app.Bridge(Mock())
            bridge._manager = None
            bridge._window = Mock()
            bridge._window.create_file_dialog.return_value = None
            self.assertEqual(bridge.choose_core_file()['data'], '')
            self.assertNotIn('*.exe', str(bridge._window.create_file_dialog.call_args))

    def test_gzip_is_bounded_and_rejects_truncation_and_wrong_format(self):
        from desktop_platform import extract_unix_core
        platform = patch.object(sys, 'platform', 'linux')
        platform.start()
        self.addCleanup(platform.stop)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'core'
            for payload in (gzip.compress(elf_core())[:-4], gzip.compress(b'MZ'), gzip.compress(elf_core() * 8)):
                with self.assertRaises((ValueError, EOFError, OSError)):
                    extract_unix_core(io.BytesIO(payload), target, limit=128)
            extract_unix_core(io.BytesIO(gzip.compress(elf_core())), target, limit=128)
            self.assertEqual(target.read_bytes(), elf_core())

    def test_unsupported_architecture_fails_before_network(self):
        from desktop_platform import core_asset_name
        with patch.object(sys, 'platform', 'linux'), patch('platform.machine', return_value='aarch64'):
            with self.assertRaises(ValueError):
                core_asset_name('1')


if __name__ == '__main__':
    unittest.main()
