"""剪贴板 ctypes 原型修复的回归测试：真实 Windows 剪贴板写入 + 读取回环。"""

import sys
import unittest

from webview_app import copy_to_clipboard, read_clipboard_text


@unittest.skipUnless(sys.platform == "win32", "仅 Windows 剪贴板可测")
class ClipboardRoundtripTests(unittest.TestCase):
    def test_short_unicode_text(self):
        text = "中文剪贴板 hello 🎉"
        copy_to_clipboard(text)
        self.assertEqual(read_clipboard_text(), text)

    def test_long_text_not_truncated(self):
        """长文本用于捕获 64 位指针截断：内容跨多段内存写入仍需完整。"""
        text = "mihomo-实例管理器-" * 8000
        copy_to_clipboard(text)
        self.assertEqual(read_clipboard_text(), text)

    def test_overwrite_previous_content(self):
        copy_to_clipboard("第一段")
        copy_to_clipboard("第二段覆盖")
        self.assertEqual(read_clipboard_text(), "第二段覆盖")

    def test_ascii_only(self):
        text = "plain ascii 12345"
        copy_to_clipboard(text)
        self.assertEqual(read_clipboard_text(), text)


if __name__ == "__main__":
    unittest.main()
