"""国际化边界回归：只翻译应用文案，不改动用户数据和核心输出。"""
import ctypes
import ast
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from language_settings import system_ui_language, resolve_language, load_language, save_language, _language, translate
from instance_manager import InstanceManager
from webview_app import Bridge, native_localization


class LanguageTests(unittest.TestCase):
    def test_all_backend_templates_have_matching_parameters_and_english(self):
        root = Path(__file__).resolve().parent.parent
        import re
        for filename in ('webview_app.py', 'instance_manager.py', 'mihomo_api.py', 'portable_config.py', 'tray_runtime.py', 'desktop_platform.py', 'linux_desktop.py'):
            tree = ast.parse((root / filename).read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != 't':
                    continue
                zh, en = [arg.value for arg in node.args[:2]]
                with self.subTest(file=filename, line=node.lineno):
                    fields = lambda text: sorted(re.findall(r'\{(\w+)\}', text))
                    self.assertEqual(fields(zh), fields(en))
                    self.assertNotRegex(en, r'[\u3400-\u9fff]')
                    self.assertEqual(set(fields(en)), {kw.arg for kw in node.keywords})

    def test_translation_preserves_raw_parameters_and_thread_context(self):
        raw = '启动失败 <用户节点> {name}'
        token = _language.set('en')
        try:
            self.assertEqual(translate('错误：{raw}', 'Error: {raw}', raw=raw), 'Error: ' + raw)
        finally:
            _language.reset(token)

    def test_windows_ui_language_and_api_failure(self):
        for code, expected in [(0x0409, 'en'), (0x0804, 'zh-CN'), (0x0404, 'zh-CN')]:
            with self.subTest(code=code), patch('language_settings.os.name', 'nt'), patch.object(
                    ctypes, 'windll', SimpleNamespace(kernel32=SimpleNamespace(
                        GetUserDefaultUILanguage=lambda: code)), create=True):
                self.assertEqual(system_ui_language(), expected)
        with patch('language_settings.os.name', 'nt'), patch.object(
                ctypes, 'windll', SimpleNamespace(kernel32=SimpleNamespace(
                    GetUserDefaultUILanguage=Mock(side_effect=OSError()))), create=True), patch(
                'language_settings.locale.getlocale', side_effect=ValueError()):
            self.assertEqual(system_ui_language(), 'en')

    def test_invalid_json_shapes_and_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'language.json'
            for raw in ['[]', 'null', 'false', '{"language": []}', '{"language": {}}', 'broken']:
                path.write_text(raw, encoding='utf-8')
                self.assertEqual(load_language(path), 'auto')
            for value in ['auto', 'zh-CN', 'en', None, [], {}]:
                expected = value if isinstance(value, str) and value in ('auto', 'zh-CN', 'en') else 'auto'
                self.assertEqual(save_language(path, value), expected)
                self.assertEqual(load_language(path), expected)
            self.assertEqual(resolve_language([], 'zh-TW'), 'zh-CN')


class BridgeLanguageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = Bridge(InstanceManager(Path(self.temp.name)))
        self.bridge.set_language('en')

    def tearDown(self):
        self.temp.cleanup()

    def test_backend_errors_are_localized_at_origin(self):
        result = self.bridge.create_instance('', 'file', '', 17891, 19093)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'Please enter an instance name.')

    def test_native_dialog_filters_follow_saved_language(self):
        self.bridge._window = Mock()
        self.bridge._window.create_file_dialog.return_value = []
        self.bridge.choose_yaml_file()
        self.assertEqual(self.bridge._window.create_file_dialog.call_args.kwargs['file_types'],
                         ('YAML files (*.yaml;*.yml)', 'All files (*.*)'))
        self.bridge.set_language('zh-CN')
        with patch('sys.platform', 'win32'):
            self.bridge.choose_core_file()
        self.assertEqual(self.bridge._window.create_file_dialog.call_args.kwargs['file_types'],
                         ('Windows 程序 (*.exe)', '所有文件 (*.*)'))

    def test_raw_logs_and_user_data_are_unchanged(self):
        folder = self.bridge._manager.instances_dir / 'one'
        folder.mkdir()
        raw = '启动失败 节点选择 <用户内容>\n'
        (folder / 'mihomo.log').write_bytes(raw.encode('utf-8'))
        self.assertEqual(self.bridge.read_log('one')['data'], raw)

    def test_settings_survive_new_bridge_and_invalid_values_follow_system(self):
        path = Path(self.temp.name)
        second = Bridge(InstanceManager(path))
        self.assertEqual(second.get_app_settings()['data']['resolved_language'], 'en')
        with patch('language_settings.system_ui_language', return_value='zh-CN'):
            self.assertEqual(second.set_language('bad')['data'], 'auto')
            self.assertEqual(second.get_app_settings()['data']['resolved_language'], 'zh-CN')

    def test_english_error_does_not_leak_language_into_other_calls(self):
        self.bridge.create_instance('', 'file', '', 17891, 19093)
        self.assertEqual(_language.get(), 'zh-CN')

    def test_native_localization_has_both_languages(self):
        self.assertEqual(native_localization('en')['global.cancel'], 'Cancel')
        self.assertEqual(native_localization('zh-CN')['global.cancel'], '取消')

    def test_native_dialog_cancel_and_selection(self):
        self.bridge._window = Mock()
        self.bridge._window.create_file_dialog.return_value = ('D:/用户选择.yaml',)
        self.assertEqual(self.bridge.choose_yaml_file()['data'], 'D:/用户选择.yaml')
        self.bridge._window.create_file_dialog.return_value = None
        self.assertEqual(self.bridge.choose_yaml_file()['data'], '')

    def test_core_start_error_english_and_raw_failure_preserved(self):
        result = self.bridge.start_instance('one')
        self.assertIn('Mihomo core not found', result['error'])
        with patch.object(self.bridge._manager, 'core_path') as core:
            core.return_value.is_file.return_value = True
            with patch.object(self.bridge._manager, 'start', side_effect=ValueError('原始核心日志')):
                self.assertEqual(self.bridge.start_instance('one')['error'], '原始核心日志')

    def test_proxy_validation_error_is_english(self):
        result = self.bridge.set_download_proxy('https://127.0.0.1:7890')
        self.assertEqual(result['error'], 'Download proxy only supports HTTP (http://).')


if __name__ == '__main__':
    unittest.main()
