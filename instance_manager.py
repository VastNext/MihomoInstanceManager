"""多 Mihomo 实例的配置和进程管理。"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml


APP_NAME = "Mihomo 实例管理器"
DEFAULT_CORE = Path(r"D:\Software\Clash Verge\verge-mihomo.exe")
MAX_CONFIG_BYTES = 10 * 1024 * 1024
DEFAULT_USER_AGENT = "clash-verge/v2.2.3"


@dataclass
class Instance:
    id: str
    name: str
    source_type: str
    source: str
    proxy_port: int
    controller_port: int
    user_agent: str = DEFAULT_USER_AGENT
    dns_port: int = 0


class InstanceManager:
    def __init__(self, data_dir: Path | None = None) -> None:
        base = data_dir or Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "MihomoInstanceManager"
        self.data_dir = base
        self.instances_dir = base / "instances"
        self.catalog_path = base / "instances.json"
        self.core_path_file = base / "core-path.txt"
        self.instances_dir.mkdir(parents=True, exist_ok=True)
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._logs: dict[str, Any] = {}

    def list_instances(self) -> list[Instance]:
        if not self.catalog_path.exists():
            return []
        try:
            rows = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            return [Instance(**({"user_agent": DEFAULT_USER_AGENT, "dns_port": 0, **row})) for row in rows]
        except (json.JSONDecodeError, TypeError, KeyError) as exc:
            raise ValueError(f"实例清单无法读取：{exc}") from exc

    def _save(self, instances: list[Instance]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp = self.catalog_path.with_suffix(".tmp")
        temp.write_text(json.dumps([asdict(x) for x in instances], ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.catalog_path)

    @staticmethod
    def _read_config(raw: bytes) -> dict[str, Any]:
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError("配置超过 10 MB，拒绝导入。")
        try:
            loaded = yaml.safe_load(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ValueError(f"YAML 格式错误：{exc}") from exc

        # 部分服务商返回的是纯节点列表；包装为最小可运行的 Mihomo 配置。
        if isinstance(loaded, list):
            loaded = {"proxies": loaded}
        if not isinstance(loaded, dict):
            raise ValueError("文件不是 Mihomo YAML 配置，也不是节点列表。")
        if loaded.get("listeners"):
            raise ValueError("该 YAML 还定义了额外监听端口；第一版只管理 mixed-port。请先移除 listeners 后再导入。")
        proxies = loaded.get("proxies", [])
        providers = loaded.get("proxy-providers", {})
        if not proxies and not providers:
            raise ValueError("配置中既没有 proxies 节点，也没有 proxy-providers。请使用 Mihomo/Clash 格式订阅。")
        if not isinstance(proxies, list):
            raise ValueError("配置中的 proxies 必须是列表。")
        if not loaded.get("proxy-groups"):
            names = [p.get("name") for p in proxies if isinstance(p, dict) and p.get("name")]
            loaded["proxy-groups"] = [{"name": "节点选择", "type": "select", "use": list(providers), "proxies": names}]
        if not loaded.get("rules"):
            group = loaded["proxy-groups"][0].get("name", "节点选择")
            loaded["rules"] = [f"MATCH,{group}"]
        return loaded

    @staticmethod
    def _patched_config(config: dict[str, Any], proxy_port: int, controller_port: int, dns_port: int = 0) -> dict[str, Any]:
        config = dict(config)
        for key in ("port", "socks-port", "redir-port", "tproxy-port"):
            config.pop(key, None)
        config["mixed-port"] = proxy_port
        config["allow-lan"] = False
        config["bind-address"] = "127.0.0.1"
        config["external-controller"] = f"127.0.0.1:{controller_port}"
        config["secret"] = secrets.token_urlsafe(24)
        config.pop("external-controller-tls", None)
        config.pop("external-controller-unix", None)
        config.pop("external-controller-pipe", None)
        tun = config.get("tun")
        if isinstance(tun, dict):
            tun = dict(tun)
            tun["enable"] = False
            config["tun"] = tun
        dns = config.get("dns")
        if isinstance(dns, dict) and dns.get("listen"):
            if not dns_port:
                raise ValueError("配置启用了 DNS 入站，但未分配 DNS 端口。请删除实例后重新添加。")
            dns = dict(dns)
            dns["listen"] = f"127.0.0.1:{dns_port}"
            config["dns"] = dns
        return config

    @staticmethod
    def _fetch_url(url: str, user_agent: str = DEFAULT_USER_AGENT) -> bytes:
        if not url.lower().startswith("https://"):
            raise ValueError("订阅地址必须使用 HTTPS。")
        request = urllib.request.Request(url, headers={"User-Agent": user_agent.strip() or DEFAULT_USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if not response.geturl().lower().startswith("https://"):
                    raise ValueError("订阅重定向到了非 HTTPS 地址，已拒绝下载。")
                raw = response.read(MAX_CONFIG_BYTES + 1)
        except Exception as exc:
            raise ValueError(f"订阅获取失败：{exc}") from exc
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError("订阅配置超过 10 MB，拒绝导入。")
        if not raw.strip():
            raise ValueError("订阅服务器返回了空内容。它可能按 User-Agent 选择订阅格式；请尝试 Clash Verge 或服务商推荐的客户端标识。")
        return raw

    def _write_config(self, instance: Instance, raw: bytes) -> None:
        config = self._patched_config(self._read_config(raw), instance.proxy_port, instance.controller_port, instance.dns_port)
        directory = self.instances_dir / instance.id
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / "config.yaml"
        if destination.exists():
            shutil.copy2(destination, directory / "config.yaml.bak")
        text = yaml.safe_dump(config, allow_unicode=True, sort_keys=False, width=120)
        temp = destination.with_suffix(".yaml.tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(destination)

    def create(self, name: str, source_type: str, source: str, proxy_port: int, controller_port: int,
               user_agent: str = DEFAULT_USER_AGENT) -> Instance:
        name = name.strip()
        source = source.strip()
        if not name:
            raise ValueError("请填写实例名称。")
        if not 1 <= proxy_port <= 65535 or not 1 <= controller_port <= 65535 or proxy_port == controller_port:
            raise ValueError("代理端口和控制端口必须是不同的有效端口。")
        instances = self.list_instances()
        ports = {p for item in instances for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
        if proxy_port in ports or controller_port in ports:
            raise ValueError("端口已分配给其他实例，请选择不同端口。")
        if source_type == "url":
            raw = self._fetch_url(source, user_agent)
        elif source_type == "file":
            path = Path(source)
            if not path.is_file():
                raise ValueError("找不到所选 YAML 文件。")
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ValueError("配置超过 10 MB，拒绝导入。")
            raw = path.read_bytes()
        else:
            raise ValueError("未知的配置来源。")
        dns_port = self._allocate_dns_port(ports | {proxy_port, controller_port})
        instance = Instance(uuid.uuid4().hex, name, source_type, source, proxy_port, controller_port,
                            user_agent.strip() or DEFAULT_USER_AGENT, dns_port)
        self._write_config(instance, raw)
        instances.append(instance)
        self._save(instances)
        return instance

    def update(self, instance_id: str) -> None:
        instance = self.get(instance_id)
        if instance.source_type == "url":
            raw = self._fetch_url(instance.source, instance.user_agent)
        else:
            path = Path(instance.source)
            if not path.is_file():
                raise ValueError("原 YAML 文件不存在。")
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ValueError("配置超过 10 MB，拒绝更新。")
            raw = path.read_bytes()
        source_config = self._read_config(raw)
        dns = source_config.get("dns", {})
        if isinstance(dns, dict) and dns.get("listen") and not instance.dns_port:
            reserved = {p for item in self.list_instances() for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
            instance.dns_port = self._allocate_dns_port(reserved)
        self._write_config(instance, raw)
        self._save([instance if item.id == instance_id else item for item in self.list_instances()])

    def get(self, instance_id: str) -> Instance:
        for instance in self.list_instances():
            if instance.id == instance_id:
                return instance
        raise ValueError("找不到该实例。")

    def delete(self, instance_id: str) -> None:
        self.stop(instance_id)
        instances = [x for x in self.list_instances() if x.id != instance_id]
        self._save(instances)
        shutil.rmtree(self.instances_dir / instance_id, ignore_errors=True)

    def is_running(self, instance_id: str) -> bool:
        process = self._processes.get(instance_id)
        return process is not None and process.poll() is None

    @staticmethod
    def _port_available(port: int) -> bool:
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            with socket.socket(socket.AF_INET, kind) as sock:
                try:
                    sock.bind(("127.0.0.1", port))
                except OSError:
                    return False
        return True

    def _allocate_dns_port(self, reserved: set[int]) -> int:
        for port in range(15353, 15554):
            if port not in reserved and self._port_available(port):
                return port
        raise ValueError("找不到可用的 DNS 监听端口（15353–15553）。")

    def start(self, instance_id: str, core_path: Path) -> None:
        if self.is_running(instance_id):
            return
        instance = self.get(instance_id)
        if not core_path.is_file():
            raise ValueError("找不到 Mihomo 核心文件。请在顶部选择 verge-mihomo.exe。")
        directory = self.instances_dir / instance.id
        config_path = directory / "config.yaml"
        if not config_path.is_file():
            raise ValueError("实例配置文件不存在，请重新导入 YAML 或更新订阅。")
        try:
            result = subprocess.run(
                [str(core_path), "-t", "-d", str(directory)], cwd=directory,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Mihomo 配置校验超过 30 秒。") from exc
        if result.returncode:
            detail = result.stdout.strip()[-1600:] or "Mihomo 未提供错误详情。"
            raise ValueError(f"Mihomo 配置校验失败：\n{detail}")
        try:
            active_config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"实例配置无法读取：{exc}") from exc
        ports_to_check = [(instance.proxy_port, "代理"), (instance.controller_port, "控制")]
        dns = active_config.get("dns", {}) if isinstance(active_config, dict) else {}
        if isinstance(dns, dict) and dns.get("listen"):
            ports_to_check.append((instance.dns_port, "DNS"))
        for port, label in ports_to_check:
            if not self._port_available(port):
                raise ValueError(f"{label}端口 {port} 已被占用。请修改端口或关闭占用该端口的程序。")
        log = (directory / "mihomo.log").open("ab")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(
                [str(core_path), "-d", str(directory)], cwd=directory,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        except OSError:
            log.close()
            raise
        self._processes[instance_id] = process
        self._logs[instance_id] = log
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            return
        log.flush()
        log.close()
        self._logs.pop(instance_id, None)
        self._processes.pop(instance_id, None)
        detail = (directory / "mihomo.log").read_text(encoding="utf-8", errors="replace")[-1600:]
        raise ValueError(f"Mihomo 启动后立即退出：\n{detail or '日志为空。'}")

    def stop(self, instance_id: str) -> None:
        process = self._processes.pop(instance_id, None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        log = self._logs.pop(instance_id, None)
        if log is not None:
            log.close()

    def stop_all(self) -> None:
        for instance_id in list(self._processes):
            self.stop(instance_id)

    def core_path(self) -> Path:
        if self.core_path_file.exists():
            saved = Path(self.core_path_file.read_text(encoding="utf-8").strip())
            if saved.is_file():
                return saved
        if DEFAULT_CORE.is_file():
            return DEFAULT_CORE
        return Path(sys.executable).parent / "verge-mihomo.exe"

    def save_core_path(self, path: Path) -> None:
        self.core_path_file.write_text(str(path), encoding="utf-8")

    def open_folder(self, instance_id: str) -> None:
        folder = self.instances_dir / instance_id
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", str(folder)])
        else:
            raise ValueError("打开实例文件夹只支持 Windows。")
