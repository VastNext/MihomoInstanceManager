"""验证实例互斥、唤起和关闭后可重新启动。"""
import sys
import threading
import subprocess
import unittest
import uuid

from single_instance import SingleInstance


@unittest.skipUnless(sys.platform == "win32", "需要 Windows 命名事件")
class SingleInstanceTests(unittest.TestCase):
    def test_second_instance_activates_primary(self):
        name = "Local\\MihomoTest." + uuid.uuid4().hex
        first = SingleInstance(name)
        second = SingleInstance(name)
        activated = threading.Event()
        try:
            self.assertTrue(first.is_primary)
            self.assertFalse(second.is_primary)
            first.listen(activated.set)
            second.activate()
            self.assertTrue(activated.wait(3))
        finally:
            second.close()
            first.close()
        restarted = SingleInstance(name)
        try:
            self.assertTrue(restarted.is_primary)
        finally:
            restarted.close()

    def test_activation_before_listener_is_not_lost(self):
        name = "Local\\MihomoTest." + uuid.uuid4().hex
        first, second = SingleInstance(name), SingleInstance(name)
        activated = threading.Event()
        try:
            second.activate()
            second.close()
            first.listen(activated.set)
            self.assertTrue(activated.wait(3))
        finally:
            second.close()
            first.close()

    def test_separate_process_signals_existing_instance(self):
        name = "Local\\MihomoTest." + uuid.uuid4().hex
        primary = SingleInstance(name)
        activated = threading.Event()
        try:
            primary.listen(activated.set)
            result = subprocess.run([
                sys.executable, "-c",
                "import sys; from single_instance import SingleInstance; "
                "g=SingleInstance(sys.argv[1]); assert not g.is_primary; g.activate(); g.close()",
                name], capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(activated.wait(3))
        finally:
            primary.close()
