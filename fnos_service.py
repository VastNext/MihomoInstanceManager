"""仅通过 fnOS 网关访问的实例服务。"""
import errno
import gzip
import hashlib
import http.client
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlsplit

import yaml

from instance_manager import Instance, InstanceManager
from portable_config import normalize_proxy_url

APP_PREFIX = "/app/mihomo-multi-manager"
MAX_BODY = 10 * 1024
# 核心策略响应含节点历史，使用独立上限，不放宽管理写请求限制。
MAX_CONTROLLER_BODY = 4 * 1024 * 1024
MAX_SUBSCRIPTION = 2 * 1024 * 1024
_MODES = ("rule", "global", "direct")
# 与桌面版 webview_app.py 的 DELAY_URL 保持一致。
_DELAY_URL = "http://www.gstatic.com/generate_204"
_ADMIN_CORE = Path("/opt/mihomo-multi-manager/mihomo")
_CORE_VERSION = "v1.19.34"
_CORE_URL = (f"https://github.com/MetaCubeX/mihomo/releases/download/{_CORE_VERSION}/"
             f"mihomo-linux-amd64-compatible-{_CORE_VERSION}.gz")
# 与飞牛打包锁定同一份官方资产；校验压缩包后才解压执行。
_CORE_ARCHIVE_SHA256 = "2763f5b414527f7baf6dc57e3f82f3ab561eedf34bfd7c2f2cde1f7e592efe06"
_MAX_CORE_ARCHIVE = 32 * 1024 * 1024
_MAX_CORE_BINARY = 80 * 1024 * 1024
_CORE_ERRORS = (OSError, ValueError, http.client.HTTPException, subprocess.TimeoutExpired, yaml.YAMLError)
_TOP = {"proxies", "proxy-groups", "rules", "authentication", "mode", "log-level", "ipv6", "unified-delay", "tcp-concurrent"}
_IMPORT_DROP = {"port", "socks-port", "mixed-port", "redir-port", "tproxy-port", "allow-lan", "bind-address",
                "external-controller", "secret", "dns", "hosts", "find-process-mode", "profile", "sniffer",
                "keep-alive-interval"}
_PROXY = {"name", "type", "server", "port", "username", "password", "uuid", "alterId", "cipher",
           "tls", "sni", "skip-cert-verify", "network", "udp", "servername", "client-fingerprint",
           "ws-opts", "flow", "alpn", "reality-opts"}
_ANYTLS_TIMERS = {"idle-session-check-interval", "idle-session-timeout", "min-idle-session"}
_GROUP_INTS = {"interval", "timeout", "max-failed-times", "tolerance"}
_RULES = {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6", "MATCH"}
_IMPORT_DROP_RULES = {"PROCESS-NAME", "GEOIP"}
# exec 前禁止提权并绑定父进程生命周期；父进程已退出时不启动核心。
_CORE_EXEC = """
import ctypes, os, signal, sys
libc = ctypes.CDLL(None)
if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(1, signal.SIGKILL, 0, 0, 0):
    sys.exit(126)
if os.getppid() != int(sys.argv[1]):
    sys.exit(126)
if sys.argv[2].isdigit():
    fd = int(sys.argv[2])
    os.set_inheritable(fd, False)
    os.execve(fd, ["mihomo", *sys.argv[3:]], os.environ)
else:
    os.execv(sys.argv[2], sys.argv[2:])
"""


class _RequestError(Exception):
    def __init__(self, status, message, *, code=None):
        super().__init__(status, message)
        self.status, self.code = status, code

    @property
    def message(self):
        return self.args[1]


def _atomic_write(path, content):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _read_private(path, limit):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError()
    with os.fdopen(os.open(path, flags), "rb") as stream:
        current = os.fstat(stream.fileno())
        if (not os.path.samestat(info, current) or not stat.S_ISREG(current.st_mode)
                or (sys.platform == "linux" and (current.st_uid != os.geteuid() or current.st_mode & 0o077))):
            raise ValueError()
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError()
    return content


def _subscription_url(url):
    if not url or any(char.isspace() or ord(char) < 33 or ord(char) == 127 or char == '\\' for char in url):
        raise ValueError()
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.fragment or parsed.port == 0):
        raise ValueError()
    return parsed.scheme


class _SubscriptionRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _subscription_url(newurl) != "https" and req.type == "https":
            raise ValueError()
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _load_config(raw):
    if len(raw) > MAX_SUBSCRIPTION:
        raise ValueError()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    depth = documents = 0
    for count, event in enumerate(yaml.parse(text, Loader=yaml.SafeLoader)):
        depth += isinstance(event, yaml.CollectionStartEvent) - isinstance(event, yaml.CollectionEndEvent)
        documents += isinstance(event, yaml.DocumentStartEvent)
        if (depth > 6 or documents > 1 or count > 50000 or isinstance(event, yaml.AliasEvent)
                or getattr(event, "anchor", None) is not None or getattr(event, "tag", None) is not None):
            raise ValueError()
    class Loader(yaml.SafeLoader):
        pass
    def mapping(loader, node):
        result = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=True)
            if not isinstance(key, str) or key in result:
                raise ValueError()
            result[key] = loader.construct_object(value_node, deep=True)
        return result
    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    return yaml.load(text, Loader=Loader)


def _validate_config(raw):
    data = _load_config(raw)
    if isinstance(data, list):
        data = {"proxies": data}
    if isinstance(data, dict):
        data = {key: value for key, value in data.items() if key not in _IMPORT_DROP}
    return _validate_fields(data, importing=True)


def _validate_fields(data, *, importing=False):
    if not isinstance(data, dict) or set(data) - _TOP or not isinstance(data.get("proxies"), list) or not data["proxies"]:
        raise ValueError()
    names = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
    for proxy in data["proxies"]:
        if not isinstance(proxy, dict) or not {"name", "type", "server", "port"} <= set(proxy):
            raise ValueError()
        kind = proxy["type"]
        if set(proxy) - (_PROXY | _ANYTLS_TIMERS if kind == "anytls" else _PROXY):
            raise ValueError()
        for key, value in proxy.items():
            expected = (bool if key in {"tls", "skip-cert-verify", "udp"}
                        else int if key in {"port", "alterId"} or key in _ANYTLS_TIMERS
                        else dict if key in {"ws-opts", "reality-opts"} else list if key == "alpn" else str)
            if type(value) is not expected:
                raise ValueError()
        name = proxy["name"]
        if (not name or not name.isprintable() or name != name.strip() or ',' in name or name in names or name == "GLOBAL"
                or kind not in {"ss", "socks5", "http", "vmess", "vless", "trojan", "anytls"}
                or not re.fullmatch(r"[a-zA-Z0-9.:%_-]+", proxy["server"])
                or not 1 <= proxy["port"] <= 65535 or proxy.get("network", "tcp") not in {"tcp", "ws"}):
            raise ValueError()
        names.add(name)
        ws = proxy.get("ws-opts", {})
        headers = ws.get("headers", {})
        if (set(ws) - {"path", "headers"} or not isinstance(ws.get("path", "/"), str)
                or not ws.get("path", "/").startswith("/") or not isinstance(headers, dict)
                or set(headers) - {"Host"} or any(not isinstance(value, str) for value in headers.values())):
            raise ValueError()
        if any(not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,255}", value)
               for value in proxy.get("alpn", [])):
            raise ValueError()
        if kind == "anytls" and (not proxy.get("password") or proxy.get("tls", True) is not True
                                or proxy.get("network", "tcp") != "tcp" or "ws-opts" in proxy
                                or any(not 0 <= proxy[key] <= 2**31 - 1 for key in _ANYTLS_TIMERS & proxy.keys())):
            raise ValueError()
        if "reality-opts" in proxy:
            reality = proxy["reality-opts"]
            public_key, short_id = reality.get("public-key"), reality.get("short-id", "")
            if (kind != "vless" or not proxy.get("tls") or not proxy.get("uuid")
                    or set(reality) - {"public-key", "short-id", "support-x25519mlkem768"}
                    or not isinstance(public_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", public_key)
                    or not isinstance(short_id, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){0,8}", short_id)
                    or type(reality.get("support-x25519mlkem768", False)) is not bool):
                raise ValueError()
    groups = data.get("proxy-groups", [])
    if not isinstance(groups, list):
        raise ValueError()
    required = {"name", "type", "proxies"}
    for group in groups:
        if (not isinstance(group, dict) or not required <= set(group)
                or set(group) - required - _GROUP_INTS - {"url", "lazy", "expected-status"}
                or group["type"] not in ("select", "url-test", "fallback") or not isinstance(group["name"], str)
                or not group["name"] or group["name"] != group["name"].strip() or ',' in group["name"]
                or not group["name"].isprintable() or group["name"] in names or group["name"] == "GLOBAL"
                or not isinstance(group["proxies"], list) or not group["proxies"]
                or not all(isinstance(x, str) for x in group["proxies"])
                or type(group.get("lazy", True)) is not bool
                or any(type(group[key]) is not int or not 0 <= group[key] <= 2**31 - 1
                       for key in _GROUP_INTS & group.keys())):
            raise ValueError()
        if "url" in group:
            if not isinstance(group["url"], str):
                raise ValueError()
            _subscription_url(group["url"])
        status = group.get("expected-status", "*")
        if type(status) is int:
            status = str(status)
        if (not isinstance(status, str) or (status != "*" and not re.fullmatch(
                r"[1-5][0-9]{2}(?:-[1-5][0-9]{2})?(?:/[1-5][0-9]{2}(?:-[1-5][0-9]{2})?)*", status))):
            raise ValueError()
        if status != "*" and any('-' in part and part[:3] > part[4:] for part in status.split('/')):
            raise ValueError()
        names.add(group["name"])
    # 先收集全部组名，再拓扑遍历；允许前向引用且不受递归深度限制。
    pending = {group["name"]: 0 for group in groups}
    dependents = {name: [] for name in pending}
    for group in groups:
        name = group["name"]
        for target in set(group["proxies"]):
            if target not in names:
                raise ValueError()
            if target in pending:
                pending[name] += 1
                dependents[target].append(name)
    ready = [name for name in pending if not pending[name]]
    for name in ready:
        for dependent in dependents[name]:
            pending[dependent] -= 1
            if not pending[dependent]:
                ready.append(dependent)
    if len(ready) != len(groups):
        raise ValueError()
    rules, auth = data.get("rules", []), data.get("authentication", [])
    if not isinstance(rules, list) or not isinstance(auth, list):
        raise ValueError()
    kept_rules = []
    for rule in rules:
        fields = [field.strip() for field in rule.split(',')] if isinstance(rule, str) else ['']
        kind = fields[0]
        if importing and kind in _IMPORT_DROP_RULES:
            continue
        target = 1 if kind == "MATCH" else 2
        if (kind not in _RULES or len(fields) <= target or fields[target] not in names
                or (target == 2 and (not fields[1] or not fields[1].isprintable()))
                or (fields[target + 1:] and not (kind in {"IP-CIDR", "IP-CIDR6"}
                                                 and fields[target + 1:] == ["no-resolve"]))):
            raise ValueError()
        kept_rules.append(rule)
    if importing and "rules" in data:
        data["rules"] = kept_rules
    if any(not isinstance(x, str) or not x.isprintable() or not all(x.partition(':')[::2]) for x in auth):
        raise ValueError()
    if (data.get("mode", "rule") not in _MODES
            or data.get("log-level", "warning") not in ("silent", "error", "warning", "info", "debug")
            or any(type(data[key]) is not bool for key in ("ipv6", "unified-delay", "tcp-concurrent") if key in data)):
        raise ValueError()
    return data


class FnosService:
    def __init__(self, appdest, vardir, gateway_uid=None, admin_origin="", manager=None):
        self.appdest, self.vardir = Path(appdest).resolve(), Path(vardir).resolve()
        self.core_path = self.appdest / "bin" / "mihomo"
        self.gateway_uid = gateway_uid
        origins = [admin_origin] if isinstance(admin_origin, str) else admin_origin
        if not isinstance(origins, list):
            raise ValueError("可信来源必须是字符串或字符串列表。")
        self.admin_origins = frozenset(self._normalize_origin(origin) for origin in origins if origin != "")
        if origins != [""] and (not origins or "" in origins):
            raise ValueError("可信来源名单不能为空。")
        self.manager = manager if manager is not None else InstanceManager(self.vardir / "mihomo-multi-manager", core_path=self.core_path)
        self.socket_path = self.appdest / "app.sock"
        self._stopping = False
        self._processes = {}

    @staticmethod
    def _normalize_origin(origin):
        if not isinstance(origin, str) or re.search(r"[\s\x00-\x1f\x7f\\]", origin):
            raise ValueError("可信来源格式无效。")
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(char in origin.split("://", 1)[-1] for char in "/?#")
                or parsed.netloc.endswith(":") or parsed.port == 0
                or not re.fullmatch(r"[a-zA-Z0-9.:%_\[\]-]+", parsed.netloc)):
            raise ValueError("可信来源仅允许 HTTP(S) 协议、主机和可选端口。")
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host)}]"
        port = parsed.port
        suffix = "" if port is None or port == (443 if parsed.scheme == "https" else 80) else f":{port}"
        return f"{parsed.scheme}://{host}{suffix}"

    def _peer_uid(self, conn):
        if not hasattr(socket, "SO_PEERCRED") or conn.family != socket.AF_UNIX:
            return None
        try:
            return struct.unpack("iII", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII")))[1]
        except OSError:
            return None

    def _handler_type(self):
        service = self
        class Handler(BaseHTTPRequestHandler):
            timeout = 3
            default_request_version = "HTTP/1.0"

            def log_message(self, *_):
                pass
            def send_error(self, code, *_):
                self.error(code, "不支持或无法解析的请求。")
            def reply(self, code, data, *, location=None):
                payload = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
                self.close_connection = True
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8" if isinstance(data, bytes) else "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if location is not None:
                    self.send_header("Location", location)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)
            def error(self, code, message, extra=None):
                self.reply(code, {"ok": False, "error": message, **(extra or {})})
            def identity(self):
                h = self.headers
                users, admins = h.get_all("X-Trim-Userid", []), h.get_all("X-Trim-Isadmin", [])
                if (type(service.gateway_uid) is not int or service._peer_uid(self.connection) != service.gateway_uid
                        or len(users) != 1 or not re.fullmatch(r"[0-9]+", users[0]) or admins != ["true"]
                        or len(h.get_all("Origin", [])) > 1 or h.defects):
                    self.error(403, "无权访问管理服务。")
                    return False
                return True
            def route_target(self):
                # 读取原始请求目标，避免标准库将前导双斜杠折叠成有效路径。
                target = self.requestline.split()[1]
                if (not target.startswith("/") or target.startswith("//")
                        or "#" in target or re.search(r"[^\x21-\x7e]", target)):
                    return "", "", ""
                return target.partition("?")
            def do_GET(self):
                if not self.identity(): return
                path, separator, query = self.route_target()
                if path == APP_PREFIX:
                    self.reply(307, b"", location=APP_PREFIX + "/" + separator + query)
                elif path == APP_PREFIX + "/":
                    page = service.appdest / "fnos.html"
                    try:
                        if not stat.S_ISREG(page.lstat().st_mode):
                            raise OSError()
                        content = page.read_bytes()
                    except OSError:
                        self.error(404, "页面不存在。")
                    else:
                        self.reply(200, content)
                elif path == APP_PREFIX + "/api/instances":
                    try:
                        rows = [{"id": x.id, "name": x.name, "proxy_port": x.proxy_port,
                                 "running": service._running(x.id), "allow_lan": x.allow_lan,
                                 "has_source": service._has_source(x), "lan_ipv4": service._lan_ipv4(x)}
                                for x in service.manager.list_instances()]
                    except (OSError, ValueError):
                        self.error(500, "实例清单读取失败。")
                        return
                    self.reply(200, {"ok": True, "data": rows})
                elif path == APP_PREFIX + "/api/settings":
                    try:
                        self.reply(200, {"ok": True, "data": service._settings()})
                    except (OSError, ValueError):
                        self.error(500, "全局设置读取失败。")
                elif match := re.fullmatch(re.escape(APP_PREFIX) + r"/api/instances/([0-9a-f]{32})/(nodes|settings)", path):
                    try:
                        item = service._get_instance(match[1])
                    except _RequestError as exc:
                        self.error(exc.status, exc.message, {"code": exc.code} if exc.code else None)
                        return
                    except (OSError, ValueError):
                        self.error(500, "实例清单读取失败。")
                        return
                    if match[2] == "settings":
                        try:
                            self.reply(200, {"ok": True, "data": service._instance_settings(item)})
                        except (OSError, ValueError):
                            self.error(500, "实例设置读取失败。")
                        return
                    try:
                        config = service._load_managed_config(item)
                    except (OSError, ValueError, yaml.YAMLError):
                        self.error(500, "实例配置读取失败。")
                        return
                    groups = [{"name": x["name"], "type": x["type"], "nodes": x["proxies"]}
                              for x in config.get("proxy-groups", [])]
                    mode = config.get("mode", "rule")
                    if service._running(item.id):
                        try:
                            mode = service._controller(item, config["secret"], "GET", "/configs")["mode"]
                            if mode not in _MODES:
                                raise ValueError()
                            proxies = service._controller(item, config["secret"], "GET", "/proxies")["proxies"]
                            if not isinstance(proxies, dict):
                                raise ValueError()
                            current = proxies.get("GLOBAL")
                            if (isinstance(current, dict) and current.get("type") == "Selector"
                                    and isinstance(current.get("all"), list)):
                                allowed = {x["name"] for x in config["proxies"]} | {x["name"] for x in groups} | {"DIRECT", "REJECT"}
                                groups.append({"name": "GLOBAL", "type": "select", "nodes": [
                                    name for name in current["all"] if isinstance(name, str) and name in allowed]})
                            for group in groups:
                                current = proxies.get(group["name"], {})
                                now = current.get("now") if isinstance(current, dict) else None
                                if isinstance(now, str) and now in group["nodes"]:
                                    group["now"] = now
                        except (*_CORE_ERRORS, KeyError, TypeError):
                            self.error(502, "实例策略组读取失败。")
                            return
                    self.reply(200, {"ok": True, "data": {
                        "nodes": [{"name": x["name"], "type": x["type"]} for x in config["proxies"]],
                        "groups": groups,
                        "mode": mode,
                    }})
                else: self.error(404, "路径不存在。")
            def do_POST(self):
                if not self.identity(): return
                origins = self.headers.get_all("Origin", [])
                try:
                    trusted = len(origins) == 1 and service._normalize_origin(origins[0]) in service.admin_origins
                except ValueError:
                    trusted = False
                if not trusted:
                    self.error(403, "请求来源不受信任。", {"code": "untrusted_origin"})
                    return
                path, _, _ = self.route_target()
                create = path == APP_PREFIX + "/api/instances"
                settings = path == APP_PREFIX + "/api/settings"
                download = path == APP_PREFIX + "/api/settings/core/download"
                match = re.fullmatch(re.escape(APP_PREFIX) + r"/api/instances/([0-9a-f]{32})/(start|stop|delete|settings|mode|delay|update|lan|node)", path)
                if not create and not settings and not download and not match:
                    self.error(404, "路径不存在。")
                    return
                types = self.headers.get_all("Content-Type", [])
                if len(types) != 1 or not re.fullmatch(r"application/json(?:;\s*charset=utf-8)?", types[0], re.I):
                    self.error(415, "仅接受 UTF-8 JSON。")
                    return
                lengths, encodings = self.headers.get_all("Content-Length", []), self.headers.get_all("Transfer-Encoding", [])
                if len(lengths) != 1 or encodings or not re.fullmatch(r"[0-9]+", lengths[0]):
                    self.error(400, "请求长度无效。")
                    return
                if len(lengths[0]) > 5 or int(lengths[0]) > MAX_BODY:
                    self.error(413, "请求内容过大。")
                    return
                n = int(lengths[0])
                try:
                    body_bytes = self.rfile.read(n)
                    if len(body_bytes) != n: raise ValueError()
                    def pairs(items):
                        result = {}
                        for key, value in items:
                            if key in result: raise ValueError()
                            result[key] = value
                        return result
                    body = json.loads(body_bytes.decode("utf-8"), object_pairs_hook=pairs)
                    if not isinstance(body, dict): raise ValueError()
                except (OSError, ValueError, RecursionError):
                    self.error(400, "JSON 内容无效。")
                    return
                try:
                    if create:
                        data = {"id": service._create(body)}
                    elif settings:
                        data = service._settings(body)
                    elif download:
                        if body:
                            raise _RequestError(400, "核心下载只接受空对象。")
                        data = service._download_core()
                    else:
                        ident, action = match.groups()
                        item = service._get_instance(ident)
                        data = {"id": ident}
                        if action == "settings":
                            data = service._change_instance(item, body)
                        elif action == "mode":
                            service._set_mode(item, body)
                        elif action == "delay":
                            data = service._delay(item, body)
                        elif action == "lan":
                            data = service._set_lan(item, body)
                        elif action == "update":
                            data = service._update(item, body)
                        elif action == "node":
                            service._set_node(item, body)
                        else:
                            if body:
                                raise _RequestError(400, "该操作只接受空对象。")
                            if action == "start":
                                service._start(item)
                            elif action == "stop":
                                service._stop_core(ident)
                            else:
                                if service._running(ident):
                                    raise _RequestError(409, "请先停止实例。")
                                service.manager.delete(ident)
                except _RequestError as exc:
                    self.error(exc.status, exc.message, {"code": exc.code} if exc.code else None)
                    return
                except _CORE_ERRORS:
                    self.error(400, "无法完成操作，请检查输入、端口或订阅配置。")
                    return
                self.reply(200, {"ok": True, "data": data})
        return Handler

    def _get_instance(self, ident):
        for item in self.manager.list_instances():
            if item.id == ident:
                return item
        raise _RequestError(404, "实例不存在。")

    def _has_source(self, item):
        # 只暴露布尔存在性，绝不返回订阅 URL 本身。
        try:
            return stat.S_ISREG((self._instance_dir(item) / "source.url").lstat().st_mode)
        except (OSError, ValueError):
            return False

    @staticmethod
    def _lan_ipv4(item):
        # 仅 allow_lan 时计算；Linux NAS 按接口枚举 IPv4，不依赖容器/主机名解析。
        if not item.allow_lan:
            return []
        if sys.platform == "linux":
            import fcntl

            try:
                route = Path("/proc/net/route").read_text(encoding="ascii").splitlines()
                defaults = [fields for line in route[1:] if len(fields := line.split()) >= 8
                            and fields[1] == "00000000" and int(fields[3], 16) & 1]
                interface = min(defaults, key=lambda fields: int(fields[6], 16))[0]
            except (OSError, StopIteration, ValueError, IndexError):
                return []
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                request = struct.pack("256s", interface.encode("utf-8")[:15])
                result = fcntl.ioctl(sock.fileno(), 0x8915, request)
                addresses = {socket.inet_ntoa(result[20:24])}
            except OSError:
                return []
            finally:
                sock.close()
        else:
            # 测试环境的非 Linux 主机可能无法反向解析主机名；UDP connect 只选路、不发送数据。
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                    probe.connect(("192.0.2.1", 9))
                    address = probe.getsockname()[0]
                addresses = {address} if address and address != "0.0.0.0" else set()
            except OSError:
                return []
        return sorted(address for address in addresses
                      if (info := ipaddress.ip_address(address)).is_private
                      and not info.is_loopback and not info.is_link_local)

    @property
    def _core_paths(self):
        return {"package": self.appdest / "bin" / "mihomo", "admin": _ADMIN_CORE,
                "downloaded": self.manager.data_dir / "mihomo-official.gz"}

    def _saved_settings(self):
        path = self.manager.data_dir / "fnos-settings.json"
        if path.parent.resolve() != path.parent:
            raise ValueError()
        try:
            prefs = json.loads(_read_private(path, MAX_BODY))
        except FileNotFoundError:
            return {"download_proxy": "", "language": "auto", "core": "package"}
        if (not isinstance(prefs, dict) or not {"download_proxy", "language"} <= prefs.keys()
                or prefs.keys() - {"download_proxy", "language", "core"}
                or prefs.get("core", "package") not in ("package", "admin", "downloaded")):
            raise ValueError()
        return {"core": "package", **prefs}

    def _settings(self, body=None):
        saved = self._saved_settings()
        selection = saved["core"]
        if body is not None:
            if set(body) - {"download_proxy", "language", "core_path"}:
                raise ValueError()
        values = saved if body is None else body
        proxy, language = values.get("download_proxy"), values.get("language")
        if (not isinstance(proxy, str) or len(proxy) > 256
                or any(char in "@?#\\" or ord(char) < 32 or ord(char) == 127 for char in proxy)
                or language not in ("auto", "zh-CN", "en")):
            raise ValueError()
        prefs = {"download_proxy": normalize_proxy_url(proxy) or "", "language": language}
        paths = self._core_paths
        if body is not None:
            if "core_path" in body:
                selection = next((key for key, path in paths.items() if body["core_path"] == str(path)), None)
                if selection == "package":
                    self._packaged_core()
                elif selection == "admin":
                    self._admin_core()
                elif selection == "downloaded":
                    self._downloaded_core()
                else:
                    raise ValueError()
            _atomic_write(self.manager.data_dir / "fnos-settings.json",
                          json.dumps({**prefs, "core": selection}).encode("utf-8"))
        path = paths[selection]
        try:
            path.lstat()
        except FileNotFoundError:
            path = paths["package"]
        labels = {"package": "package", "admin": "admin", "downloaded": "downloaded"}
        return {"core_path": str(path), **prefs, "core_options": [
            {"path": str(candidate), "label": labels[key]}
            for key, candidate in paths.items() if key == "package" or os.path.lexists(candidate)
        ]}

    def _instance_settings(self, item, *, include_source=True):
        settings = {"name": item.name, "proxy_port": item.proxy_port, "allow_lan": item.allow_lan}
        if include_source:
            try:
                settings["source"] = _read_private(self._instance_dir(item) / "source.url", MAX_BODY).decode("utf-8")
            except FileNotFoundError:
                settings["source"] = ""
        return settings

    def _change_instance(self, item, body):
        name, port, lan = body.get("name"), body.get("proxy_port"), body.get("allow_lan")
        if (set(body) - {"name", "proxy_port", "allow_lan", "source"} or not isinstance(name, str)
                or not (name := name.strip()) or len(name) > 80 or not name.isprintable()
                or type(port) is not int or not 1024 <= port <= 65535 or type(lan) is not bool):
            raise ValueError()
        source_changed = False
        if "source" in body:
            source = body["source"]
            try:
                if not isinstance(source, str):
                    raise ValueError()
                _subscription_url(source)
            except ValueError:
                raise _RequestError(400, "订阅地址无效，请使用不含用户名、密码或片段的 HTTP/HTTPS 地址。", code="invalid_source") from None
            source_changed = source != self._instance_settings(item)["source"]
        if source_changed and (port, lan) != (item.proxy_port, item.allow_lan):
            raise _RequestError(400, "请分开保存订阅地址与端口或 LAN 设置，避免修改地址时应用配置。", code="source_network_conflict")
        updated = replace(item, name=name, proxy_port=port, allow_lan=lan)
        items = self.manager.list_instances()
        if (port, lan) != (item.proxy_port, item.allow_lan):
            if self._running(item.id):
                raise _RequestError(409, "修改代理端口或局域网访问前，请先停止实例。")
            if (port == item.controller_port or port == item.dns_port
                    or any(port in (x.proxy_port, x.controller_port, x.dns_port) for x in items if x.id != item.id)
                    or not self._port_free(port, "0.0.0.0" if lan else "127.0.0.1")):
                raise ValueError()
            path = self._instance_dir(item) / "config.yaml"
            old = _read_private(path, MAX_SUBSCRIPTION)
            config = self._load_managed_config(item, old)
            config.update(self._network_config(updated))
            _atomic_write(path, self._encode_config(config))
            try:
                self.manager._save([updated if x.id == item.id else x for x in items])
            except OSError:
                try:
                    _atomic_write(path, old)
                except OSError:
                    raise _RequestError(500, "实例清单保存失败，且配置回滚失败。") from None
                raise _RequestError(500, "实例清单保存失败，已恢复原配置。") from None
        elif name != item.name:
            self.manager._save([updated if x.id == item.id else x for x in items])
        if source_changed:
            _atomic_write(self._instance_dir(item) / "source.url", source.encode("utf-8"))
        return self._instance_settings(updated, include_source=False)

    def _set_mode(self, item, body):
        mode = body.get("mode")
        if set(body) != {"mode"} or mode not in _MODES:
            raise ValueError()
        path = self._instance_dir(item) / "config.yaml"
        old = _read_private(path, MAX_SUBSCRIPTION)
        config = self._load_managed_config(item, old)
        previous = config.get("mode", "rule")
        if previous == mode:
            return
        config["mode"] = mode
        _atomic_write(path, self._encode_config(config))
        if self._running(item.id):
            try:
                self._controller(item, config["secret"], "PATCH", "/configs", {"mode": mode})
            except _CORE_ERRORS:
                try:
                    _atomic_write(path, old)
                    self._controller(item, config["secret"], "PATCH", "/configs", {"mode": previous})
                except _CORE_ERRORS:
                    raise _RequestError(502, "切换模式失败，无法确认回滚；请检查实例或重新启动。") from None
                raise _RequestError(502, "切换模式失败，已恢复原模式。") from None

    def _set_lan(self, item, body):
        # 监听范围通过重启目标实例生效，不以控制器返回值推断监听已切换。
        enabled = body.get("enabled")
        if set(body) != {"enabled"} or type(enabled) is not bool:
            raise ValueError()
        if enabled == item.allow_lan:
            return {"allow_lan": enabled, "lan_ipv4": self._lan_ipv4(item), "restarted": False}
        config_path = self._instance_dir(item) / "config.yaml"
        old = _read_private(config_path, MAX_SUBSCRIPTION)
        config = self._load_managed_config(item, old)
        updated = replace(item, allow_lan=enabled)
        running = self._running(item.id)
        items = self.manager.list_instances()
        if running:
            try:
                self._stop_core(item.id)
            except _CORE_ERRORS:
                raise _RequestError(502, "无法停止实例，未更改局域网配置。") from None
        try:
            _atomic_write(config_path, self._encode_config({**config, **self._network_config(updated)}))
            if running:
                self._start(updated)
            self.manager._save([updated if x.id == item.id else x for x in items])
        except _CORE_ERRORS:
            try:
                if running:
                    self._stop_core(item.id)
                _atomic_write(config_path, old)
                self.manager._save(items)
                if running:
                    self._start(item)
            except _CORE_ERRORS:
                raise _RequestError(502, "局域网切换失败，无法确认回滚；请检查实例或重新启动。") from None
            raise _RequestError(502, "局域网切换失败，已恢复原配置。") from None
        return {"allow_lan": enabled, "lan_ipv4": self._lan_ipv4(updated), "restarted": running}

    def _delay(self, item, body):
        node = body.get("node")
        if set(body) != {"node"} or not isinstance(node, str):
            raise ValueError()
        config = self._load_managed_config(item)
        if not any(proxy["name"] == node for proxy in config["proxies"]):
            raise ValueError()
        if not self._running(item.id):
            raise _RequestError(409, "请先启动实例再测速。")
        query = urlencode({"url": _DELAY_URL, "timeout": 5000, "expected": 204})
        try:
            result = self._controller(item, config["secret"], "GET", f"/proxies/{quote(node, safe='')}/delay?{query}")
            delay = result.get("delay") if isinstance(result, dict) else None
            if type(delay) is not int or delay <= 0:
                raise ValueError()
        except _CORE_ERRORS:
            raise _RequestError(502, "节点测速失败或超时。") from None
        return {"delay": delay}

    def _set_node(self, item, body):
        group, node = body.get("group"), body.get("node")
        if set(body) != {"group", "node"} or not isinstance(group, str) or not isinstance(node, str):
            raise ValueError()
        config = self._load_managed_config(item)
        selected = next((entry for entry in config.get("proxy-groups", []) if entry["name"] == group), None)
        allowed = ({entry["name"] for entry in config["proxies"]}
                   | {entry["name"] for entry in config.get("proxy-groups", [])} | {"DIRECT", "REJECT"})
        if ((group == "GLOBAL" and node not in allowed)
                or (group != "GLOBAL" and (selected is None or selected["type"] != "select"
                                           or node not in selected["proxies"]))):
            raise ValueError()
        if not self._running(item.id):
            raise _RequestError(409, "请先启动实例再切换节点。")
        path = f"/proxies/{quote(group, safe='')}"
        try:
            current = self._controller(item, config["secret"], "GET", path)
        except _CORE_ERRORS:
            raise _RequestError(502, "实例策略组读取失败，未发送切换请求。") from None
        if (not isinstance(current, dict) or current.get("type") != "Selector"
                or not isinstance(current.get("all"), list) or node not in current["all"]):
            raise ValueError()
        try:
            self._controller(item, config["secret"], "PUT", path, {"name": node})
        except _CORE_ERRORS:
            raise _RequestError(502, "节点切换请求失败，实际选择未确认；请刷新检查，未执行回滚。") from None
        try:
            current = self._controller(item, config["secret"], "GET", path)
            if not isinstance(current, dict) or current.get("now") != node:
                raise ValueError()
        except _CORE_ERRORS:
            raise _RequestError(502, "节点切换未确认，实际选择与请求不一致或无法读取；请刷新检查，未执行回滚。") from None
        failed = False
        try:
            snapshot = self._controller(item, config["secret"], "GET", "/connections")
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get("connections"), list):
                raise ValueError()
            for connection in snapshot["connections"]:
                if not isinstance(connection, dict):
                    continue
                chains, ident = connection.get("chains"), connection.get("id")
                # 仅按目标组的完整链路匹配，不因缺失或异常链路扩大清理范围。
                if (not isinstance(chains, list) or not all(isinstance(name, str) and name for name in chains)
                        or group not in chains or not isinstance(ident, str) or not ident
                        or ident in {".", ".."}):
                    continue
                try:
                    self._controller(item, config["secret"], "DELETE", f"/connections/{quote(ident, safe='')}")
                except _CORE_ERRORS:
                    failed = True
        except _CORE_ERRORS:
            failed = True
        if failed:
            raise _RequestError(502, "节点已切换，但旧连接清理未完成；请重试切换或手动重连，未执行回滚。") from None

    @staticmethod
    def _controller(item, secret, method, path, payload=None):
        client = http.client.HTTPConnection("127.0.0.1", item.controller_port, timeout=4)
        try:
            client.request(method, path, body=None if payload is None else json.dumps(payload),
                           headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"})
            response = client.getresponse()
            if response.status == 204 and (payload is not None or method == "DELETE"):
                return None
            if payload is not None or response.status != 200:
                raise ValueError()
            raw = response.read(MAX_CONTROLLER_BODY + 1)
            if len(raw) > MAX_CONTROLLER_BODY:
                raise ValueError()
            return json.loads(raw)
        finally:
            client.close()

    def _update(self, item, body):
        if set(body) - {"source"} or ("source" in body and not isinstance(body["source"], str)):
            raise ValueError()
        directory = self._instance_dir(item)
        config_path, source_path = directory / "config.yaml", directory / "source.url"
        if "source" in body:
            source = body["source"]
        else:
            try:
                source = _read_private(source_path, MAX_BODY).decode("utf-8")
            except FileNotFoundError:
                raise _RequestError(400, "该实例没有已保存的订阅来源，请重新输入订阅地址。", code="source_required") from None
        _subscription_url(source)
        old = _read_private(config_path, MAX_SUBSCRIPTION)
        current = self._load_managed_config(item, old)
        try:
            config = self._subscription_config(source, item.allow_lan)
            if current.get("authentication"):
                config["authentication"] = current["authentication"]
            config.update(self._network_config(item), secret=current["secret"], mode=current.get("mode", "rule"))
            candidate = self._encode_config(config)
        except _CORE_ERRORS:
            raise _RequestError(400, "新订阅下载或校验失败，未更改实例。") from None

        running = self._running(item.id)
        if running:
            try:
                self._stop_core(item.id)
            except _CORE_ERRORS:
                raise _RequestError(502, "无法停止实例，未写入新配置。") from None
        changed = False
        try:
            _atomic_write(config_path, candidate)
            changed = True
            if running:
                self._start(item)
            if "source" in body:
                _atomic_write(source_path, source.encode("utf-8"))
        except _CORE_ERRORS:
            try:
                if running:
                    self._stop_core(item.id)
                if changed:
                    _atomic_write(config_path, old)
            except _CORE_ERRORS:
                raise _RequestError(502, "订阅更新失败，无法恢复原配置；请检查实例状态。") from None
            if running:
                try:
                    self._start(item)
                except _CORE_ERRORS:
                    raise _RequestError(502, "订阅更新失败，已恢复原配置，但旧实例重启失败。") from None
            message = "订阅更新失败，已恢复原配置并重启旧实例。" if running else "订阅更新失败，原配置已保留。"
            raise _RequestError(502, message) from None
        return {"id": item.id, "restarted": running}

    def _fetch_subscription(self, url):
        proxy = self._settings()["download_proxy"]
        proxies = {"http": proxy, "https": proxy} if proxy else {}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _SubscriptionRedirect())
        request = urllib.request.Request(url, headers={"User-Agent": "clash-verge/v2.4.5"})
        deadline = time.monotonic() + 8
        with opener.open(request, timeout=3) as response:
            raw = bytearray()
            while len(raw) <= MAX_SUBSCRIPTION and not self._stopping and time.monotonic() < deadline:
                chunk = response.read1(min(65536, MAX_SUBSCRIPTION + 1 - len(raw)))
                if not chunk:
                    return bytes(raw)
                raw.extend(chunk)
        raise ValueError()

    @staticmethod
    def _port_free(port, host):
        try:
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                with socket.socket(socket.AF_INET, kind) as sock:
                    if kind == socket.SOCK_STREAM and sys.platform == "linux":
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    elif sys.platform == "win32":
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    sock.bind((host, port))
                    if kind == socket.SOCK_STREAM:
                        sock.listen(1)
            return True
        except OSError:
            return False

    def _allocate(self, used, host):
        for _ in range(64):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((host, 0))
                port = sock.getsockname()[1]
            if port >= 1024 and port not in used and self._port_free(port, host):
                return port
        raise ValueError()

    @staticmethod
    def _encode_config(config):
        encoded = yaml.safe_dump(config, allow_unicode=True, sort_keys=False).encode("utf-8")
        _load_config(encoded)
        return encoded

    def _subscription_config(self, url, lan):
        try:
            _subscription_url(url)
        except ValueError:
            raise _RequestError(400, "订阅地址无效，请使用不含用户名、密码或片段的 HTTP/HTTPS 地址。", code="invalid_source") from None
        try:
            raw = self._fetch_subscription(url)
        except (OSError, ValueError, http.client.HTTPException):
            raise _RequestError(400, "订阅拉取失败，请检查订阅是否可用及下载代理设置。", code="subscription_fetch_failed") from None
        try:
            config = _validate_config(raw)
        except (ValueError, yaml.YAMLError):
            raise _RequestError(400, "订阅 YAML 无效或包含不支持的配置。", code="invalid_config") from None
        if not config.get("rules"):
            group = (config.get("proxy-groups") or config["proxies"])[0]["name"]
            config["rules"] = [f"MATCH,{group}"]
        return config

    def _instance_dir(self, item):
        if not re.fullmatch(r"[0-9a-f]{32}", item.id):
            raise ValueError()
        directory = self.manager.instances_dir / item.id
        if directory.resolve() != directory:
            raise ValueError()
        return directory

    def _create(self, body):
        name, url = body.get("name"), body.get("source")
        lan, port = body.get("allow_lan", False), body.get("proxy_port")
        if (set(body) - {"name", "source", "proxy_port", "allow_lan"} or not isinstance(name, str)
                or not isinstance(url, str) or type(lan) is not bool
                or ("proxy_port" in body and (type(port) is not int or not 1024 <= port <= 65535))):
            raise ValueError()
        name = name.strip()
        if not name or len(name) > 80 or any(not char.isprintable() for char in name):
            raise ValueError()
        items = self.manager.list_instances()
        used = {p for item in items for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
        host = "0.0.0.0" if lan else "127.0.0.1"
        if port is not None and (port in used or not self._port_free(port, host)):
            raise _RequestError(400, "端口已被占用，请更换端口或留空自动分配。", code="port_conflict")
        config = self._subscription_config(url, lan)
        if port is None:
            port = self._allocate(used, host)
        controller = self._allocate(used | {port}, "127.0.0.1")
        # 订阅 URL 不进入通用实例清单。
        item = Instance(uuid.uuid4().hex, name, "url", "", port, controller, allow_lan=lan)
        config.update(self._network_config(item), secret=secrets.token_urlsafe(32))
        encoded = self._encode_config(config)
        directory = self._instance_dir(item)
        directory.mkdir(mode=0o700)
        try:
            _atomic_write(directory / "config.yaml", encoded)
            _atomic_write(directory / "source.url", url.encode("utf-8"))
            self.manager._save([*items, item])
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return item.id

    @staticmethod
    def _network_config(item):
        return {"mixed-port": item.proxy_port, "allow-lan": item.allow_lan,
                 "bind-address": "*" if item.allow_lan else "127.0.0.1",
                 "external-controller": f"127.0.0.1:{item.controller_port}",
                 "find-process-mode": "off",
                 "tun": {"enable": False}, "dns": {"enable": False}, "geo-auto-update": False}

    def _running(self, ident):
        process = self._processes.get(ident)
        if process is None:
            return False
        if process.poll() is None:
            return True
        del self._processes[ident]
        return False

    def _packaged_core(self):
        core = self.appdest / "bin" / "mihomo"
        info = core.lstat()
        if (core.resolve() != core or not stat.S_ISREG(info.st_mode) or not os.access(core, os.X_OK)
                or (sys.platform == "linux" and info.st_mode & 0o022)):
            raise ValueError()
        return core

    @staticmethod
    def _admin_core():
        if sys.platform != "linux":
            raise ValueError()
        for directory in reversed(_ADMIN_CORE.parents):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError()
        info = _ADMIN_CORE.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o6022 or not os.access(_ADMIN_CORE, os.X_OK)):
            raise ValueError()
        with _ADMIN_CORE.open("rb") as stream:
            if not FnosService._is_linux_core(stream.read(20)):
                raise ValueError()
        return _ADMIN_CORE

    @staticmethod
    def _is_linux_core(binary):
        return binary[:6] == b"\x7fELF\x02\x01" and binary[18:20] == b"\x3e\x00"

    def _downloaded_core(self, archive=None):
        if archive is None:
            archive = _read_private(self._core_paths["downloaded"], _MAX_CORE_ARCHIVE)
        if len(archive) > _MAX_CORE_ARCHIVE or hashlib.sha256(archive).hexdigest() != _CORE_ARCHIVE_SHA256:
            raise ValueError()
        with gzip.GzipFile(fileobj=io.BytesIO(archive)) as stream:
            binary = stream.read(_MAX_CORE_BINARY + 1)
        if len(binary) > _MAX_CORE_BINARY or not self._is_linux_core(binary):
            raise ValueError()
        return binary

    def _fetch_core_archive(self, proxy):
        url = _CORE_URL
        deadline = time.monotonic() + 25
        for _ in range(4):
            target = urlsplit(url)
            if (_subscription_url(url) != "https" or target.port not in (None, 443)
                    or (url != _CORE_URL and target.hostname not in {"release-assets.githubusercontent.com",
                                                                    "objects.githubusercontent.com"})):
                raise ValueError()
            if self._stopping or time.monotonic() >= deadline:
                raise TimeoutError()
            if proxy:
                endpoint = urlsplit(proxy)
                client = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=4)
                client.set_tunnel(target.hostname, 443)
            else:
                client = http.client.HTTPSConnection(target.hostname, timeout=4)
            try:
                path = (target.path or "/") + ("?" + target.query if target.query else "")
                client.request("GET", path, headers={"Host": target.hostname, "User-Agent": "Mihomo-Multi-Instance-Manager"})
                with client.getresponse() as response:
                    if response.status in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.getheader("Location") or "")
                        continue
                    if response.status != 200 or (response.length is not None and response.length > _MAX_CORE_ARCHIVE):
                        raise ValueError()
                    raw = bytearray()
                    while not self._stopping and time.monotonic() < deadline:
                        chunk = response.read1(min(65536, _MAX_CORE_ARCHIVE - len(raw) + 1))
                        if not chunk:
                            if response.length not in (None, 0):
                                raise ValueError()
                            return bytes(raw)
                        raw.extend(chunk)
                        if len(raw) > _MAX_CORE_ARCHIVE:
                            raise ValueError()
                    raise TimeoutError()
            finally:
                client.close()
        raise ValueError()

    def _download_core(self):
        proxy = self._settings()["download_proxy"]
        path = self._core_paths["downloaded"]
        try:
            archive = self._fetch_core_archive(proxy)
            self._downloaded_core(archive)
        except (OSError, ValueError, EOFError, http.client.HTTPException):
            raise _RequestError(502, "官方核心下载或校验失败，未替换原核心。") from None
        try:
            _atomic_write(path, archive)
        except OSError:
            raise _RequestError(500, "核心保存失败。") from None
        return {"core_path": str(path), "version": _CORE_VERSION}

    def _spawn_core(self, directory):
        if sys.platform != "linux":
            raise ValueError()
        selection = self._saved_settings()["core"]
        fd = None
        try:
            try:
                if selection == "admin":
                    core = str(self._admin_core())
                elif selection == "downloaded":
                    binary = self._downloaded_core()
            except FileNotFoundError:
                selection = "package"
            if selection == "downloaded":
                import fcntl

                # 让执行绑定已校验字节，不再按路径重新打开核心。
                fd = os.memfd_create("mihomo", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
                with os.fdopen(os.dup(fd), "wb") as stream:
                    stream.write(binary)
                os.fchmod(fd, 0o500)
                fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK
                            | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
                core = str(fd)
            elif selection == "package":
                core = str(self._packaged_core())
            return subprocess.Popen([sys.executable, "-I", "-S", "-c", _CORE_EXEC, str(os.getpid()),
                                     core, "-d", str(directory), "-f", str(directory / "config.yaml")],
                                    cwd=directory, env={"PATH": "/usr/bin:/bin", "HOME": str(directory)},
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    pass_fds=() if fd is None else (fd,), umask=0o077, start_new_session=True)
        finally:
            if fd is not None:
                os.close(fd)

    def _load_managed_config(self, item, raw=None):
        config_path = self._instance_dir(item) / "config.yaml"
        config = _load_config(_read_private(config_path, MAX_SUBSCRIPTION) if raw is None else raw)
        # 旧版配置缺少该字段；仅补充禁止进程探测，不放宽其它网络约束。
        legacy_process_mode = isinstance(config, dict) and "find-process-mode" not in config
        if legacy_process_mode:
            config["find-process-mode"] = "off"
        expected = self._network_config(item)
        if (not isinstance(config, dict)
                or any(type(config.get(k)) is not type(v) or config[k] != v for k, v in expected.items())
                or any(config[k]["enable"] is not False for k in ("tun", "dns"))
                or not isinstance(config.get("secret"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", config["secret"])):
            raise ValueError()
        _validate_fields({k: v for k, v in config.items() if k not in expected and k != "secret"})
        if legacy_process_mode and raw is None:
            _atomic_write(config_path, self._encode_config(config))
        return config

    def _start(self, item):
        if self._running(item.id):
            return
        host = "0.0.0.0" if item.allow_lan else "127.0.0.1"
        if not self._port_free(item.proxy_port, host) or not self._port_free(item.controller_port, "127.0.0.1"):
            raise ValueError()
        config = self._load_managed_config(item)
        directory = self._instance_dir(item)
        proc = None
        try:
            if self._stopping:
                raise ValueError()
            proc = self._spawn_core(directory)
            self._processes[item.id] = proc
            deadline = time.monotonic() + 5
            while not self._stopping and proc.poll() is None and time.monotonic() < deadline:
                if self._ready(item, config["secret"]) and proc.poll() is None:
                    return
                time.sleep(0.05)
            raise ValueError()
        except (ValueError, OSError):
            if proc is not None:
                self._stop_core(item.id)
            logging.getLogger(__name__).warning("实例核心启动失败；已隐藏核心输出。")
            raise

    @staticmethod
    def _ready(item, secret):
        client = http.client.HTTPConnection("127.0.0.1", item.controller_port, timeout=0.2)
        try:
            client.request("GET", "/version", headers={"Authorization": f"Bearer {secret}"})
            if client.getresponse().status == 200:
                with socket.create_connection(("127.0.0.1", item.proxy_port), timeout=0.2):
                    return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            client.close()
        return False

    def _stop_core(self, ident):
        process = self._processes.get(ident)
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        del self._processes[ident]

    def serve_forever(self):
        if sys.platform != "linux" or not hasattr(socket, "SO_PEERCRED"):
            raise RuntimeError("服务需要 Linux Unix socket 凭据支持。")
        import fcntl

        class Server(socketserver.UnixStreamServer):
            timeout = 0.2

            def handle_error(self, request, client_address):
                logging.getLogger(__name__).warning("管理请求处理失败；已隐藏请求细节。")

        fd = os.open(self.manager.data_dir / ".fnos-service.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                stale = self.socket_path.lstat()
            except FileNotFoundError:
                stale = None
            if stale is not None:
                if not stat.S_ISSOCK(stale.st_mode) or stale.st_uid != os.geteuid():
                    raise RuntimeError("管理 socket 路径不安全。")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(0.2)
                    try:
                        probe.connect(str(self.socket_path))
                    except OSError as exc:
                        if exc.errno != errno.ECONNREFUSED or not os.path.samestat(stale, self.socket_path.lstat()):
                            raise
                    else:
                        raise RuntimeError("管理 socket 已占用。")
                self.socket_path.unlink()
            with Server(str(self.socket_path), self._handler_type()) as server:
                owned = self.socket_path.lstat()
                try:
                    os.chmod(self.socket_path, 0o600)
                    while not self._stopping:
                        server.handle_request()
                        for ident in tuple(self._processes):
                            self._running(ident)
                finally:
                    for ident in tuple(self._processes):
                        try:
                            self._stop_core(ident)
                        except (OSError, subprocess.TimeoutExpired):
                            logging.getLogger(__name__).warning("实例核心停止失败。")
                    try:
                        if os.path.samestat(owned, self.socket_path.lstat()):
                            self.socket_path.unlink()
                    except FileNotFoundError:
                        pass

    def stop(self, *_):
        self._stopping = True
