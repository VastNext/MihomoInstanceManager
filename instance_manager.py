"""多 Mihomo 实例的配置和进程管理。"""

from __future__ import annotations

from language_settings import translate as t

import json
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile
import urllib.request
from urllib.parse import urlsplit
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from desktop_platform import core_name, core_asset_name, extract_linux_core, validate_linux_core, open_directory

from portable_config import (DEFAULT_DOWNLOAD_PROXY, PROXY_SETTINGS_FILENAME,
                             ensure_writable_dir, load_download_proxy,
                             normalize_proxy_url, resolve_data_dir,
                             save_download_proxy)


APP_NAME = "Mihomo Multi-Instance Manager"
DEFAULT_CORE_NAME = "mihomo.exe"
MAX_CONFIG_BYTES = 10 * 1024 * 1024
DEFAULT_USER_AGENT = "clash-verge/v2.2.3"


def _build_opener(proxy: str | None) -> urllib.request.OpenerDirector:
    """构建带代理的 opener；``proxy`` 为空时显式直连（忽略环境代理）。"""
    proxies = {"http": proxy, "https": proxy} if proxy else {}
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))


def _open_with_proxy(request: urllib.request.Request, *, timeout: float,
                     proxy: str | None):
    """每次请求使用独立 opener，避免 urllib 全局 opener 的跨线程竞态。"""
    return _build_opener(proxy).open(request, timeout=timeout)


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
    allow_lan: bool = False


class InstanceManager:
    def __init__(self, data_dir: Path | None = None, *, core_path: Path | None = None) -> None:
        base = ensure_writable_dir(resolve_data_dir(data_dir))
        self.data_dir = base
        self.instances_dir = base / "instances"
        self.catalog_path = base / "instances.json"
        self.core_path_file = base / "core-path.txt"
        self.core_dir = base / "core"
        # 服务版可指定包内核心，桌面版仍使用原有 Windows 路径。
        self._injected_core_path = core_path.resolve() if core_path is not None else None
        self.proxy_settings_path = base / PROXY_SETTINGS_FILENAME
        self.core_dir.mkdir(parents=True, exist_ok=True)
        self.instances_dir.mkdir(parents=True, exist_ok=True)
        self._download_proxy = load_download_proxy(self.proxy_settings_path)
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._logs: dict[str, Any] = {}

    # ---------- 核心下载代理 ----------

    def get_download_proxy(self) -> str:
        """当前核心/地理数据下载代理；空字符串表示显式直连。"""
        return self._download_proxy or ""

    def set_download_proxy(self, value: str) -> str:
        """校验并持久化下载代理；传空字符串表示显式直连。

        只接受本机 HTTP 代理（localhost / 127.0.0.1）；保存成功后立即生效，
        供后续核心与地理数据下载使用，不会回退到直连或默认代理。
        """
        normalized = normalize_proxy_url(value)
        save_download_proxy(self.proxy_settings_path, normalized)
        self._download_proxy = normalized
        return normalized or ""

    def list_instances(self) -> list[Instance]:
        if not self.catalog_path.exists():
            return []
        try:
            rows = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            return [Instance(**({"user_agent": DEFAULT_USER_AGENT, "dns_port": 0, "allow_lan": False, **row})) for row in rows]
        except (json.JSONDecodeError, TypeError, KeyError) as exc:
            raise ValueError(t("实例清单无法读取：{exc}", "Could not read the instance catalog: {exc}", exc=exc)) from exc

    def _save(self, instances: list[Instance]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temp = self.catalog_path.with_suffix(".tmp")
        temp.write_text(json.dumps([asdict(x) for x in instances], ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.catalog_path)

    @staticmethod
    def _read_config(raw: bytes) -> dict[str, Any]:
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError(t("配置超过 10 MB，拒绝导入。", "Configuration exceeds 10 MB; import refused."))
        try:
            loaded = yaml.safe_load(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ValueError(t("YAML 格式错误：{exc}", "Invalid YAML: {exc}", exc=exc)) from exc

        # 部分服务商返回的是纯节点列表；包装为最小可运行的 Mihomo 配置。
        if isinstance(loaded, list):
            loaded = {"proxies": loaded}
        if not isinstance(loaded, dict):
            raise ValueError(t("文件不是 Mihomo YAML 配置，也不是节点列表。", "The file is neither a Mihomo YAML configuration nor a node list."))
        if loaded.get("listeners"):
            raise ValueError(t("该 YAML 还定义了额外监听端口；第一版只管理 mixed-port。请先移除 listeners 后再导入。", "This YAML defines extra listeners. Only mixed-port is managed. Remove listeners before importing."))
        proxies = loaded.get("proxies", [])
        providers = loaded.get("proxy-providers", {})
        if not proxies and not providers:
            raise ValueError(t("配置中既没有 proxies 节点，也没有 proxy-providers。请使用 Mihomo/Clash 格式订阅。", "Configuration has neither proxies nor proxy-providers. Use a Mihomo/Clash subscription."))
        if not isinstance(proxies, list):
            raise ValueError(t("配置中的 proxies 必须是列表。", "Configuration proxies must be a list."))
        if not loaded.get("proxy-groups"):
            names = [p.get("name") for p in proxies if isinstance(p, dict) and p.get("name")]
            loaded["proxy-groups"] = [{"name": "节点选择", "type": "select", "use": list(providers), "proxies": names}]
        if not loaded.get("rules"):
            group = loaded["proxy-groups"][0].get("name", "节点选择")
            loaded["rules"] = [f"MATCH,{group}"]
        return loaded

    @staticmethod
    def _patched_config(config: dict[str, Any], proxy_port: int, controller_port: int, dns_port: int = 0,
                        allow_lan: bool = False,
                        secret: str | None = None) -> dict[str, Any]:
        config = dict(config)
        for key in ("port", "socks-port", "redir-port", "tproxy-port"):
            config.pop(key, None)
        config["mixed-port"] = proxy_port
        config["allow-lan"] = bool(allow_lan)
        config["bind-address"] = "*" if allow_lan else "127.0.0.1"
        config["external-controller"] = f"127.0.0.1:{controller_port}"
        config["secret"] = secret or secrets.token_urlsafe(24)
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
                raise ValueError(t("配置启用了 DNS 入站，但未分配 DNS 端口。请删除实例后重新添加。", "Configuration enables DNS inbound but has no assigned DNS port. Delete and recreate the instance."))
            dns = dict(dns)
            dns["listen"] = f"127.0.0.1:{dns_port}"
            config["dns"] = dns
        return config

    @staticmethod
    def _fetch_url(url: str, user_agent: str = DEFAULT_USER_AGENT,
                   proxies: tuple[str | None, ...] = (None, DEFAULT_DOWNLOAD_PROXY)) -> bytes:
        """抓取订阅内容：先直连，失败后自动经本机代理（默认 127.0.0.1:7890）重试。"""
        parsed_url = urlsplit(url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise ValueError(t("订阅地址必须是包含有效主机名的 HTTP 或 HTTPS URL。",
                               "Subscription URL must be an HTTP or HTTPS URL with a valid hostname."))
        last_error: Exception | None = None
        for proxy in proxies:
            request = urllib.request.Request(url, headers={"User-Agent": user_agent.strip() or DEFAULT_USER_AGENT, "Accept": "*/*"})
            opener = _build_opener(proxy)
            try:
                with opener.open(request, timeout=30) as response:
                    final_url = urlsplit(response.geturl())
                    if (final_url.scheme not in {"http", "https"} or not final_url.hostname
                            or (parsed_url.scheme == "https" and final_url.scheme != "https")):
                        raise ValueError(t("订阅重定向到了不安全或无效的地址，已拒绝下载。",
                                           "Subscription redirected to an insecure or invalid URL; download refused."))
                    raw = response.read(MAX_CONFIG_BYTES + 1)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                continue
            if len(raw) > MAX_CONFIG_BYTES:
                raise ValueError(t("订阅配置超过 10 MB，拒绝导入。", "Subscription exceeds 10 MB; import refused."))
            if not raw.strip():
                raise ValueError(t("订阅服务器返回了空内容。它可能按 User-Agent 选择订阅格式；请尝试 Clash Verge 或服务商推荐的客户端标识。", "Subscription server returned empty content. It may select the format by User-Agent; try Clash Verge or the client identifier recommended by your provider."))
            return raw
        raise ValueError(t("订阅获取失败（直连与代理均已尝试）：{last_error}", "Subscription fetch failed (direct and proxy attempted): {last_error}", last_error=last_error))

    def _write_config(self, instance: Instance, raw: bytes) -> None:
        config = self._patched_config(self._read_config(raw), instance.proxy_port, instance.controller_port, instance.dns_port, instance.allow_lan)
        directory = self.instances_dir / instance.id
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / "config.yaml"
        if destination.exists():
            self._backup_config(destination)
        text = yaml.safe_dump(config, allow_unicode=True, sort_keys=False, width=120)
        temp = destination.with_suffix(".yaml.tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(destination)

    @staticmethod
    def _backup_config(config_path: Path) -> Path:
        backup = config_path.with_suffix(config_path.suffix + ".bak")
        index = 1
        while backup.exists():
            backup = config_path.with_suffix(config_path.suffix + f".{index}.bak")
            index += 1
        shutil.copy2(config_path, backup)
        return backup

    def create(self, name: str, source_type: str, source: str, proxy_port: int, controller_port: int,
               user_agent: str = DEFAULT_USER_AGENT) -> Instance:
        name = name.strip()
        source = source.strip()
        if not name:
            raise ValueError(t("请填写实例名称。", "Please enter an instance name."))
        if not 1 <= proxy_port <= 65535 or not 1 <= controller_port <= 65535 or proxy_port == controller_port:
            raise ValueError(t("代理端口和控制端口必须是不同的有效端口。", "Proxy and controller ports must be valid and different."))
        instances = self.list_instances()
        ports = {p for item in instances for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
        if proxy_port in ports or controller_port in ports:
            raise ValueError(t("端口已分配给其他实例，请选择不同端口。", "Ports already assigned to another instance. Choose different ports."))
        for port in (proxy_port, controller_port):
            if not self._port_available(port):
                raise ValueError(t("端口 {port} 已被其他程序占用，请选择其他端口。", "Port {port} is occupied by another program. Choose another port.", port=port))
        if source_type == "url":
            raw = self._fetch_url(source, user_agent)
        elif source_type == "file":
            path = Path(source)
            if not path.is_file():
                raise ValueError(t("找不到所选 YAML 文件。", "Selected YAML file not found."))
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ValueError(t("配置超过 10 MB，拒绝导入。", "Configuration exceeds 10 MB; import refused."))
            raw = path.read_bytes()
        else:
            raise ValueError(t("未知的配置来源。", "Unknown configuration source."))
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
                raise ValueError(t("原 YAML 文件不存在。", "Original YAML file no longer exists."))
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ValueError(t("配置超过 10 MB，拒绝更新。", "Configuration exceeds 10 MB; update refused."))
            raw = path.read_bytes()
        source_config = self._read_config(raw)
        dns = source_config.get("dns", {})
        if isinstance(dns, dict) and dns.get("listen") and not instance.dns_port:
            reserved = {p for item in self.list_instances() for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
            instance.dns_port = self._allocate_dns_port(reserved)
        self._write_config(instance, raw)
        self._save([instance if item.id == instance_id else item for item in self.list_instances()])

    def prepare_candidate(self, instance_id: str) -> tuple[Instance, Path]:
        """下载/读取订阅源并生成候选配置文件，不改动当前 config.yaml。

        候选复用当前配置的 controller secret，保证热加载期间控制器鉴权连续；
        若新订阅启用 DNS 入站而实例未分配 DNS 端口，此处完成分配，
        由 commit_candidate 在提交成功时一并写入清单。
        """
        instance = self.get(instance_id)
        if instance.source_type == "url":
            raw = self._fetch_url(instance.source, instance.user_agent)
        else:
            path = Path(instance.source)
            if not path.is_file():
                raise ValueError(t("原 YAML 文件不存在。", "Original YAML file no longer exists."))
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ValueError(t("配置超过 10 MB，拒绝更新。", "Configuration exceeds 10 MB; update refused."))
            raw = path.read_bytes()
        source_config = self._read_config(raw)
        dns_port = instance.dns_port
        dns = source_config.get("dns", {})
        if isinstance(dns, dict) and dns.get("listen") and not dns_port:
            reserved = {p for item in self.list_instances()
                        for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
            dns_port = self._allocate_dns_port(reserved)
        instance.dns_port = dns_port
        current_secret = ""
        try:
            current = yaml.safe_load(
                (self.instances_dir / instance_id / "config.yaml").read_text(encoding="utf-8")) or {}
            if isinstance(current, dict):
                current_secret = str(current.get("secret", ""))
        except (OSError, yaml.YAMLError):
            current_secret = ""
        patched = self._patched_config(source_config, instance.proxy_port,
                                       instance.controller_port, dns_port, instance.allow_lan,
                                       secret=current_secret or None)
        directory = self.instances_dir / instance_id
        directory.mkdir(parents=True, exist_ok=True)
        candidate = directory / "config.candidate.yaml"
        text = yaml.safe_dump(patched, allow_unicode=True, sort_keys=False, width=120)
        temp = candidate.with_suffix(".yaml.tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(candidate)
        return instance, candidate

    def validate_candidate(self, instance_id: str, candidate: Path, core_path: Path) -> None:
        """用 mihomo -t 校验候选配置：-f 指向候选文件，-d 复用实例目录的 geodata。

        不覆盖当前 config.yaml，不绑定任何端口，也不影响正在运行的进程。
        """
        directory = self.instances_dir / instance_id
        try:
            result = subprocess.run(
                [str(core_path), "-t", "-f", str(candidate), "-d", str(directory)], cwd=directory,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(t("候选配置校验超过 30 秒。", "Candidate configuration validation exceeded 30 seconds.")) from exc
        if result.returncode:
            detail = result.stdout.strip()[-1600:] or t("Mihomo 未提供错误详情。", "Mihomo provided no error details.")
            raise ValueError(t("新订阅配置校验失败：\n{detail}", "New subscription validation failed:\n{detail}", detail=detail))

    def commit_candidate(self, instance: Instance, candidate: Path) -> Path:
        """原子替换 config.yaml 并保存清单（含 DNS 端口变更）；返回旧配置备份路径。

        清单保存失败时回退 config.yaml，保证磁盘上仍是旧配置。
        """
        config_path = self.instances_dir / instance.id / "config.yaml"
        backup = self._backup_config(config_path)
        candidate.replace(config_path)
        try:
            self._save([instance if item.id == instance.id else item
                        for item in self.list_instances()])
        except Exception:
            shutil.copy2(backup, config_path)
            raise
        return backup

    def rollback_candidate(self, previous: Instance, backup: Path) -> None:
        """热加载失败时同时恢复 config.yaml 与实例清单（包括 DNS 端口分配）。"""
        shutil.copy2(backup, self.instances_dir / previous.id / "config.yaml")
        self._save([previous if item.id == previous.id else item
                    for item in self.list_instances()])

    def restore_config(self, instance_id: str, backup: Path) -> None:
        """从备份恢复 config.yaml（仅配置文件，不涉及实例清单）。"""
        shutil.copy2(backup, self.instances_dir / instance_id / "config.yaml")

    def get(self, instance_id: str) -> Instance:
        for instance in self.list_instances():
            if instance.id == instance_id:
                return instance
        raise ValueError(t("找不到该实例。", "Instance not found."))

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
        raise ValueError(t("找不到可用的 DNS 监听端口（15353–15553）。", "No available DNS listening port (15353–15553)."))

    def _ensure_geodata(self, instance_id: str) -> None:
        """确保实例目录具备 GEOIP/GEOSITE 规则所需的地理数据文件。

        mihomo 首次校验/启动时会自行下载 geoip.metadb / geosite.dat，
        但其内置下载不走本机代理、直连 GitHub 常超时；这里统一经用户配置的
        下载代理预下载并放入实例目录，已存在且非空的文件跳过。
        """
        sources = {
            "geoip.metadb": "https://github.com/MetaCubeX/meta-rules-dat/releases/download/latest/geoip.metadb",
            "geosite.dat": "https://github.com/MetaCubeX/meta-rules-dat/releases/download/latest/geosite.dat",
        }
        directory = self.instances_dir / instance_id
        directory.mkdir(parents=True, exist_ok=True)
        missing = [name for name, url in sources.items()
                   if not (directory / name).is_file() or (directory / name).stat().st_size == 0]
        if not missing:
            return
        proxy = self._download_proxy
        for name in missing:
            request = urllib.request.Request(
                sources[name], headers={"User-Agent": "MihomoInstanceManager", "Accept": "*/*"})
            target = directory / name
            temp = directory / (name + ".tmp")
            with _open_with_proxy(request, timeout=120, proxy=proxy) as response, temp.open("wb") as out:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > 200_000_000:
                        raise ValueError(t("{name} 下载超过 200 MB 限制。", "{name} download exceeds the 200 MB limit.", name=name))
                    out.write(chunk)
            if temp.stat().st_size == 0:
                temp.unlink(missing_ok=True)
                raise ValueError(t("{name} 下载为空。", "{name} download is empty.", name=name))
            temp.replace(target)

    def start(self, instance_id: str, core_path: Path) -> None:
        if self.is_running(instance_id):
            return
        instance = self.get(instance_id)
        if not core_path.is_file():
            raise ValueError(t("找不到 Mihomo 核心文件。请先下载核心，或选择已有的 Mihomo 可执行文件。", "Mihomo core not found. Download the core or select an existing Mihomo executable."))
        directory = self.instances_dir / instance.id
        config_path = directory / "config.yaml"
        if not config_path.is_file():
            raise ValueError(t("实例配置文件不存在，请重新导入 YAML 或更新订阅。", "Instance configuration not found. Reimport YAML or update the subscription."))
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        rules = config.get("rules", []) if isinstance(config, dict) else []
        if any(isinstance(rule, str) and rule.upper().startswith(("GEOIP,", "GEOSITE,"))
               for rule in rules):
            self._ensure_geodata(instance.id)
        try:
            result = subprocess.run(
                [str(core_path), "-t", "-d", str(directory)], cwd=directory,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(t("Mihomo 配置校验超过 30 秒。", "Mihomo configuration validation exceeded 30 seconds.")) from exc
        if result.returncode:
            detail = result.stdout.strip()[-1600:] or t("Mihomo 未提供错误详情。", "Mihomo provided no error details.")
            raise ValueError(t("Mihomo 配置校验失败：\n{detail}", "Mihomo configuration validation failed:\n{detail}", detail=detail))
        try:
            active_config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ValueError(t("实例配置无法读取：{exc}", "Could not read instance configuration: {exc}", exc=exc)) from exc
        ports_to_check = [(instance.proxy_port, t("代理", "Proxy")), (instance.controller_port, t("控制", "Controller"))]
        dns = active_config.get("dns", {}) if isinstance(active_config, dict) else {}
        if isinstance(dns, dict) and dns.get("listen"):
            ports_to_check.append((instance.dns_port, "DNS"))
        for port, label in ports_to_check:
            if not self._port_available(port):
                raise ValueError(t("{label}端口 {port} 已被占用。请修改端口或关闭占用该端口的程序。", "{label} port {port} is occupied. Change the port or close the program using it.", label=label, port=port))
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
        raise ValueError(t("Mihomo 启动后立即退出：\n{detail}", "Mihomo exited immediately after startup:\n{detail}",
                           detail=detail or t("日志为空。", "The log is empty.")))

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
        # 绿色版搬迁目录后不能继续引用旧电脑/旧 C 盘的绝对路径。
        return self._injected_core_path or self.core_dir / core_name()

    def import_core(self, source: Path) -> Path:
        """将用户选择的核心复制进绿色版数据目录，不保留外部绝对路径。"""
        source = Path(source)
        if not source.is_file() or (sys.platform != "linux" and source.suffix.lower() != ".exe"):
            raise ValueError(t("请选择有效的 Mihomo EXE 核心文件。", "Select a valid Mihomo EXE core file."))
        target = self.core_path()
        if source.resolve() == target.resolve():
            if sys.platform == "linux":
                validate_linux_core(source)
                source.chmod(0o700)
            return target
        if any(self.is_running(item.id) for item in self.list_instances()):
            raise ValueError(t("请先停止当前管理器启动的实例，再更换核心文件。", "Stop instances started by this manager before replacing the core."))
        staged = self.core_dir / "mihomo.import.tmp"
        try:
            shutil.copyfile(source, staged)
            if not staged.stat().st_size:
                raise ValueError(t("核心文件为空，未执行替换。", "Core file is empty; replacement cancelled."))
            if sys.platform == "linux":
                validate_linux_core(staged)
                staged.chmod(0o700)
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
        return target

    @staticmethod
    def _core_opener(proxy: str | None) -> urllib.request.OpenerDirector:
        """构建核心下载用的 opener；``proxy`` 为空时显式直连。"""
        return _build_opener(proxy)

    def install_latest_core(self, progress=None, proxy: str | None = None) -> Path:
        """安全安装当前桌面平台的官方 amd64 核心资产。

        默认使用用户保存的下载代理（初始为 ``DEFAULT_DOWNLOAD_PROXY``）；
        传 ``proxy`` 可临时覆盖，传空字符串表示显式直连。下载严格使用该配置，
        不会在失败后绕过代理直连。校验逻辑（初始 URL 域、重定向白名单、
        资产大小、ZIP 单成员）保持不变。每个请求使用独立 opener，避免
        ``install_opener`` 的全局状态竞态。
        """
        import json
        active_proxy = self._download_proxy if proxy is None else normalize_proxy_url(proxy)
        try:
            api = "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"
            request = urllib.request.Request(api, headers={"Accept": "application/vnd.github+json", "User-Agent": "MihomoInstanceManager"})
            with _open_with_proxy(request, timeout=20, proxy=active_proxy) as response:
                payload = response.read(1_000_000 + 1)
            if len(payload) > 1_000_000:
                raise ValueError(t("GitHub 发布信息超过大小限制。", "GitHub release information exceeds the size limit."))
            release = json.loads(payload)
            version = str(release.get("tag_name", "")).lstrip("v")
            if not re.fullmatch(r"[0-9A-Za-z.+_-]+", version):
                raise ValueError(t("官方发布版本号格式无效。", "Invalid official release version format."))
            # 默认 amd64 构建自 v1.18+ 为 GOAMD64=v3（需 AVX2）；compatible 为 v1 全兼容
            asset_name = core_asset_name(version)
            asset = next((a for a in release.get("assets", []) if a.get("name") == asset_name), None)
            from urllib.parse import urlparse
            asset_url = str(asset.get("browser_download_url", "")) if asset else ""
            parsed = urlparse(asset_url)
            if not asset or parsed.scheme != "https" or parsed.hostname != "github.com" or not parsed.path.startswith("/MetaCubeX/mihomo/releases/download/"):
                raise ValueError(t("官方发布中未找到预期资产 {asset_name}。", "Expected asset {asset_name} not found in the official release.", asset_name=asset_name))
            if int(asset.get("size", 0)) > 150_000_000:
                raise ValueError(t("核心压缩包超过 150 MB 限制。", "Core archive exceeds the 150 MB limit."))
            self.core_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.core_dir) as temp:
                archive = Path(temp) / "download.zip"
                req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "MihomoInstanceManager"})
                with _open_with_proxy(req, timeout=60, proxy=active_proxy) as response, archive.open("wb") as out:
                    final_url = urlparse(response.geturl())
                    if final_url.scheme != "https" or final_url.hostname not in {"github.com", "release-assets.githubusercontent.com"} or (final_url.hostname == "github.com" and not final_url.path.startswith("/MetaCubeX/mihomo/releases/download/")):
                        raise ValueError(t("下载重定向离开了 GitHub 官方 Releases 资产域，已拒绝下载。", "Download redirected outside official GitHub Releases asset domains; refused."))
                    total = 0
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > 150_000_000: raise ValueError(t("核心下载超过 150 MB 限制。", "Core download exceeds the 150 MB limit."))
                        out.write(chunk)
                        if progress: progress(total, int(asset.get("size", 0)))
                expected_size = int(asset.get("size", 0) or 0)
                if expected_size and total != expected_size:
                    raise ValueError(t("下载文件大小与 GitHub 发布资产信息不一致。", "Download size does not match the GitHub release asset information."))
                if sys.platform == "linux":
                    extracted = Path(temp) / "mihomo"
                    with archive.open("rb") as source:
                        extract_linux_core(source, extracted)
                else:
                    with zipfile.ZipFile(archive) as zf:
                        entries = zf.infolist()
                        expected = "mihomo-windows-amd64-compatible.exe"
                        if len(entries) != 1 or entries[0].is_dir() or entries[0].filename != expected or entries[0].file_size <= 0 or entries[0].file_size > 250_000_000:
                            raise ValueError(t("压缩包内容不符合预期，已拒绝安装。", "Unexpected archive contents; installation refused."))
                        extracted = Path(temp) / expected
                        with zf.open(entries[0]) as src, extracted.open("wb") as dst: shutil.copyfileobj(src, dst)
                if not extracted.is_file() or extracted.stat().st_size == 0: raise ValueError(t("解压后的核心文件为空。", "Extracted core file is empty."))
                target = self.core_dir / core_name()
                staged = Path(temp) / (core_name() + ".new")
                shutil.copy2(extracted, staged)
                backup = None
                try:
                    if target.exists():
                        backup = Path(temp) / (core_name() + ".old")
                        target.replace(backup)
                    staged.replace(target)
                    self.save_core_path(target)
                except Exception:
                    target.unlink(missing_ok=True)
                    if backup is not None and backup.exists():
                        backup.replace(target)
                    raise
                finally:
                    staged.unlink(missing_ok=True)
                return target
        except Exception as exc:
            if isinstance(exc, ValueError): raise
            raise ValueError(t("下载或安装 Mihomo 失败：{exc}", "Mihomo download or installation failed: {exc}", exc=exc)) from exc

    def save_core_path(self, path: Path) -> None:
        self.core_path_file.write_text(str(path), encoding="utf-8")

    def open_folder(self, instance_id: str) -> None:
        folder = self.instances_dir / instance_id
        open_directory(folder)
