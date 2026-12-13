"""运行中实例订阅热更新测试：候选校验、热加载、失败回滚、端口持续监听、错误脱敏。"""

import http.server
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from instance_manager import Instance, InstanceManager
from webview_app import Bridge, port_responds, sanitize_error

import yaml


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def minimal_yaml(nodes) -> str:
    lines = ["proxies:"]
    for name in nodes:
        lines.append(f"  - {{name: {name}, type: socks5, server: 127.0.0.1, port: 1080}}")
    lines.append("proxy-groups:")
    lines.append("  - {name: 节点选择, type: select, proxies: [" + ", ".join(nodes) + "]}")
    lines.append("rules:")
    lines.append("  - MATCH,节点选择")
    return "\n".join(lines)


class FakeController:
    """模拟 mihomo 控制器：记录请求、校验 Bearer、可编程 PUT /configs 状态码。

    runtime_config 表示控制器“实际运行”的配置；只有 PUT /configs 返回 204 且
    apply_config 为真时，才会从磁盘配置同步，用于模拟“已受理但未生效”。
    """

    def __init__(self, port: int, secret: str, proxies: dict,
                 runtime_config: dict | None = None):
        self.requests: list[dict] = []
        self.config_put_status = 204
        self.apply_config = True
        # 模拟 mihomo 重载后策略组选择被重置，用于验证节点选择恢复
        self.proxies = proxies
        self.flip_now_on_reload = True
        self.runtime_config = dict(runtime_config or {"mode": "rule", "mixed-port": 0})
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _authorized(self) -> bool:
                if self.headers.get("Authorization") != f"Bearer {secret}":
                    self.send_error(401)
                    return False
                return True

            def _json(self, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if not self._authorized():
                    return
                outer.requests.append({"method": "GET", "path": self.path, "body": ""})
                if self.path == "/proxies":
                    self._json({"proxies": outer.proxies})
                elif self.path == "/configs":
                    self._json(outer.runtime_config)
                elif self.path == "/version":
                    self._json({"version": "test"})
                else:
                    self.send_error(404)

            def do_PUT(self):
                if not self._authorized():
                    return
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length) if length else b""
                body_text = body.decode("utf-8", "replace")
                outer.requests.append({"method": "PUT", "path": self.path, "body": body_text})
                if self.path.startswith("/configs"):
                    if outer.config_put_status == 204:
                        if outer.apply_config:
                            outer.apply_from_path(body_text)
                        if outer.flip_now_on_reload:
                            for data in outer.proxies.values():
                                data["now"] = "DIRECT"
                    self.send_response(outer.config_put_status)
                    self.end_headers()
                else:
                    self.send_response(204)
                    self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def apply_from_path(self, body_text: str) -> None:
        """按 PUT 请求负载中的 path 读取磁盘配置，同步到“实际运行”配置。"""
        try:
            path = Path(json.loads(body_text)["path"])
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (KeyError, ValueError, OSError, yaml.YAMLError, TypeError):
            return
        if not isinstance(config, dict):
            return
        for key in ("mixed-port", "allow-lan", "bind-address", "external-controller", "mode"):
            if key in config:
                self.runtime_config[key] = config[key]

    def puts_configs(self):
        return [r for r in self.requests
                if r["method"] == "PUT" and r["path"].startswith("/configs")]

    def get_config_calls(self):
        return [r for r in self.requests
                if r["method"] == "GET" and r["path"] == "/configs"]

    def put_group_bodies(self):
        return [json.loads(r["body"]) for r in self.requests
                if r["method"] == "PUT" and r["path"].startswith("/proxies/")]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class SubscriptionUpdateTests(unittest.TestCase):
    """运行中实例热更新全流程（file 订阅源，fake 控制器 + 占位代理端口）。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.manager = InstanceManager(self.base)
        self.proxy_port = free_port()
        self.controller_port = free_port()
        self.secret = "test-secret"
        self.source = self.base / "sub.yaml"
        self.source.write_text(minimal_yaml(["旧节点A"]), encoding="utf-8")
        self.manager._save([Instance(id="one", name="实例", source_type="file",
                                     source=str(self.source), proxy_port=self.proxy_port,
                                     controller_port=self.controller_port)])
        # 假核心文件：_update_running 要求核心存在；校验调用在测试中被 mock
        self.manager.core_dir.mkdir(parents=True, exist_ok=True)
        self.manager.core_path().write_bytes(b"fake-core")
        inst_dir = self.base / "instances" / "one"
        inst_dir.mkdir(parents=True)
        self.config_path = inst_dir / "config.yaml"
        self.config_path.write_text(
            f"mixed-port: {self.proxy_port}\n"
            f"external-controller: 127.0.0.1:{self.controller_port}\n"
            f"secret: {self.secret}\n" + minimal_yaml(["旧节点A"]), encoding="utf-8")
        self.controller = FakeController(
            self.controller_port, self.secret,
            {"节点选择": {"type": "Selector", "now": "旧节点A", "all": ["旧节点A"]}},
            runtime_config={"mode": "rule", "mixed-port": self.proxy_port,
                            "allow-lan": False, "bind-address": "127.0.0.1"})
        self.bridge = Bridge(self.manager)
        self.bridge.set_language('zh-CN')
        self.bridge._manager._processes["one"] = SimpleNamespace(poll=lambda: None)
        self.proxy_sock = socket.socket()
        self.proxy_sock.bind(("127.0.0.1", self.proxy_port))
        self.proxy_sock.listen(5)

    def tearDown(self):
        self.proxy_sock.close()
        self.controller.close()
        self.temp.cleanup()

    def _refresh_source(self, nodes):
        self.source.write_text(minimal_yaml(nodes), encoding="utf-8")

    def _refresh_source_with_dns(self, nodes):
        self.source.write_text(
            minimal_yaml(nodes) + "\ndns:\n  enable: true\n  listen: 0.0.0.0:53\n",
            encoding="utf-8")

    def test_valid_update_hot_reloads_and_keeps_port_listening(self):
        self._refresh_source(["旧节点A", "新节点B"])
        with patch("instance_manager.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stdout="")) as run_mock:
            result = self.bridge.update_subscription("one")

        self.assertTrue(result["ok"], result)
        text = self.config_path.read_text(encoding="utf-8")
        self.assertIn("新节点B", text)
        self.assertIn(f"secret: {self.secret}", text, "运行中更新必须复用旧 controller secret")
        self.assertEqual(len(run_mock.call_args_list), 1)
        cmd = run_mock.call_args.args[0]
        self.assertIn("-t", cmd)
        self.assertIn("-f", cmd)
        self.assertIn(str(self.base / "instances" / "one" / "config.candidate.yaml"), cmd)
        self.assertIn("-d", cmd)
        self.assertIn(str(self.base / "instances" / "one"), cmd)

        puts = self.controller.puts_configs()
        self.assertEqual(len(puts), 1, "成功时只应有一次 PUT /configs")
        payload = json.loads(puts[0]["body"])
        self.assertEqual(payload["path"], str(self.config_path))
        self.assertTrue(Path(payload["path"]).is_absolute())
        self.assertIn("force=true", puts[0]["path"])

        # mihomo 重载后选择被重置为 DIRECT，桥接层应恢复原节点
        self.assertEqual(self.controller.put_group_bodies(), [{"name": "旧节点A"}])
        # 热加载后执行了 GET /configs 核查（控制器可响应）
        self.assertTrue(self.controller.get_config_calls())

        self.assertFalse((self.base / "instances" / "one" / "config.candidate.yaml").exists())
        backups = list((self.base / "instances" / "one").glob("config.yaml*.bak"))
        self.assertTrue(backups, "替换前必须留有旧配置备份")
        self.assertTrue(port_responds(self.proxy_port), "代理端口必须持续监听")

    def test_invalid_yaml_source_rejected_without_touching_config(self):
        self.source.write_text("a: [", encoding="utf-8")
        with patch("instance_manager.subprocess.run") as run_mock:
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"])
        self.assertIn("YAML", result["error"])
        run_mock.assert_not_called()
        self.assertIn("旧节点A", self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(self.controller.puts_configs(), [])
        self.assertFalse((self.base / "instances" / "one" / "config.candidate.yaml").exists())
        self.assertTrue(port_responds(self.proxy_port))

    def test_failed_validation_rejected_and_candidate_removed(self):
        self._refresh_source(["旧节点A", "新节点B"])
        with patch("instance_manager.subprocess.run",
                   return_value=SimpleNamespace(returncode=1, stdout="proxy type invalid\n")):
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"])
        self.assertIn("校验失败", result["error"])
        self.assertIn("proxy type invalid", result["error"])
        self.assertIn("旧节点A", self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("新节点B", self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(self.controller.puts_configs(), [])
        self.assertFalse((self.base / "instances" / "one" / "config.candidate.yaml").exists())
        self.assertTrue(port_responds(self.proxy_port))

    def test_reload_failure_restores_config_and_reverts_running_state(self):
        self._refresh_source(["旧节点A", "新节点B"])
        self.controller.config_put_status = 500
        with patch("instance_manager.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stdout="")):
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"])
        message = result["error"]
        self.assertIn("已恢复原配置", message)
        self.assertIn("HTTP 500", message)
        text = self.config_path.read_text(encoding="utf-8")
        self.assertIn("旧节点A", text)
        self.assertNotIn("新节点B", text)
        # 第一次热加载 + 一次回退
        self.assertEqual(len(self.controller.puts_configs()), 2)
        self.assertTrue(port_responds(self.proxy_port))

    def test_controller_returns_204_without_applying_is_treated_as_failure(self):
        """PUT 返回 204 但运行配置仍是旧值时必须回滚，不能伪报热加载成功。"""
        self.source.write_text(
            minimal_yaml(["旧节点A", "新节点B"]) + "\nmode: global\n", encoding="utf-8")
        self.controller.apply_config = False
        with patch("instance_manager.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stdout="")):
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"], "控制器未应用新配置时不得报告成功")
        self.assertIn("未应用新配置", result["error"])
        self.assertIn("已恢复原配置", result["error"])
        text = self.config_path.read_text(encoding="utf-8")
        self.assertIn("旧节点A", text)
        self.assertNotIn("新节点B", text)
        self.assertNotIn("mode: global", text)
        self.assertTrue(port_responds(self.proxy_port))

    def test_reload_failure_rolls_back_dns_port_in_manifest(self):
        """提交阶段写入清单的 DNS 端口，热加载失败后必须随配置一起回滚。"""
        self._refresh_source_with_dns(["旧节点A", "新节点B"])
        self.controller.config_put_status = 500
        committed = {}
        original_commit = self.manager.commit_candidate

        def spy_commit(instance, candidate):
            backup = original_commit(instance, candidate)
            committed["dns_port"] = self.manager.get(instance.id).dns_port
            return backup

        with patch.object(self.manager, "commit_candidate", side_effect=spy_commit), \
                patch.object(InstanceManager, "_allocate_dns_port", return_value=15353), \
                patch("instance_manager.subprocess.run",
                      return_value=SimpleNamespace(returncode=0, stdout="")):
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"], result)
        self.assertIn("已恢复原配置", result["error"])
        self.assertEqual(committed.get("dns_port"), 15353, "提交时应把 DNS 端口写入清单")
        self.assertEqual(self.manager.get("one").dns_port, 0, "热加载失败后清单 DNS 端口必须回滚")
        text = self.config_path.read_text(encoding="utf-8")
        self.assertIn("旧节点A", text)
        self.assertNotIn("新节点B", text)
        self.assertTrue(port_responds(self.proxy_port))

    def test_error_message_hides_subscription_url(self):
        url = "https://secret.example.com/sub?token=abc123"
        self.manager._save([Instance(id="one", name="实例", source_type="url", source=url,
                                     proxy_port=self.proxy_port,
                                     controller_port=self.controller_port)])
        with patch.object(InstanceManager, "_fetch_url",
                          side_effect=ValueError("订阅获取失败（https://secret.example.com 不可达）")):
            result = self.bridge.update_subscription("one")

        self.assertFalse(result["ok"])
        self.assertNotIn("secret.example.com", result["error"])
        self.assertNotIn("https://", result["error"])
        self.assertIn("已隐去", result["error"])

    def test_concurrent_update_rejected(self):
        self.bridge._updating.add("one")
        try:
            result = self.bridge.update_subscription("one")
            self.assertFalse(result["ok"])
            self.assertIn("正在更新", result["error"])
        finally:
            self.bridge._updating.discard("one")


class StoppedInstanceUpdateTests(unittest.TestCase):
    """未运行实例仍走原 update() 路径，直接写 config.yaml。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.manager = InstanceManager(self.base)
        self.source = self.base / "sub.yaml"
        self.source.write_text(minimal_yaml(["旧节点A"]), encoding="utf-8")
        self.manager._save([Instance(id="one", name="实例", source_type="file",
                                     source=str(self.source), proxy_port=17890,
                                     controller_port=19090)])
        inst_dir = self.base / "instances" / "one"
        inst_dir.mkdir(parents=True)
        self.config_path = inst_dir / "config.yaml"
        self.config_path.write_text(minimal_yaml(["旧节点A"]), encoding="utf-8")
        self.bridge = Bridge(self.manager)
        self.bridge.set_language('zh-CN')

    def tearDown(self):
        self.temp.cleanup()

    def test_stopped_update_writes_config_directly(self):
        self.source.write_text(minimal_yaml(["新节点B"]), encoding="utf-8")
        result = self.bridge.update_subscription("one")
        self.assertTrue(result["ok"], result)
        self.assertIn("新节点B", self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("config.candidate.yaml",
                         [p.name for p in (self.base / "instances" / "one").iterdir()])


class FetchSubscriptionUrlTests(unittest.TestCase):
    def test_allows_http_and_https_subscription_final_urls(self):
        for source, final in (("http://fe-nas:8791/sub", "http://fe-nas:8791/sub"),
                              ("http://fe-nas:8791/sub", "https://fe-nas:8791/sub"),
                              ("https://fe-nas:8791/sub", "https://fe-nas:8791/sub")):
            with self.subTest(source=source, final=final):
                response = SimpleNamespace(geturl=lambda: final, read=lambda n: b"yaml")
                with patch("instance_manager._build_opener") as opener:
                    opener.return_value.open.return_value.__enter__.return_value = response
                    self.assertEqual(InstanceManager._fetch_url(source, proxies=(None,)), b"yaml")

    def test_rejects_invalid_subscription_schemes(self):
        for url in ("file:///tmp/sub", "ftp://fe-nas/sub", "http:///sub", "https:///sub"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                InstanceManager._fetch_url(url)

    def test_rejects_https_subscription_downgrade(self):
        response = SimpleNamespace(geturl=lambda: "http://fe-nas:8791/sub", read=lambda n: b"yaml")
        with patch("instance_manager._build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            with self.assertRaises(ValueError):
                InstanceManager._fetch_url("https://fe-nas:8791/sub", proxies=(None,))


class ValidateCandidateTests(unittest.TestCase):
    """用本机可执行的桩核心验证 -t -f 调用与退出码处理。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.manager = InstanceManager(self.base)
        (self.base / "instances" / "one").mkdir(parents=True)
        self.candidate = self.base / "instances" / "one" / "config.candidate.yaml"
        self.candidate.write_text("proxies: []\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _make_core(self, exit_code: int) -> Path:
        if os.name == "nt":
            core = self.base / "core.cmd"
            core.write_bytes(f"@echo off\r\nexit /b {exit_code}\r\n".encode("ascii"))
        else:
            core = self.base / "core-test-double"
            core.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="ascii")
            core.chmod(0o700)
        return core

    def test_passing_core_succeeds(self):
        self.manager.validate_candidate("one", self.candidate, self._make_core(0))

    def test_failing_core_raises_with_detail(self):
        if os.name == "nt":
            core = self.base / "core.cmd"
            core.write_bytes(b"@echo off\r\necho bad proxy in config\r\nexit /b 1\r\n")
        else:
            core = self.base / "core-test-double"
            core.write_text("#!/bin/sh\necho bad proxy in config\nexit 1\n", encoding="ascii")
            core.chmod(0o700)
        with self.assertRaises(ValueError) as ctx:
            self.manager.validate_candidate("one", self.candidate, core)
        self.assertIn("校验失败", str(ctx.exception))


class SanitizeErrorTests(unittest.TestCase):
    def test_removes_urls(self):
        message = sanitize_error("订阅获取失败：https://a.com/sub?token=x 不可达")
        self.assertNotIn("https://", message)
        self.assertIn("已隐去", message)

    def test_plain_message_untouched(self):
        self.assertEqual(sanitize_error("YAML 格式错误"), "YAML 格式错误")


if __name__ == "__main__":
    unittest.main()
