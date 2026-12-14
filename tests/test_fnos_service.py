import gzip
import hashlib
import http.client
import json
import os
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import yaml

from fnos_service import APP_PREFIX, MAX_SUBSCRIPTION, FnosService, _SubscriptionRedirect, _validate_config


ORIGIN = "https://nas.invalid"
IDENTITY = "X-Trim-Userid: 1\r\nX-Trim-Isadmin: true\r\n"
CONFIG = b"proxies: [{name: sample, type: socks5, server: example.invalid, port: 1080}]\n"


class FnosServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.service = FnosService(root / "app", root / "var", gateway_uid=123,
                                   admin_origin=ORIGIN)
        self.service.appdest.mkdir(exist_ok=True)
        (self.service.appdest / "fnos.html").write_text("<h1>fnOS</h1>")
        self.peer = self.enterContext(patch.object(self.service, "_peer_uid", return_value=123))
        self.enterContext(patch.object(socket, "SO_PEERCRED", 17, create=True))
        # Windows 的 Python 不提供 Unix socket；仅在测试中用回环承载同一 HTTP handler。
        self.server = socketserver.TCPServer(("127.0.0.1", 0), self.service._handler_type())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path="/api/instances", headers=IDENTITY, body=None):
        head, content = self.exchange(method, APP_PREFIX + path, headers, body)
        return int(head.split()[1]), content

    def exchange(self, method, target, headers=IDENTITY, body=None):
        if body is not None:
            headers += f"Content-Length: {len(body)}\r\n"
        with socket.create_connection(self.server.server_address, timeout=5) as client:
            client.settimeout(5)
            client.sendall(f"{method} {target} HTTP/1.1\r\nHost: nas.invalid\r\n{headers}\r\n".encode()
                           + (body or b""))
            with client.makefile("rb") as stream:
                return stream.read().split(b"\r\n\r\n", 1)

    def post(self, path="/api/instances", payload=None):
        return self.request("POST", path, IDENTITY + f"Origin: {ORIGIN}\r\nContent-Type: application/json\r\n",
                            json.dumps(payload if payload is not None else {}).encode())

    def test_gateway_identity_and_static_page(self):
        self.assertEqual((200, b"<h1>fnOS</h1>"), self.request("GET", "/"))
        self.assertEqual(200, self.request("GET")[0])
        for headers in ("", IDENTITY.replace("true", "false"), IDENTITY + "x-trim-userid: 2\r\n",
                        IDENTITY + "X-Trim-Isadmin: true\r\n",
                        IDENTITY + f"Origin: {ORIGIN}\r\nOrigin: {ORIGIN}\r\n"):
            self.assertEqual(403, self.request("GET", headers=headers)[0])
        self.peer.return_value = 124
        self.assertEqual(403, self.request("GET")[0])
        self.peer.return_value = None
        self.service.gateway_uid = None
        self.assertEqual(403, self.request("GET")[0])

    def test_gateway_entry_redirect_preserves_query_and_serves_page(self):
        for query in ("", "?ticket=a%2Fb&ticket=b&next=//example.invalid"):
            with self.subTest(query=query):
                head, _ = self.exchange("GET", APP_PREFIX + query)
                self.assertEqual(b"307", head.split()[1])
                self.assertIn(f"Location: {APP_PREFIX}/{query}".encode(), head.split(b"\r\n"))
                self.assertEqual((200, b"<h1>fnOS</h1>"), self.request("GET", "/" + query))
        self.assertEqual(403, self.request("GET", "?ticket=a", headers="")[0])

    def test_gateway_query_is_ignored_for_api_routing(self):
        status, body = self.request("GET", "/api/instances?ticket=a%2Fb")
        self.assertEqual(200, status)
        self.assertEqual({"ok": True, "data": []}, json.loads(body))

    def test_stopped_instance_nodes_only_expose_names_types_and_group_members(self):
        raw = b'''proxies:
  - {name: first, type: vless, server: proxy.invalid, port: 443, uuid: fixture-uuid}
  - {name: second, type: trojan, server: other.invalid, port: 8443, password: fixture-password}
proxy-groups:
  - {name: choice, type: select, proxies: [fast, DIRECT]}
  - {name: fast, type: url-test, proxies: [second, first], url: 'https://probe.invalid/check'}
authentication: ['fixture-user:fixture-secret']
'''
        with patch.object(self.service, "_fetch_subscription", return_value=raw) as fetch:
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/private-token"})
            self.assertFalse(self.service._running(ident))
            status, body = self.request("GET", f"/api/instances/{ident}/nodes?ticket=a%2Fb")
            self.assertEqual(200, status, body)
            fetch.assert_called_once()
        self.assertEqual({"ok": True, "data": {
            "mode": "rule",
            "nodes": [{"name": "first", "type": "vless"}, {"name": "second", "type": "trojan"}],
            "groups": [{"name": "choice", "type": "select", "nodes": ["fast", "DIRECT"]},
                       {"name": "fast", "type": "url-test", "nodes": ["second", "first"]}],
        }}, json.loads(body))

    def test_running_nodes_read_core_selection_after_switch_without_exposing_core_fields(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample, DIRECT]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        item = self.service.manager.get(ident)
        secret = self.service._load_managed_config(item)["secret"]
        now = "sample"

        def core(instance, token, method, path, payload=None):
            nonlocal now
            self.assertEqual(item, instance)
            self.assertTrue(token == secret)
            if path == "/configs":
                return {"mode": "rule"}
            if path == "/connections":
                return {"connections": []}
            if method == "PUT":
                self.assertEqual("/proxies/choice", path)
                now = payload["name"]
                return None
            if path == "/proxies/choice":
                return {"type": "Selector", "now": now, "all": ["sample", "DIRECT"]}
            self.assertEqual(("GET", "/proxies"), (method, path))
            return {"secret": "private-core-field", "proxies": {
                "choice": {"type": "Selector", "now": now, "all": ["sample", "DIRECT"],
                           "password": "private-core-field"},
                "GLOBAL": {"type": "Selector", "now": "choice"}}}

        path = f"/api/instances/{ident}"
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=core) as controller:
            for expected in ("sample", "DIRECT"):
                if expected == "DIRECT":
                    self.assertEqual(200, self.post(path + "/node", {"group": "choice", "node": expected})[0])
                status, body = self.request("GET", path + "/nodes")
                self.assertEqual(200, status)
                self.assertEqual([{"name": "choice", "type": "select", "nodes": ["sample", "DIRECT"],
                                   "now": expected}], json.loads(body)["data"]["groups"])
                self.assertNotIn(b"private-core-field", body)
            self.assertEqual(8, controller.call_count)
        with patch.object(self.service, "_controller") as controller:
            self.assertEqual(200, self.request("GET", path + "/nodes")[0])
            controller.assert_not_called()

    def test_running_nodes_controller_failure_is_sanitized(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=ValueError("private-core-field")):
            status, body = self.request("GET", f"/api/instances/{ident}/nodes")
            self.assertEqual(502, status)
            self.assertNotIn(b"private-core-field", body)

    def test_running_nodes_do_not_accept_core_selection_outside_managed_members(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        for now in ("private-core-field", {"secret": "private-core-field"}, None):
            with self.subTest(now=now), patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_controller", side_effect=lambda _i, _s, _m, path:
                                 {"mode": "rule"} if path == "/configs" else {"proxies": {"choice": {"now": now}}}):
                status, body = self.request("GET", f"/api/instances/{ident}/nodes")
                self.assertEqual(200, status)
                self.assertNotIn("now", json.loads(body)["data"]["groups"][0])
                self.assertNotIn(b"private-core-field", body)

    def test_instance_nodes_reject_unknown_or_invalid_ids(self):
        for ident in ("a" * 32, "A" * 32, "a" * 31, "a" * 33, "g" * 32, "%61" + "a" * 31, "../" + "a" * 32):
            with self.subTest(ident=ident):
                self.assertEqual(404, self.request("GET", f"/api/instances/{ident}/nodes")[0])

    def test_instance_nodes_require_gateway_admin(self):
        path = f"/api/instances/{'a' * 32}/nodes"
        for headers in ("", IDENTITY.replace("true", "false")):
            self.assertEqual(403, self.request("GET", path, headers=headers)[0])
        self.peer.return_value = 124
        self.assertEqual(403, self.request("GET", path)[0])

    def test_instance_nodes_handle_missing_invalid_and_oversized_managed_config(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        path = f"/api/instances/{ident}/nodes"
        config_path = self.service.manager.instances_dir / ident / "config.yaml"
        status, body = self.request("GET", path)
        self.assertEqual(200, status, body)
        self.assertEqual({"ok": True, "data": {"nodes": [{"name": "sample", "type": "socks5"}], "groups": [], "mode": "rule"}},
                         json.loads(body))
        saved = config_path.read_bytes()
        for label, raw in (("malformed", b"proxies: [fixture-private\n"),
                           ("invalid managed config", saved + b"hosts: {fixture-private: 192.0.2.1}\n"),
                           ("oversized", saved.ljust(MAX_SUBSCRIPTION + 1, b" ")),
                           ("missing", None)):
            with self.subTest(label=label):
                if raw is None:
                    config_path.unlink()
                else:
                    config_path.write_bytes(raw)
                status, body = self.request("GET", path)
                self.assertEqual(500, status, body)
                self.assertEqual({"ok": False, "error": "实例配置读取失败。"}, json.loads(body))

    def test_writes_require_origin_json_and_unambiguous_framing(self):
        for origin in ("", "Origin: https://other.invalid\r\n", f"Origin: {ORIGIN}/\r\n"):
            self.assertEqual(403, self.request("POST", headers=IDENTITY + origin, body=b"{}")[0])
        headers = IDENTITY + f"Origin: {ORIGIN}\r\n"
        self.assertEqual(415, self.request("POST", headers=headers, body=b"{}")[0])
        headers += "Content-Type: application/json\r\n"
        for extra in ("Content-Length: 2\r\n", "Transfer-Encoding: chunked\r\n"):
            self.assertEqual(400, self.request("POST", headers=headers + extra, body=b"{}")[0])
        self.assertEqual(400, self.request("POST", headers=headers, body=b'{"name":1,"name":2}')[0])
        # 服务在读取正文前按声明长度拒绝；只发请求头可避免客户端被 TCP reset。
        self.assertEqual(413, self.request("POST", headers=headers + "Content-Length: 10241\r\n")[0])

    def test_explicit_origin_list_accepts_only_normalized_trusted_origins(self):
        service = FnosService(self.service.appdest, self.service.vardir, gateway_uid=123,
                              admin_origin=["https://NAS.invalid:443", "http://192.168.50.10:5666"])
        self.service.admin_origins = service.admin_origins
        for origin, expected in (("https://nas.invalid", 200), ("http://192.168.50.10:5666", 200),
                                 ("http://nas.invalid", 403), ("https://nas.invalid:5667", 403),
                                 ("null", 403), ("https://nas.invalid/", 403),
                                 ("https://user@nas.invalid", 403),
                                 ("https://nas.invalid\r\nOrigin: https://nas.invalid", 403)):
            with self.subTest(origin=origin):
                headers = IDENTITY + f"Origin: {origin}\r\nContent-Type: application/json\r\n"
                status, _ = self.request("POST", "/api/settings", headers,
                                         b'{"download_proxy":"","language":"auto"}')
                self.assertEqual(expected, status)

    def test_explicit_http_and_https_origins_survive_gateway_settings_migration(self):
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "packaging/fnos/app/control.py"
        spec = importlib.util.spec_from_file_location("fnos_control_origin_test", path)
        control = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(control)
        origins = ["http://192.168.50.10:5666", "https://192.168.50.10:5667"]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            env = {"wizard_gateway_uid": "123", "wizard_http_origin": origins[0],
                   "wizard_https_origin": origins[1]}
            self.assertEqual((123, origins), control.gateway_config(directory, env))
            control.save_config(directory, 123, origins)
            self.assertEqual((123, origins), control.gateway_config(directory, {}))
            self.assertEqual((123, origins), control.gateway_config(
                directory, {"FNOS_ORIGIN": json.dumps(origins)}))
        self.service.admin_origins = frozenset(self.service._normalize_origin(x) for x in origins)
        for origin, expected in ((origins[0], 200), (origins[1], 200),
                                 ("http://192.168.50.10:5667", 403),
                                 ("https://192.168.50.10:5666", 403),
                                 ("https://evil.invalid", 403)):
            with self.subTest(origin=origin):
                status, _ = self.request("POST", "/api/settings",
                    IDENTITY + f"Origin: {origin}\r\nContent-Type: application/json\r\n",
                    b'{"download_proxy":"","language":"auto"}')
                self.assertEqual(expected, status)

    def test_invalid_origin_configuration_fails_closed(self):
        for origin in ("null", "https://nas.invalid/", "https://u@nas.invalid", "https://nas.invalid?",
                       "https://nas.invalid#", "https://nas.invalid:", "https://nas.invalid:0",
                       "https://nas.invalid\\evil", [ORIGIN, "null"], [1], None):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                FnosService(self.service.appdest, self.service.vardir, admin_origin=origin)

    def test_create_list_and_delete_two_instances_without_exposing_credentials(self):
        self.assertEqual(self.service.appdest / "bin" / "mihomo", self.service.core_path)
        source = "http://127.0.0.1:{}/private-token"

        class Subscription(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(CONFIG + b"authentication: ['user:private-password']\n")

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", 0), Subscription) as upstream:
            worker = threading.Thread(target=upstream.serve_forever, daemon=True)
            worker.start()
            try:
                for lan in (False, True):
                    status, body = self.post("/api/instances?ticket=a", {"name": "示例",
                                             "source": source.format(upstream.server_port), "allow_lan": lan})
                    self.assertEqual(200, status, body)
            finally:
                upstream.shutdown()
                worker.join(2)
        _, body = self.request("GET")
        self.assertNotIn(b"private-", body)
        rows = json.loads(body)["data"]
        self.assertEqual(2, len({row['proxy_port'] for row in rows}))
        for row in rows:
            self.assertEqual({"id", "name", "proxy_port", "running", "allow_lan", "has_source", "lan_ipv4"}, set(row))
            self.assertIs(row["has_source"], True)
            config = yaml.safe_load((self.service.manager.instances_dir / row["id"] / "config.yaml").read_bytes())
            self.assertEqual(row["allow_lan"], config["allow-lan"])
            self.assertEqual(["user:private-password"], config["authentication"])
            self.assertTrue(config["external-controller"].startswith("127.0.0.1:"))
            self.assertEqual(200, self.post(f'/api/instances/{row["id"]}/delete?ticket=a')[0])
        self.assertEqual([], self.service.manager.list_instances())

    def test_yaml_nested_allowlist_and_yaml_graph_rejection(self):
        accepted = b'''proxies:
  - name: sample
    type: vmess
    server: proxy.example
    port: 443
    uuid: abc
    tls: true
    ws-opts: {path: /ws, headers: {Host: edge.example}}
proxy-groups:
  - name: select
    type: select
    proxies: [sample, DIRECT]
rules: ['MATCH,select']
authentication: [user:pass]
'''
        self.assertEqual("sample", _validate_config(accepted)["proxies"][0]["name"])
        for raw in (
            b"proxies: [{name: x, type: socks5, server: h, port: 1, plugin-opts: {path: /tmp/x}}]\n",
            b"proxies: [{name: x, type: socks5, server: h, port: 1, external-controller: evil}]\n",
            b"proxies: [{name: x, type: socks5, server: h, port: 1}]\nproxies: []\n",
            b"proxies: [{name: x, type: socks5, server: h, port: 1}]\n---\nproxies: []\n",
            b"base: &a {name: x}\nproxies: [{name: x, type: socks5, server: h, port: 1, ws-opts: *a}]\n",
            b"proxies: [{name: x, type: socks5, server: h, port: 1, ws-opts: {headers: {x: {y: {z: {too: deep}}}}}}]\n",
            b"proxies: [{name: x, type: socks5, server: h, port: 1}]\nproxy-providers: {}\n",
            CONFIG + b"rules: ['RULE-SET,x,DIRECT']\n",
            CONFIG + b"rules: ['AND,((GEOIP,CN),(DOMAIN,example.invalid)),DIRECT']\n",
            CONFIG + b"authentication: !!seq ['x:y']\n",
            CONFIG.replace(b"port: 1080", b"port: true"),
            CONFIG.replace(b"socks5", b"wireguard"),
        ):
            with self.subTest(raw=raw), self.assertRaises((ValueError, yaml.YAMLError)):
                _validate_config(raw)

    def test_lan_creation_without_proxy_authentication(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            status, _ = self.post(payload={"name": "局域网示例", "source": "https://example.invalid/sub",
                                           "allow_lan": True})
        self.assertEqual(200, status)
        item, = self.service.manager.list_instances()
        config = self.service._load_managed_config(item)
        self.assertTrue(config["allow-lan"])
        self.assertNotIn("authentication", config)

    LAN_CONFIG = CONFIG + b"authentication: ['user:fixture-pass']\n"

    @unittest.skipUnless(sys.platform == "linux", "需要 Linux 默认路由接口")
    def test_instance_rows_expose_lan_ipv4_only_when_allowed(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            plain = self.service._create({"name": "closed", "source": "https://example.invalid/private-token"})
        with patch.object(self.service, "_fetch_subscription", return_value=self.LAN_CONFIG):
            opened = self.service._create({"name": "open", "source": "https://example.invalid/private-token",
                                           "allow_lan": True})
        expected = ["192.168.1.10"]
        route_line = "Iface\tDestination\tGateway\tFlags\n" \
                     "eth0\t00000000\t0101A8C0\t0001\t0\t0\t100\t00000000\t00\t0\t0\t1500\n" \
                     "docker0\t00000000\t010011AC\t0001\t0\t0\t200\t00000000\t00\t0\t0\t1500\n"
        import types
        fake_fcntl = types.SimpleNamespace(ioctl=unittest.mock.Mock(
            return_value=b"\0" * 20 + socket.inet_aton("192.168.1.10")))
        real_read_text = Path.read_text

        def read_route(path, *args, **kwargs):
            return route_line if str(path) == "/proc/net/route" else real_read_text(path, *args, **kwargs)

        with patch("fnos_service.sys.platform", "linux"), \
                patch.dict(sys.modules, {"fcntl": fake_fcntl}), \
                patch.object(Path, "read_text", read_route), \
                patch.object(self.service, "_lan_ipv4", wraps=self.service._lan_ipv4) as lan:
            self.assertEqual([], self.service._lan_ipv4(self.service.manager.get(plain)))
            self.assertEqual(expected, self.service._lan_ipv4(self.service.manager.get(opened)))
            self.assertEqual(2, lan.call_count)
            rows = {row["name"]: row for row in json.loads(self.request("GET")[1])["data"]}
        self.assertEqual([], rows["closed"]["lan_ipv4"])
        self.assertEqual(expected, rows["open"]["lan_ipv4"])

    @unittest.skipUnless(sys.platform == "linux", "需要 Linux 默认路由接口")
    def test_lan_ipv4_uses_default_route_interface_and_ignores_docker_addresses(self):
        import types

        item = SimpleNamespace(allow_lan=True)
        route = "Iface\tDestination\tGateway\tFlags\n" \
                "eth0\t00000000\t010000C0\t0001\t0\t0\t100\t00000000\t00\t0\t0\t1500\n" \
                "docker0\t00000000\t010000AC\t0001\t0\t0\t200\t00000000\t00\t0\t0\t1500\n"
        addresses = {"eth0": "192.168.50.10", "docker0": "172.17.0.1"}
        ioctl = unittest.mock.Mock(side_effect=lambda _fd, _op, request:
            b"\0" * 20 + socket.inet_aton(addresses[request.split(b"\0", 1)[0].decode()]))
        fake_fcntl = types.SimpleNamespace(ioctl=ioctl)
        real_read_text = Path.read_text

        def read_text(path, *args, **kwargs):
            return route if str(path) == "/proc/net/route" else real_read_text(path, *args, **kwargs)

        with patch("fnos_service.sys.platform", "linux"), \
                patch.dict(sys.modules, {"fcntl": fake_fcntl}), \
                patch.object(Path, "read_text", read_text), \
                patch("fnos_service.socket.socket") as sock:
            sock.return_value.fileno.return_value = 8
            sock.return_value.close.return_value = None
            actual = FnosService._lan_ipv4(item)
            self.assertEqual(["192.168.50.10"], actual, f"ioctl calls: {ioctl.call_args_list}")
        self.assertEqual(1, ioctl.call_count)

    def test_lan_toggle_rejects_bad_payloads(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/private-token"})
        path = f"/api/instances/{ident}/lan"
        self.assertEqual(400, self.post(path, {"enabled": "yes"})[0])
        self.assertEqual(400, self.post(path, {"enabled": False, "extra": 1})[0])
        self.assertEqual(400, self.post(path, {"lan": True})[0])
        row, = json.loads(self.request("GET")[1])["data"]
        self.assertIs(row["allow_lan"], False)

    def test_lan_toggle_updates_stopped_instance_config_record_and_addresses(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/private-token"})
        item = self.service.manager.get(ident)
        path = f"/api/instances/{ident}/lan"
        config_path = self.service.manager.instances_dir / ident / "config.yaml"
        before = config_path.read_bytes()
        # 已是目标状态时直接返回，不改写配置。
        status, body = self.post(path, {"enabled": False})
        self.assertEqual(200, status, body)
        self.assertEqual({"allow_lan": False, "lan_ipv4": [], "restarted": False}, json.loads(body)["data"])
        self.assertEqual(before, config_path.read_bytes())
        status, body = self.post(path, {"enabled": True})
        self.assertEqual(200, status, body)
        data = json.loads(body)["data"]
        self.assertIs(data["allow_lan"], True)
        self.assertIsInstance(data["lan_ipv4"], list)
        self.assertTrue(self.service.manager.get(ident).allow_lan)
        saved = yaml.safe_load(config_path.read_bytes())
        self.assertIs(saved["allow-lan"], True)
        self.assertEqual("*", saved["bind-address"])
        self.assertTrue(saved["external-controller"].startswith("127.0.0.1:"))
        self.assertNotIn("authentication", saved)
        status, _ = self.post(path, {"enabled": False})
        self.assertEqual(200, status)
        self.assertFalse(self.service.manager.get(ident).allow_lan)
        saved = yaml.safe_load(config_path.read_bytes())
        self.assertIs(saved["allow-lan"], False)
        self.assertEqual("127.0.0.1", saved["bind-address"])

    def test_running_lan_toggle_restarts_only_target_and_preserves_auth(self):
        for raw in (CONFIG, self.LAN_CONFIG):
            with self.subTest(raw=raw), patch.object(self.service, "_fetch_subscription", return_value=raw):
                ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
                item = self.service.manager.get(ident)
                with patch.object(self.service, "_running", return_value=True), \
                        patch.object(self.service, "_stop_core") as stop, \
                        patch.object(self.service, "_start") as start, \
                        patch.object(self.service, "_controller") as controller:
                    for enabled in (True, False):
                        result = self.service._set_lan(self.service.manager.get(ident), {"enabled": enabled})
                        self.assertTrue(result["restarted"])
                        self.assertEqual(enabled, start.call_args.args[0].allow_lan)
                        self.assertEqual(ident, start.call_args.args[0].id)
                    self.assertEqual([(ident,), (ident,)], [c.args for c in stop.call_args_list])
                    controller.assert_not_called()
                config = self.service._load_managed_config(item)
                self.assertEqual(yaml.safe_load(raw).get("authentication"), config.get("authentication"))

    def test_running_lan_restart_failure_restores_config_and_old_instance(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        item = self.service.manager.get(ident)
        path = self.service.manager.instances_dir / ident / "config.yaml"
        before = path.read_bytes()
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_stop_core"), \
                patch.object(self.service, "_start", side_effect=[ValueError(), None]) as start:
            status, body = self.post(f"/api/instances/{ident}/lan", {"enabled": True})
            self.assertEqual(502, status, body)
            self.assertIn("已恢复原配置", json.loads(body)["error"])
            self.assertEqual(item, start.call_args.args[0])
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(self.service.manager.get(ident).allow_lan)

    def test_lan_save_failure_rolls_back_and_reports_failed_recovery(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        path = self.service.manager.instances_dir / ident / "config.yaml"
        before = path.read_bytes()
        for recovery_fails in (False, True):
            with self.subTest(recovery_fails=recovery_fails), \
                    patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_stop_core") as stop, \
                    patch.object(self.service, "_start", side_effect=[None, ValueError()] if recovery_fails else None), \
                    patch.object(self.service.manager, "_save", side_effect=[OSError(), None]):
                status, body = self.post(f"/api/instances/{ident}/lan", {"enabled": True})
                self.assertEqual(502, status, body)
                self.assertIn("无法确认回滚" if recovery_fails else "已恢复原配置", json.loads(body)["error"])
                self.assertEqual([(ident,), (ident,)], [c.args for c in stop.call_args_list])
            self.assertEqual(before, path.read_bytes())
            self.assertFalse(self.service.manager.get(ident).allow_lan)
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            self.assertEqual(200, self.post(f"/api/instances/{ident}/lan", {"enabled": True})[0])
            self.assertEqual(200, self.post(f"/api/instances/{ident}/update")[0])
        self.assertNotIn("authentication", self.service._load_managed_config(self.service.manager.get(ident)))

    def test_lan_update_preserves_existing_authentication_when_subscription_omits_it(self):
        with patch.object(self.service, "_fetch_subscription", return_value=self.LAN_CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub", "allow_lan": True})
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            self.assertEqual(200, self.post(f"/api/instances/{ident}/update")[0])
        config = self.service._load_managed_config(self.service.manager.get(ident))
        self.assertEqual(["user:fixture-pass"], config["authentication"])

    def test_subscription_sanitization_and_managed_config_revalidation(self):
        raw = b'''mixed-port: 8888
allow-lan: true
external-controller: 0.0.0.0:8889
find-process-mode: always
dns: {enable: true}
hosts: {example.invalid: 192.0.2.1}
profile: {store-selected: true}
sniffer: {enable: true}
keep-alive-interval: 15
authentication: ['test-user:test-password']
proxies:
  - name: reality
    type: vless
    server: proxy.example
    port: 443
    uuid: 00000000-0000-4000-8000-000000000001
    flow: xtls-rprx-vision
    tls: true
    servername: edge.example
    client-fingerprint: chrome
    reality-opts: {public-key: 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA', short-id: '0012ab'}
  - name: encrypted
    type: anytls
    server: proxy.example
    port: 443
    password: fixture-password
    sni: edge.example
    alpn: [h2, http/1.1]
    skip-cert-verify: false
    udp: true
    min-idle-session: 0
proxy-groups:
  - {name: choice, type: select, proxies: [fast, reserve]}
  - name: fast
    type: url-test
    proxies: [reality, encrypted]
    url: https://probe.example/generate_204
    expected-status: 204
    interval: 300
    lazy: true
    max-failed-times: 5
    timeout: 5000
    tolerance: 50
  - {name: reserve, type: fallback, proxies: [encrypted, DIRECT]}
rules:
  - IP-CIDR,192.0.2.0/24,choice,no-resolve
  - IP-CIDR6,2001:db8::/32,choice,no-resolve
  - PROCESS-NAME,example,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,choice
'''
        config = _validate_config(raw)
        self.assertEqual({"proxies", "proxy-groups", "rules", "authentication"}, set(config))
        self.assertEqual(["vless", "anytls"], [proxy["type"] for proxy in config["proxies"]])
        self.assertEqual("0012ab", config["proxies"][0]["reality-opts"]["short-id"])
        self.assertEqual(["h2", "http/1.1"], config["proxies"][1]["alpn"])
        self.assertEqual(204, config["proxy-groups"][1]["expected-status"])
        self.assertEqual(["IP-CIDR,192.0.2.0/24,choice,no-resolve",
                          "IP-CIDR6,2001:db8::/32,choice,no-resolve", "MATCH,choice"], config["rules"])
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub", "allow_lan": True})
        item = self.service.manager.list_instances()[0]
        config_path = self.service.manager.instances_dir / ident / "config.yaml"
        saved = yaml.safe_load(config_path.read_bytes())
        self.assertEqual("off", saved["find-process-mode"])
        self.assertEqual({"enable": False}, saved["dns"])
        self.assertEqual(["test-user:test-password"], saved["authentication"])
        with patch.object(self.service, "_spawn_core") as spawn:
            for change in ({"rules": ["GEOIP,CN,DIRECT"]}, {"rules": ["PROCESS-NAME,x,DIRECT"]},
                           {"hosts": {}}, {"skip-auth-prefixes": ["0.0.0.0/0"]}, {"authentication": ["invalid"]},
                           {"dns": {"enable": 0}}):
                with self.subTest(change=change):
                    config_path.write_text(yaml.safe_dump({**saved, **change}), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self.service._start(item)
            spawn.assert_not_called()

    def test_subscription_rejects_invalid_groups_and_node_options(self):
        for extra in (
            b"proxy-groups: [{name: a, type: select, proxies: [b]}, {name: b, type: fallback, proxies: [a]}]\n",
            b"proxy-groups: [{name: a, type: select, proxies: [unknown]}]\n",
            b"proxy-groups: [{name: a, type: url-test, proxies: [DIRECT], expected-status: true}]\n",
            b"proxy-groups: [{name: a, type: url-test, proxies: [DIRECT], url: 'file:///tmp/probe'}]\n",
            b"proxy-groups: [{name: a, type: fallback, proxies: [DIRECT], use: [provider]}]\n",
            b"skip-auth-prefixes: [0.0.0.0/0]\n",
            b"rules: ['IP-CIDR,192.0.2.0/24,unknown,no-resolve']\n",
            b"rules: ['DOMAIN,example.invalid,DIRECT,no-resolve']\n",
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                _validate_config(CONFIG + extra)
        for raw in (
            b"proxies: [{name: x, type: anytls, server: h, port: 443, password: test, alpn: h2}]",
            b"proxies: [{name: x, type: anytls, server: h, port: 443, password: test, min-idle-session: true}]",
            b"proxies: [{name: x, type: anytls, server: h, port: 443, password: test, tls: false}]",
            b"proxies: [{name: x, type: vless, server: h, port: 443, uuid: test, tls: true, reality-opts: {path: /tmp/key}}]",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                _validate_config(raw)

    def test_unsafe_subscription_rejected_without_leaking_yaml(self):
        for extra in (b"tun: {enable: true}\n", b"external-controller-unix: private-token\n",
                      b"external-ui: private-token\n", b"rule-providers: {x: {path: private-token}}\n",
                      b"proxy-providers: {x: {path: private-token}}\n", b"listeners: []\n",
                      b"rules: [RULE-SET,x,DIRECT]\n", b"authentication: &a ['x:y']\n",
                      b"proxies: []\n"):
            with self.subTest(extra=extra), patch.object(self.service, "_fetch_subscription", return_value=CONFIG + extra) as fetch:
                status, body = self.post(payload={"name": "示例", "source": "https://example.invalid/private-token"})
                self.assertEqual(400, status, body)
                self.assertNotIn(b"private-token", body)
                fetch.assert_called_once()
        self.assertEqual([], self.service.manager.list_instances())

    def test_port_validation_and_route_allowlist(self):
        for target in (APP_PREFIX + "/fnos.html?x=1", APP_PREFIX + "/../fnos.html",
                       APP_PREFIX + "/api/instances/extra?x=1", APP_PREFIX + "-other/",
                       APP_PREFIX + "//", APP_PREFIX + "%2F", APP_PREFIX + "/#fragment",
                       "https://nas.invalid" + APP_PREFIX + "/", "/" + APP_PREFIX + "/"):
            with self.subTest(target=target):
                head, _ = self.exchange("GET", target)
                self.assertEqual(b"404", head.split()[1])
        self.assertEqual(404, self.post("/api/instances/" + "0" * 32 + "/update?x=1")[0])
        payload = {"name": "示例", "source": "http://127.0.0.1/private-token"}
        with socket.socket() as occupied, patch.object(self.service, "_fetch_subscription", return_value=CONFIG) as fetch:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            for port in (80, 65536, True, None, "23456", occupied.getsockname()[1]):
                self.assertEqual(400, self.post(payload={**payload, "proxy_port": port})[0])
            fetch.assert_not_called()
            self.assertEqual(200, self.post(payload=payload)[0])
            item = self.service.manager.list_instances()[0]
            self.assertEqual(400, self.post(payload={**payload, "proxy_port": item.proxy_port})[0])
            self.assertEqual(400, self.post(payload={**payload, "proxy_port": item.controller_port})[0])
            self.assertEqual("", item.source)

    def test_download_failure_does_not_echo_exception(self):
        with patch.object(self.service, "_fetch_subscription", side_effect=OSError("private-token")):
            status, body = self.post(payload={"name": "示例", "source": "https://example.invalid/private-token"})
        self.assertEqual(400, status)
        self.assertNotIn(b"private-token", body)
        self.assertEqual([], self.service.manager.list_instances())

    def test_create_errors_have_fixed_sanitized_codes(self):
        payload = {"name": "示例", "source": "https://example.invalid/private-token"}
        for raw in (b"proxies: [private-token", b"\xffprivate-token", b"", b"c3M6Ly9wcml2YXRlLXRva2Vu",
                    CONFIG + b"proxy-providers: {private-token: {}}\n",
                    CONFIG + b"listeners: [{name: private-token}]\n"):
            with self.subTest(raw=raw), patch.object(self.service, "_fetch_subscription", return_value=raw):
                status, body = self.post(payload=payload)
                self.assertEqual(400, status)
                self.assertEqual({"ok": False, "code": "invalid_config",
                                  "error": "订阅 YAML 无效或包含不支持的配置。"}, json.loads(body))
        for error in (OSError("private-token"), ValueError("private-token"),
                      TimeoutError("private-token")):
            with self.subTest(error=type(error)), patch.object(self.service, "_fetch_subscription", side_effect=error):
                status, body = self.post(payload=payload)
                self.assertEqual(400, status)
                self.assertEqual({"ok": False, "code": "subscription_fetch_failed",
                                  "error": "订阅拉取失败，请检查订阅是否可用及下载代理设置。"}, json.loads(body))
        with patch.object(self.service, "_fetch_subscription") as fetch:
            for source in ("file:///private-token", "https://user:private-token@example.invalid/sub",
                           "https://example.invalid/#private-token", "https://example.invalid:bad/private-token"):
                status, body = self.post(payload={**payload, "source": source})
                self.assertEqual(400, status)
                self.assertEqual("invalid_source", json.loads(body).get("code"))
                self.assertNotIn(b"private-token", body)
            fetch.assert_not_called()
        with patch.object(self.service, "_port_free", return_value=False), \
                patch.object(self.service, "_fetch_subscription") as fetch:
            status, body = self.post(payload={**payload, "proxy_port": 17891})
            self.assertEqual(400, status)
            self.assertEqual("port_conflict", json.loads(body).get("code"))
            fetch.assert_not_called()
        status, body = self.request("POST", headers=IDENTITY, body=b"{}")
        self.assertEqual(403, status)
        self.assertEqual("untrusted_origin", json.loads(body).get("code"))
        self.assertEqual([], self.service.manager.list_instances())

    def test_fetch_subscription_error_paths_are_sanitized(self):
        payload = {"name": "示例", "source": "https://example.invalid/private-token"}
        for error in (HTTPError(payload["source"], 403, "private-token", {}, None),
                      URLError("private-token"), ValueError("private-token")):
            with self.subTest(error=type(error)), patch("fnos_service.urllib.request.build_opener") as build:
                build.return_value.open.side_effect = error
                status, response = self.post(payload=payload)
                self.assertEqual(400, status)
                self.assertEqual("subscription_fetch_failed", json.loads(response).get("code"))
                self.assertNotIn(b"private-token", response)
        for chunks in ([TimeoutError("private-token")], [http.client.IncompleteRead(b"private-token")],
                       [b"x" * 65536] * (MAX_SUBSCRIPTION // 65536) + [b"x"]):
            with self.subTest(first=type(chunks[0])), patch("fnos_service.urllib.request.build_opener") as build:
                stream = build.return_value.open.return_value.__enter__.return_value
                stream.read1.side_effect = chunks
                status, response = self.post(payload=payload)
                self.assertEqual(400, status)
                self.assertEqual("subscription_fetch_failed", json.loads(response).get("code"))
                self.assertNotIn(b"private-token", response)
        self.assertEqual([], self.service.manager.list_instances())

    def test_subscription_redirect_security_and_https_creation(self):
        redirect = _SubscriptionRedirect()
        for target in ("http://example.invalid/private-token", "file:///private-token",
                       "https://user:private-token@example.invalid/sub"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                redirect.redirect_request(SimpleNamespace(type="https"), None, 302, "", {}, target)
        with patch("fnos_service.urllib.request.build_opener") as build:
            stream = build.return_value.open.return_value.__enter__.return_value
            stream.read1.side_effect = [CONFIG, b""]
            status, body = self.post(payload={"name": "示例", "source": "https://example.invalid/private-token"})
            self.assertEqual(200, status)
            self.assertNotIn(b"private-token", body)
            self.assertEqual(1, len(self.service.manager.list_instances()))

    def test_global_settings_are_persistent_and_reject_non_package_cores(self):
        url = "/api/settings"
        core = self.service.core_path
        core.parent.mkdir()
        core.touch(mode=0o700)
        settings = json.loads(self.request("GET", url)[1])["data"]
        self.assertEqual({"core_path": str(core), "download_proxy": "", "language": "auto",
                          "core_options": [{"path": str(core), "label": "package"}]}, settings)
        payload = {"language": "en", "download_proxy": "127.0.0.1:7890", "core_path": str(core)}
        for change in ({"core_path": str(core.parent / "other")}, {"language": "es"},
                       {"download_proxy": "https://proxy.invalid:7890"}, {"download_proxy": "http://u:p@127.0.0.1:7890"}):
            self.assertEqual(400, self.post(url, {**payload, **change})[0])
        self.assertEqual(403, self.request("POST", url, body=b"{}")[0])
        self.assertEqual(415, self.request("POST", url, IDENTITY + f"Origin: {ORIGIN}\r\n", b"{}")[0])
        self.assertEqual(200, self.post(url, payload)[0])
        restarted = FnosService(self.service.appdest, self.service.vardir)
        restarted_settings = restarted._settings()
        self.assertEqual({"core_path": str(core), "download_proxy": "http://127.0.0.1:7890",
                          "core_options": [{"path": str(core), "label": "package"}],
                          "language": "en"}, restarted_settings)

    def test_core_download_uses_saved_proxy_and_requires_explicit_selection(self):
        self.assertEqual(200, self.post("/api/settings", {"language": "en", "download_proxy": "127.0.0.1:7890"})[0])
        route = "/api/settings/core/download"
        self.assertEqual(403, self.request("POST", route, body=b"{}")[0])
        self.assertEqual(400, self.post(route, {"url": "https://example.invalid"})[0])
        binary = b"\x7fELF\x02\x01" + b"\0" * 12 + b"\x3e\x00" + b"fixture"
        archive = gzip.compress(binary)
        with patch("fnos_service._CORE_ARCHIVE_SHA256", hashlib.sha256(archive).hexdigest(), create=True), \
                patch.object(self.service, "_fetch_core_archive", return_value=archive, create=True) as fetch:
            status, body = self.post(route)
            self.assertEqual(200, status, body)
            fetch.assert_called_once_with("http://127.0.0.1:7890")
            installed = json.loads(body)["data"]["core_path"]
            self.assertEqual(str(self.service.core_path), self.service._settings()["core_path"])
            payload = {"language": "en", "download_proxy": "", "core_path": installed}
            self.assertEqual(200, self.post("/api/settings", payload)[0])
            restarted = FnosService(self.service.appdest, self.service.vardir)
            self.assertEqual(installed, restarted._settings()["core_path"])
            self.assertEqual(binary, restarted._downloaded_core())
            fetch.return_value = b"mismatched"
            self.assertEqual(502, self.post(route)[0])
            self.assertEqual(archive, Path(installed).read_bytes())
            Path(installed).write_bytes(b"mismatched")
            with patch("fnos_service.sys.platform", "linux"), patch("fnos_service.subprocess.Popen") as spawn, \
                    patch.object(restarted, "_saved_settings", return_value={"core": "downloaded"}), \
                    patch("fnos_service._read_private", return_value=b"mismatched"):
                with self.assertRaises(ValueError):
                    restarted._spawn_core(restarted.vardir)
                spawn.assert_not_called()
            Path(installed).unlink()
            self.assertEqual(str(self.service.core_path), self.service._settings()["core_path"])

    def test_official_download_tunnels_redirect_and_rejects_other_hosts(self):
        with patch("fnos_service.http.client.HTTPSConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value.__enter__.return_value
            response.status = 302
            response.getheader.return_value = "https://untrusted.invalid/core.gz"
            with self.assertRaises(ValueError):
                self.service._fetch_core_archive("http://127.0.0.1:7890")
            connect.assert_called_once_with("127.0.0.1", 7890, timeout=4)
            client.set_tunnel.assert_called_once_with("github.com", 443)
            self.assertTrue(client.request.call_args.args[1].startswith("/MetaCubeX/mihomo/releases/download/v1.19.34/"))

    def test_admin_core_requires_root_owned_non_writable_real_paths(self):
        path = self.service.appdest / "admin" / "mihomo"
        path.parent.mkdir()
        path.write_bytes(b"\x7fELF\x02\x01" + b"\0" * 12 + b"\x3e\x00")

        def metadata(candidate):
            mode = stat.S_IFREG | 0o755 if candidate == path else stat.S_IFDIR | 0o755
            return overrides.get(candidate, SimpleNamespace(st_mode=mode, st_uid=0))

        overrides = {}
        with patch("fnos_service._ADMIN_CORE", path), patch("fnos_service.sys.platform", "linux"), \
                patch.object(type(path), "lstat", metadata), patch("fnos_service.os.access", return_value=True):
            self.assertEqual(path, self.service._admin_core())
            for candidate, mode, owner in ((path.parent, stat.S_IFLNK | 0o755, 0),
                                           (path.parent, stat.S_IFDIR | 0o775, 0),
                                           (path, stat.S_IFLNK | 0o755, 0),
                                           (path, stat.S_IFREG | 0o755, 1000),
                                           (path, stat.S_IFREG | 0o4755, 0)):
                with self.subTest(candidate=candidate, mode=mode, owner=owner):
                    overrides[candidate] = SimpleNamespace(st_mode=mode, st_uid=owner)
                    with self.assertRaises(ValueError):
                        self.service._admin_core()
                    overrides.clear()
        with patch("fnos_service._ADMIN_CORE", path), patch.object(self.service, "_admin_core", return_value=path):
            status, body = self.post("/api/settings", {"download_proxy": "", "language": "auto", "core_path": str(path)})
            self.assertEqual(200, status, body)
            self.assertEqual(str(path), self.service._settings()["core_path"])
            path.unlink()
            self.assertEqual(str(self.service.core_path), self.service._settings()["core_path"])

    def test_instance_settings_keep_network_managed_and_do_not_disclose_secrets(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "old", "source": "https://example.invalid/private-token"})
        item = self.service.manager.get(ident)
        path = f"/api/instances/{ident}/settings"
        self.assertEqual({"name": "old", "proxy_port": item.proxy_port, "allow_lan": False,
                          "source": "https://example.invalid/private-token"},
                         json.loads(self.request("GET", path)[1])["data"])
        with patch.object(self.service, "_running", return_value=True):
            self.assertEqual(409, self.post(path, {"name": "new", "proxy_port": item.controller_port, "allow_lan": False})[0])
            self.assertEqual(200, self.post(path, {"name": "new", "proxy_port": item.proxy_port, "allow_lan": False})[0])
        self.assertEqual(200, self.post(path, {"name": "new", "proxy_port": item.proxy_port, "allow_lan": True})[0])
        port = self.service._allocate({item.proxy_port, item.controller_port}, "127.0.0.1")
        self.assertEqual(200, self.post(path, {"name": "changed", "proxy_port": port, "allow_lan": False})[0])
        item = self.service.manager.get(ident)
        self.assertEqual(port, self.service._load_managed_config(item)["mixed-port"])

    def test_settings_source_is_only_returned_by_authenticated_settings_get(self):
        source = "https://example.invalid/fixture-private-source"
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": source})
        path = f"/api/instances/{ident}/settings"
        for headers in ("", IDENTITY.replace("true", "false")):
            status, body = self.request("GET", path, headers=headers)
            self.assertEqual(403, status)
            self.assertNotIn(source.encode(), body)
        self.assertEqual(source, json.loads(self.request("GET", path)[1])["data"]["source"])
        item = self.service.manager.get(ident)
        status, body = self.post(path, {"name": "fixture", "proxy_port": item.proxy_port, "allow_lan": False})
        self.assertEqual(200, status, body)
        self.assertNotIn(b"source", body)
        self.assertNotIn(source.encode(), self.request("GET")[1])
        self.assertEqual("", self.service.manager.get(ident).source)
        (self.service.manager.instances_dir / ident / "source.url").unlink()
        self.assertEqual("", json.loads(self.request("GET", path)[1])["data"]["source"])

    def test_settings_save_source_while_running_without_downloading_or_restarting(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/old"})
        item = self.service.manager.get(ident)
        directory = self.service.manager.instances_dir / ident
        before = (directory / "config.yaml").read_bytes()
        source = "https://example.invalid/new?token=fixture-private"
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_fetch_subscription") as fetch, \
                patch.object(self.service, "_start") as start, \
                patch.object(self.service, "_stop_core") as stop:
            status, body = self.post(f"/api/instances/{ident}/settings", {
                "name": "fixture", "proxy_port": item.proxy_port, "allow_lan": False, "source": source})
            self.assertEqual(200, status, body)
            self.assertNotIn(source.encode(), body)
            fetch.assert_not_called()
            start.assert_not_called()
            stop.assert_not_called()
        self.assertEqual(before, (directory / "config.yaml").read_bytes())
        self.assertEqual(source, (directory / "source.url").read_text(encoding="utf-8"))
        if sys.platform == "linux":
            self.assertEqual(0o600, (directory / "source.url").stat().st_mode & 0o777)
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG) as fetch:
            self.assertEqual(200, self.post(f"/api/instances/{ident}/update")[0])
            fetch.assert_called_once_with(source)

    def test_settings_source_and_network_changes_reject_before_any_write(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/old"})
        item = self.service.manager.get(ident)
        directory = self.service.manager.instances_dir / ident
        before = {path: path.read_bytes() for path in directory.iterdir() if path.is_file()}
        for change in ({"proxy_port": item.proxy_port + 1}, {"allow_lan": True}):
            with self.subTest(change=change), patch("fnos_service._atomic_write") as write, \
                    patch.object(self.service.manager, "_save") as save:
                status, body = self.post(f"/api/instances/{ident}/settings", {
                    "name": "renamed", "proxy_port": item.proxy_port, "allow_lan": False,
                    "source": "https://example.invalid/fixture-private", **change})
                self.assertEqual(400, status, body)
                self.assertEqual("source_network_conflict", json.loads(body).get("code"))
                self.assertNotIn(b"fixture-private", body)
                write.assert_not_called()
                save.assert_not_called()
        self.assertEqual(item, self.service.manager.get(ident))
        for path, raw in before.items():
            self.assertEqual(raw, path.read_bytes())

    def test_settings_invalid_source_errors_are_fixed_and_do_not_save(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/old"})
        item = self.service.manager.get(ident)
        for source in (None, 42, "", "file:///fixture-private", "https://user:fixture-private@example.invalid",
                       "https://example.invalid/#fixture-private", "https://[fixture-private",
                       "https://example.invalid:fixture-private", "https://example.invalid/fixture-private\n"):
            with self.subTest(source=source), patch("fnos_service._atomic_write") as write, \
                    patch.object(self.service.manager, "_save") as save:
                status, body = self.post(f"/api/instances/{ident}/settings", {
                    "name": "renamed", "proxy_port": item.proxy_port, "allow_lan": False, "source": source})
                self.assertEqual(400, status, body)
                self.assertEqual({"ok": False, "code": "invalid_source",
                                  "error": "订阅地址无效，请使用不含用户名、密码或片段的 HTTP/HTTPS 地址。"}, json.loads(body))
                write.assert_not_called()
                save.assert_not_called()

    def test_settings_source_replace_failure_preserves_old_private_file(self):
        source = "https://example.invalid/old"
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": source})
        item = self.service.manager.get(ident)
        directory = self.service.manager.instances_dir / ident
        files = set(directory.iterdir())
        with patch.object(type(directory), "replace", side_effect=OSError("fixture-private")):
            status, body = self.post(f"/api/instances/{ident}/settings", {
                "name": item.name, "proxy_port": item.proxy_port, "allow_lan": False,
                "source": "https://example.invalid/new"})
        self.assertEqual(400, status, body)
        self.assertNotIn(b"fixture-private", body)
        self.assertEqual(source, (directory / "source.url").read_text(encoding="utf-8"))
        self.assertEqual(files, set(directory.iterdir()))
        port = self.service._allocate({item.proxy_port, item.controller_port}, "127.0.0.1")
        self.assertEqual(200, self.post(f"/api/instances/{ident}/settings", {
            "name": item.name, "proxy_port": port, "allow_lan": False, "source": source})[0])
        self.assertEqual(port, self.service.manager.get(ident).proxy_port)

    def test_settings_source_read_failure_is_sanitized(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/old"})
        with patch("fnos_service._read_private", side_effect=ValueError("fixture-private")):
            status, body = self.request("GET", f"/api/instances/{ident}/settings")
        self.assertEqual(500, status, body)
        self.assertEqual({"ok": False, "error": "实例设置读取失败。"}, json.loads(body))

    def test_update_legacy_source_and_rollback_running_instance(self):
        source = "https://example.invalid/private-token"
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG) as fetch:
            ident = self.service._create({"name": "fixture", "source": source})
            directory = self.service.manager.instances_dir / ident
            (directory / "source.url").unlink()
            path = f"/api/instances/{ident}/update"
            status, body = self.post(path)
            self.assertEqual(400, status, body)
            # 无源实例：错误体必须带 source_required 码，且不发起订阅下载；清单只暴露布尔不泄露 URL。
            self.assertEqual({"ok": False, "error": "该实例没有已保存的订阅来源，请重新输入订阅地址。",
                              "code": "source_required"}, json.loads(body))
            self.assertEqual(1, fetch.call_count)
            self.assertNotIn(b"private-token", body)
            row, = json.loads(self.request("GET")[1])["data"]
            self.assertEqual({"id", "name", "proxy_port", "running", "allow_lan", "has_source", "lan_ipv4"}, set(row))
            self.assertIs(row["has_source"], False)
            fetch.assert_called_once_with(source)
            self.assertEqual(200, self.post(path, {"source": source})[0])
        config = directory / "config.yaml"
        saved = config.read_bytes()
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG.replace(b"sample", b"new")), \
                patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_stop_core"), \
                patch.object(self.service, "_start", side_effect=[ValueError("private-token"), None]) as start:
            status, body = self.post(path, {"source": "https://other.invalid/new-token"})
            self.assertEqual(502, status, body)
            self.assertIn("已恢复", json.loads(body)["error"])
            self.assertNotIn(b"private-token", body)
            self.assertEqual(2, start.call_count)
        self.assertEqual(saved, config.read_bytes())
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG) as fetch:
            self.assertEqual(200, self.post(path)[0])
            fetch.assert_called_once_with(source)
        row, = json.loads(self.request("GET")[1])["data"]
        self.assertIs(row["has_source"], True)
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG), \
                patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_stop_core"), \
                patch.object(self.service, "_start", side_effect=OSError("private-token")):
            status, body = self.post(path, {"source": "https://example.invalid/new-token"})
            self.assertEqual(502, status, body)
            self.assertIn("旧实例重启失败", json.loads(body)["error"])
            self.assertNotIn(b"private-token", body)
        self.assertEqual(saved, config.read_bytes())
        self.assertEqual(source, (directory / "source.url").read_text(encoding="utf-8"))
        if sys.platform == "linux":
            self.assertEqual(0o600, (directory / "source.url").stat().st_mode & 0o777)

    def test_legacy_config_adds_only_disabled_process_detection(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "legacy", "source": "https://example.invalid/sub"})
        item = self.service.manager.get(ident)
        path = self.service.manager.instances_dir / ident / "config.yaml"
        config = yaml.safe_load(path.read_bytes())
        config.pop("find-process-mode", None)
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        migrated = self.service._load_managed_config(item)
        self.assertEqual({**config, "find-process-mode": "off"}, migrated)
        self.assertEqual(migrated, yaml.safe_load(path.read_bytes()))

    def test_mode_and_delay_are_scoped_to_the_instance(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        path = f"/api/instances/{ident}"
        self.assertEqual(200, self.post(path + "/mode", {"mode": "global"})[0])
        self.assertEqual("global", json.loads(self.request("GET", path + "/nodes")[1])["data"]["mode"])
        self.assertEqual(409, self.post(path + "/delay", {"node": "sample"})[0])
        item = self.service.manager.get(ident)
        secret = self.service._load_managed_config(item)["secret"]
        calls = []

        class Controller(BaseHTTPRequestHandler):
            def do_PATCH(self):
                calls.append((self.command, self.path, self.headers.get("Authorization"),
                              json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(204)
                self.end_headers()

            def do_GET(self):
                calls.append((self.command, self.path, self.headers.get("Authorization"), None))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"delay": 38}')

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", item.controller_port), Controller) as controller, \
                patch.object(self.service, "_running", return_value=True):
            worker = threading.Thread(target=controller.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertEqual(400, self.post(path + "/mode", {"mode": "bad"})[0])
                self.assertEqual(400, self.post(path + "/delay", {"node": "sample", "url": "http://localhost"})[0])
                self.assertEqual(400, self.post(path + "/delay", {"node": "DIRECT"})[0])
                self.assertEqual(200, self.post(path + "/mode", {"mode": "direct"})[0])
                self.assertEqual({"ok": True, "data": {"delay": 38}},
                                 json.loads(self.post(path + "/delay", {"node": "sample"})[1]))
            finally:
                controller.shutdown()
                worker.join(2)
        self.assertEqual(2, len(calls))
        self.assertEqual(("PATCH", "/configs", f"Bearer {secret}", {"mode": "direct"}), calls[0])
        method, target, auth, _ = calls[1]
        probe = urlsplit(target)
        self.assertEqual(("GET", "/proxies/sample/delay", f"Bearer {secret}"), (method, probe.path, auth))
        # 与桌面版 webview_app.py 的 DELAY_URL 与 5000ms 超时保持一致。
        self.assertEqual(["http://www.gstatic.com/generate_204"], parse_qs(probe.query)["url"])
        self.assertEqual(["5000"], parse_qs(probe.query)["timeout"])

    def test_controller_reads_proxy_state_larger_than_management_request_limit(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        item = self.service.manager.get(ident)
        payload = {"proxies": {"choice": {"now": "sample", "history": ["x" * 100] * 500}}}

        class Controller(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", item.controller_port), Controller) as controller:
            worker = threading.Thread(target=controller.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertEqual(payload, self.service._controller(item, "test-secret", "GET", "/proxies"))
            finally:
                controller.shutdown()
                worker.join(2)

    def test_node_switch_requires_member_of_managed_group_and_uses_authenticated_controller(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample, DIRECT]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        item = self.service.manager.get(ident)
        config = self.service._load_managed_config(item)
        now = "sample"

        def core(instance, token, method, path, payload=None):
            nonlocal now
            self.assertEqual((item, config["secret"]), (instance, token))
            if method == "PUT":
                self.assertEqual("/proxies/choice", path)
                now = payload["name"]
            elif path == "/connections":
                return {"connections": []}
            else:
                self.assertEqual(("GET", "/proxies/choice"), (method, path))
                return {"type": "Selector", "all": ["sample", "DIRECT"], "now": now}

        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=core) as controller:
            self.assertEqual(400, self.post(f"/api/instances/{ident}/node", {"group": "choice", "node": "missing"})[0])
            self.assertEqual(400, self.post(f"/api/instances/{ident}/node", {"group": "missing", "node": "sample"})[0])
            self.assertEqual(200, self.post(f"/api/instances/{ident}/node", {"group": "choice", "node": "DIRECT"})[0])
            self.assertEqual(400, self.post(f"/api/instances/{ident}/node", {"group": "choice", "node": "sample", "extra": 1})[0])
            status, body = self.post(f"/api/instances/{ident}/node", {"group": "choice", "node": "sample"})
            self.assertEqual(200, status, body)
        self.assertEqual((item, config["secret"], "PUT", "/proxies/choice", {"name": "sample"}),
                          [call.args for call in controller.call_args_list if call.args[2] == "PUT"][-1])

    def test_runtime_mode_and_global_projection_are_allowlisted(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        for mode in ("global", "rule", "direct"):
            with self.subTest(mode=mode), patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_controller", side_effect=[
                        {"mode": mode, "secret": "private-secret"},
                        {"proxies": {"GLOBAL": {"type": "Selector", "now": "DIRECT", "secret": "private-secret",
                            "all": ["sample", "choice", "DIRECT", "REJECT", "GLOBAL", "private-secret", {}, "PASS"]}}}]):
                status, body = self.request("GET", f"/api/instances/{ident}/nodes")
                self.assertEqual(200, status, body)
                data = json.loads(body)["data"]
                self.assertEqual(mode, data["mode"])
                self.assertEqual({"name": "GLOBAL", "type": "select", "now": "DIRECT",
                                  "nodes": ["sample", "choice", "DIRECT", "REJECT"]}, data["groups"][-1])
                self.assertNotIn(b"private-secret", body)

    def test_global_switch_validates_runtime_members_and_cleans_only_target_chains(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ids = [self.service._create({"name": "fixture", "source": "https://example.invalid/sub"}) for _ in range(2)]
        item = self.service.manager.get(ids[0])
        calls = []
        now = "DIRECT"

        def core(instance, token, method, path, payload=None):
            nonlocal now
            self.assertEqual(item, instance)
            calls.append((method, path, payload))
            if method == "PUT":
                now = payload["name"]
            elif path == "/proxies/GLOBAL":
                return {"type": "Selector", "all": ["sample", "DIRECT", "private-secret"], "now": now}
            elif path == "/connections":
                return {"connections": [
                    {"id": "a/b?x#y", "chains": ["sample", "GLOBAL"]},
                    {"id": "other", "chains": ["sample", "choice"]},
                    {"id": "empty", "chains": []}, {"id": "missing"},
                    {"id": "string", "chains": "GLOBAL"},
                    {"id": "bad", "chains": ["GLOBAL", {}]},
                    {"chains": ["GLOBAL"]}, {"id": "", "chains": ["GLOBAL"]}]}

        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=core):
            path = f"/api/instances/{item.id}/node"
            self.assertEqual(400, self.post(path, {"group": "GLOBAL", "node": "private-secret"})[0])
            status, body = self.post(path, {"group": "GLOBAL", "node": "sample"})
            self.assertEqual(200, status, body)
        self.assertEqual([("GET", "/proxies/GLOBAL", None), ("PUT", "/proxies/GLOBAL", {"name": "sample"}),
                          ("GET", "/proxies/GLOBAL", None), ("GET", "/connections", None),
                          ("DELETE", "/connections/a%2Fb%3Fx%23y", None)], calls)

    def test_runtime_nodes_reject_invalid_mode_and_do_not_leak_global_now(self):
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        for runtime in ({}, None, {"mode": "private-secret"}, {"mode": {"secret": "private-secret"}}):
            with self.subTest(runtime=runtime), patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_controller", return_value=runtime) as controller:
                status, body = self.request("GET", f"/api/instances/{ident}/nodes")
                self.assertEqual(502, status, body)
                self.assertNotIn(b"private-secret", body)
                self.assertEqual(1, controller.call_count)
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=[{"mode": "global"}, {"proxies": {
                    "GLOBAL": {"type": "Selector", "all": ["sample"], "now": "private-secret"}}}]):
            status, body = self.request("GET", f"/api/instances/{ident}/nodes")
            self.assertEqual(200, status, body)
            self.assertNotIn("now", json.loads(body)["data"]["groups"][-1])
            self.assertNotIn(b"private-secret", body)

    def test_node_switch_encodes_group_and_does_not_delete_unrelated_or_missing_chains(self):
        raw = CONFIG + b"proxy-groups: [{name: 'choice/a?b#c', type: select, proxies: [sample]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        state = {"type": "Selector", "all": ["sample"], "now": "sample"}
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=[state, None, state, {"connections": [
                    {"id": "one", "chains": ["sample", "other"]}, {"id": "two"},
                    {"id": "three", "chains": None}, {"id": "four", "chains": []}]}]) as controller:
            status, body = self.post(f"/api/instances/{ident}/node", {"group": "choice/a?b#c", "node": "sample"})
            self.assertEqual(200, status, body)
            self.assertEqual([("GET", "/proxies/choice%2Fa%3Fb%23c"),
                              ("PUT", "/proxies/choice%2Fa%3Fb%23c"),
                              ("GET", "/proxies/choice%2Fa%3Fb%23c"), ("GET", "/connections")],
                             [call.args[2:4] for call in controller.call_args_list])

    def test_node_switch_rejects_auto_groups_and_unverified_global_members(self):
        raw = CONFIG + b"proxy-groups: [{name: auto, type: url-test, proxies: [sample]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        for group, state in (("auto", None), ("GLOBAL", {"type": "Selector", "all": ["DIRECT"]}),
                             ("GLOBAL", {"type": "URLTest", "all": ["sample"]}),
                             ("GLOBAL", {"type": "Selector", "all": "sample"})):
            with self.subTest(group=group, state=state), patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_controller", return_value=state) as controller:
                self.assertEqual(400, self.post(f"/api/instances/{ident}/node", {"group": group, "node": "sample"})[0])
                self.assertFalse(any(call.args[2] != "GET" for call in controller.call_args_list))

    def test_node_switch_partial_failures_are_sanitized_without_rollback_claims(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample, DIRECT]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        state = {"type": "Selector", "all": ["sample", "DIRECT"], "now": "sample"}
        cases = [
            ([state, OSError("private-secret")], "节点切换请求失败，实际选择未确认；请刷新检查，未执行回滚。"),
            ([state, None, {**state, "now": "DIRECT"}], "节点切换未确认，实际选择与请求不一致或无法读取；请刷新检查，未执行回滚。"),
            ([state, None, ValueError("private-secret")], "节点切换未确认，实际选择与请求不一致或无法读取；请刷新检查，未执行回滚。"),
            ([state, None, state, OSError("private-secret")], "节点已切换，但旧连接清理未完成；请重试切换或手动重连，未执行回滚。"),
            ([state, None, state, {"connections": "private-secret"}], "节点已切换，但旧连接清理未完成；请重试切换或手动重连，未执行回滚。"),
            ([state, None, state, {"connections": [{"id": "one", "chains": ["choice"]},
                {"id": "two", "chains": ["choice"]}]}, OSError("private-secret"), None],
             "节点已切换，但旧连接清理未完成；请重试切换或手动重连，未执行回滚。"),
        ]
        for responses, message in cases:
            with self.subTest(message=message, count=len(responses)), patch.object(self.service, "_running", return_value=True), \
                    patch.object(self.service, "_controller", side_effect=responses) as controller:
                status, body = self.post(f"/api/instances/{ident}/node", {"group": "choice", "node": "sample"})
                self.assertEqual(502, status, body)
                self.assertEqual({"ok": False, "error": message}, json.loads(body))
                self.assertEqual(len(responses), controller.call_count)

    def test_controller_accepts_payloadless_delete_204_and_closes_client(self):
        with patch("fnos_service.http.client.HTTPConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 204
            item = SimpleNamespace(controller_port=12345)
            self.assertIsNone(self.service._controller(item, "fixture-secret", "DELETE", "/connections/one"))
            connect.assert_called_once_with("127.0.0.1", 12345, timeout=4)
            self.assertIsNone(connect.return_value.request.call_args.kwargs["body"])
            connect.return_value.close.assert_called_once()

    def test_node_switch_requires_running_instance_and_sanitizes_controller_failure(self):
        raw = CONFIG + b"proxy-groups: [{name: choice, type: select, proxies: [sample]}]\n"
        with patch.object(self.service, "_fetch_subscription", return_value=raw):
            ident = self.service._create({"name": "fixture", "source": "https://example.invalid/sub"})
        path = f"/api/instances/{ident}/node"
        with patch.object(self.service, "_running", return_value=False):
            self.assertEqual(409, self.post(path, {"group": "choice", "node": "sample"})[0])
        with patch.object(self.service, "_running", return_value=True), \
                patch.object(self.service, "_controller", side_effect=ValueError("private-secret")):
            status, body = self.post(path, {"group": "choice", "node": "sample"})
            self.assertEqual(502, status)
            self.assertNotIn(b"private-secret", body)

    @unittest.skipIf(sys.platform == "darwin", "飞牛服务仅面向 Linux；此子进程集成桩在 macOS runner 上未就绪")
    def test_independent_start_stop_and_failed_start(self):
        payload = {"name": "示例", "source": "http://127.0.0.1/private-token"}
        with patch.object(self.service, "_fetch_subscription", return_value=CONFIG):
            ids = [json.loads(self.post(payload=payload)[1])["data"]["id"] for _ in range(2)]
        items = {item.id: item for item in self.service.manager.list_instances()}
        processes = []
        self.addCleanup(lambda: [self.service._stop_core(ident) for ident in ids])

        def spawn(directory):
            item = items[directory.name]
            config = yaml.safe_load((directory / "config.yaml").read_bytes())
            script = """
import socket, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Version(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path == '/version' and self.headers.get('Authorization') == 'Bearer ' + sys.argv[3]
        self.send_response(200 if ok else 401)
        self.end_headers()
with socket.socket() as proxy:
    proxy.bind(('127.0.0.1', int(sys.argv[1])))
    proxy.listen()
    with HTTPServer(('127.0.0.1', int(sys.argv[2])), Version) as server:
        server.serve_forever()
"""
            process = subprocess.Popen([sys.executable, "-c", script, str(item.proxy_port),
                                        str(item.controller_port), config["secret"]],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(process)
            return process

        first, second = (f"/api/instances/{ident}" for ident in ids)
        with patch.object(self.service, "_spawn_core", side_effect=spawn):
            self.assertEqual(200, self.post(first + "/start")[0])
            self.assertEqual(200, self.post(second + "/start")[0])
            self.assertEqual(409, self.post(first + "/delete")[0])
            self.assertEqual(200, self.post(first + "/stop")[0])
            self.assertIsNotNone(processes[0].poll())
            self.assertIsNone(processes[1].poll())
            self.assertEqual(200, self.post(first + "/delete")[0])
            row, = json.loads(self.request("GET")[1])["data"]
            self.assertTrue(row["running"])
            self.assertEqual(200, self.post(second + "/stop")[0])
        with patch.object(self.service, "_port_free", return_value=True), \
                patch.object(self.service, "_spawn_core", side_effect=OSError("private-token")):
            with self.assertLogs("fnos_service", level="WARNING") as logs:
                status, body = self.post(second + "/start")
            self.assertEqual(400, status)
            self.assertNotIn("private-token", str(logs.output) + body.decode())
        restarted = FnosService(self.service.appdest, self.service.vardir)
        self.assertEqual([ids[1]], [item.id for item in restarted.manager.list_instances()])
        self.assertFalse(restarted._running(ids[1]))


@unittest.skipUnless(sys.platform == "linux", "需要 Linux Unix socket 和进程生命周期支持")
class LinuxServiceTests(unittest.TestCase):
    def test_verified_download_executes_from_sealed_descriptor(self):
        binary = Path("/bin/true").read_bytes()
        if not FnosService._is_linux_core(binary) or not hasattr(os, "memfd_create"):
            self.skipTest("需要 Linux x86-64 和 memfd")
        archive = gzip.compress(binary)
        with tempfile.TemporaryDirectory() as tmp, \
                patch("fnos_service._CORE_ARCHIVE_SHA256", hashlib.sha256(archive).hexdigest()):
            root = Path(tmp)
            service = FnosService(root / "app", root / "var")
            path = service._core_paths["downloaded"]
            path.touch(mode=0o600)
            path.write_bytes(archive)
            service._settings({"download_proxy": "", "language": "auto", "core_path": str(path)})
            process = service._spawn_core(root)
            try:
                self.assertEqual(0, process.wait(timeout=4))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=2)

    def test_core_exits_when_its_service_parent_is_killed(self):
        import select

        if not hasattr(os, "pidfd_open"):
            self.skipTest("需要 Linux pidfd")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            core = root / "app" / "bin" / "mihomo"
            core.parent.mkdir(parents=True)
            ready = root / "ready"
            core.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nimport time\n"
                            f"Path({str(ready)!r}).touch()\ntime.sleep(15)\n", encoding="utf-8")
            core.chmod(0o700)
            code = """
from pathlib import Path
import sys, time
from fnos_service import FnosService
root = Path(sys.argv[1])
service = FnosService(root / 'app', root / 'var')
process = service._spawn_core(root)
(root / 'pid').write_text(str(process.pid))
time.sleep(15)
"""
            parent = subprocess.Popen([sys.executable, "-c", code, tmp], cwd=Path(__file__).resolve().parents[1])
            try:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline and not (ready.exists() and (root / "pid").exists()):
                    if parent.poll() is not None:
                        self.fail("测试服务提前退出")
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), "隔离核心未进入运行状态")
                fd = os.pidfd_open(int((root / "pid").read_text()))
                try:
                    poller = select.poll()
                    poller.register(fd, select.POLLIN)
                    self.assertEqual([], poller.poll(0))
                    parent.kill()
                    parent.wait(timeout=2)
                    self.assertTrue(poller.poll(2000), "服务父进程被杀死后核心仍在运行")
                finally:
                    os.close(fd)
            finally:
                if parent.poll() is None:
                    parent.kill()
                    parent.wait(timeout=2)

    def test_real_unix_peer_credentials_and_stale_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = FnosService(root / "app", root / "var", gateway_uid=os.getuid(), admin_origin=ORIGIN)
            service.appdest.mkdir()
            with socket.socket(socket.AF_UNIX) as stale:
                stale.bind(str(service.socket_path))
            thread = threading.Thread(target=service.serve_forever)
            thread.start()
            try:
                for _ in range(100):
                    with socket.socket(socket.AF_UNIX) as client:
                        client.settimeout(2)
                        try:
                            client.connect(str(service.socket_path))
                        except (FileNotFoundError, ConnectionRefusedError):
                            time.sleep(0.02)
                            continue
                        client.sendall(f"GET {APP_PREFIX}/api/instances HTTP/1.1\r\nHost: nas.invalid\r\n{IDENTITY}\r\n".encode())
                        with client.makefile("rb") as response:
                            self.assertIn(b"200", response.readline())
                        break
                else:
                    self.fail("Unix socket 未就绪")
            finally:
                service.stop()
                thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertFalse(service.socket_path.exists())
