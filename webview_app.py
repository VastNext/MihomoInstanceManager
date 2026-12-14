"""webview 桥接层：原生窗口 + WebView2 渲染 HTML，js_api 暴露真实后端。

所有 js_api 方法由 pywebview 分派到独立后台线程执行，返回
{"ok": True, "data": ...} 或 {"ok": False, "error": "..."}；
长任务（核心下载）通过 evaluate_js 推送进度事件到 JS，
后台线程不直接改任何 UI 状态。
"""

from __future__ import annotations

import functools
import ipaddress
import json
import re
import socket
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import webview

from instance_manager import Instance, InstanceManager
from mihomo_api import MihomoApi
from tray_runtime import TrayRuntime
from single_instance import SingleInstance
from desktop_platform import open_directory, mac_clipboard
from language_settings import FILENAME as LANGUAGE_SETTINGS_FILENAME, load_language, save_language, resolve_language
from language_settings import _language, translate as t

RESERVED_PORTS = {7890, 9090}
DELAY_URL = "http://www.gstatic.com/generate_204"
LOG_TAIL_BYTES = 256 * 1024
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


def resource_path(name: str) -> Path:
    """兼容 PyInstaller onefile：数据文件解包到 sys._MEIPASS。"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def native_localization(language: str) -> dict[str, str]:
    """本机已安装 pywebview 支持的原生文案键，系统文件浏览器按钮由 Windows 提供。"""
    zh = language == "zh-CN"
    return {
        "global.quitConfirmation": "确定退出应用？" if zh else "Quit the application?",
        "global.ok": "确定" if zh else "OK",
        "global.quit": "退出" if zh else "Quit",
        "global.cancel": "取消" if zh else "Cancel",
        "global.saveFile": "保存文件" if zh else "Save file",
        "windows.fileFilter.allFiles": "所有文件" if zh else "All files",
        "windows.fileFilter.otherFiles": "其他文件类型" if zh else "Other file types",
    }


def sanitize_error(message: str) -> str:
    """错误文案不得携带订阅地址/token，统一隐去其中的 URL。"""
    return _URL_PATTERN.sub(t("<订阅地址已隐去>", "<subscription URL redacted>"), message)


def port_responds(port: int, timeout: float = 1.5) -> bool:
    """探测 127.0.0.1:port 是否仍可建立 TCP 连接（代理端口持续监听核查）。"""
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def lan_ipv4_addresses() -> list[str]:
    """只向界面提供可用于局域网连接的私有 IPv4，不展示环回/公网地址。"""
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(
            socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    return sorted(address for address in addresses
                  if (ipaddress.ip_address(address).is_private
                      and not ipaddress.ip_address(address).is_loopback
                      and not ipaddress.ip_address(address).is_link_local))


def api_method(fn: Callable) -> Callable:
    """把桥接方法统一包装为 {ok, data|error} 结果对象，不向 JS 抛异常。"""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        manager = getattr(self, "_manager", None)
        token = _language.set(resolve_language(load_language(manager.data_dir / LANGUAGE_SETTINGS_FILENAME))) if manager else None
        try:
            return {"ok": True, "data": fn(self, *args, **kwargs)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            if token is not None:
                _language.reset(token)

    return wrapper


def validate_instance_settings(name: str, proxy_port: int, controller_port: int,
                               running: bool, current_ports: tuple[int, int],
                               used_ports: set[int]) -> str:
    """实例设置校验；返回错误文案，空串表示通过。"""
    if not name:
        return t("请输入实例名称。", "Please enter an instance name.")
    if running and (proxy_port, controller_port) != current_ports:
        return t("实例运行中不可修改端口；请先停止实例再调整端口。", "Stop the instance before changing its ports.")
    if not (1 <= proxy_port <= 65535 and 1 <= controller_port <= 65535):
        return t("端口必须是 1–65535 的数字。", "Ports must be numbers from 1 to 65535.")
    if proxy_port == controller_port:
        return t("代理端口与控制端口不能相同。", "Proxy and controller ports must differ.")
    if proxy_port in RESERVED_PORTS or controller_port in RESERVED_PORTS:
        return t("该端口为常见代理保留端口，请换一个。", "This port is reserved for a common proxy. Choose another port.")
    if proxy_port in used_ports or controller_port in used_ports:
        return t("端口已由其他实例使用，请选择不同端口。", "Port already used by another instance. Choose different ports.")
    return ""


def config_ports_match(instances_dir: Path, instance_id: str,
                       proxy_port: int, controller_port: int) -> bool:
    """校验实例配置文件中的监听端口与给定端口是否一致（失败回滚后的自检）。"""
    import yaml

    path = instances_dir / instance_id / "config.yaml"
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return False
    if not isinstance(config, dict):
        return False
    return (config.get("mixed-port") == proxy_port
            and config.get("external-controller") == f"127.0.0.1:{controller_port}")


def copy_to_clipboard(text: str) -> None:
    """调用桌面原生剪贴板，不依赖 Tk。"""
    if sys.platform == 'darwin':
        return mac_clipboard(text)
    if sys.platform == "linux":
        from linux_desktop import clipboard_text
        return clipboard_text(text)
    if sys.platform != "win32":
        raise ValueError(t("复制到剪贴板只支持 Windows。", "Copying to the clipboard is only supported on Windows."))
    import ctypes
    from ctypes import wintypes

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    # 64 位进程上句柄/指针宽 8 字节，必须显式声明原型，否则默认按 32 位截断导致损坏
    user32.OpenClipboard.argtypes = (wintypes.HWND,)
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                      wintypes.HINSTANCE, ctypes.c_void_p)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = (wintypes.HWND,)
    user32.DestroyWindow.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    # EmptyClipboard 在 OpenClipboard(NULL) 后会将 owner 清空，随后的
    # SetClipboardData 按 Win32 契约可能失败；用当前线程的隐藏窗口持有剪贴板。
    owner = user32.CreateWindowExW(0, "STATIC", "MihomoClipboard", 0,
                                  0, 0, 0, 0, None, None, None, None)
    if not owner:
        raise ValueError(t("无法创建剪贴板窗口。", "Could not create the clipboard window."))
    for attempt in range(10):
        if user32.OpenClipboard(owner):
            break
        time.sleep(0.03)
    else:
        user32.DestroyWindow(owner)
        raise ValueError(t("剪贴板暂不可用，请稍后重试。", "Clipboard temporarily unavailable. Try again later."))
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise ValueError(t("剪贴板内存分配失败。", "Could not allocate clipboard memory."))
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise ValueError(t("剪贴板内存锁定失败。", "Could not lock clipboard memory."))
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise ValueError(t("写入剪贴板失败。", "Could not write to the clipboard."))
    finally:
        user32.CloseClipboard()
        user32.DestroyWindow(owner)


def read_clipboard_text() -> str:
    """读取桌面剪贴板文本。"""
    if sys.platform == 'darwin':
        return mac_clipboard()
    if sys.platform == "linux":
        from linux_desktop import clipboard_text
        return clipboard_text()
    if sys.platform != "win32":
        raise ValueError(t("读取剪贴板只支持 Windows。", "Reading the clipboard is only supported on Windows."))
    import ctypes
    from ctypes import wintypes

    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = (wintypes.HWND,)
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = (wintypes.UINT,)
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    for attempt in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        raise ValueError(t("剪贴板暂不可用，请稍后重试。", "Clipboard temporarily unavailable. Try again later."))
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


class Bridge:
    """js_api 暴露给前端的对象；方法均运行在 pywebview 后台线程。"""

    def __init__(self, manager: InstanceManager) -> None:
        self._manager = manager
        self._window: Any = None
        self._tray: TrayRuntime | None = None
        self._last_error: dict[str, str] = {}
        self._updating: set[str] = set()

    # ---------- 事件推送 ----------

    def _emit(self, event: str, **payload: Any) -> None:
        if self._window is None:
            return
        script = json.dumps({"event": event, **payload}, ensure_ascii=False)
        try:
            self._window.evaluate_js(f"window.__onBridgeEvent && window.__onBridgeEvent({script})")
        except Exception:
            pass

    def _core_progress(self, received: int, total: int) -> None:
        self._emit("coreProgress", received=int(received), total=int(total))

    # ---------- 实例管理 ----------

    def _serialize(self, instance) -> dict[str, Any]:
        running = self._manager.is_running(instance.id)
        addresses = lan_ipv4_addresses() if instance.allow_lan else []
        return {
            "id": instance.id,
            "name": instance.name,
            "source_type": instance.source_type,
            "source_label": Path(instance.source).name if instance.source_type == "file" else t("远程订阅", "Remote subscription"),
            "proxy_port": instance.proxy_port,
            "controller_port": instance.controller_port,
            "allow_lan": instance.allow_lan,
            "lan_ipv4": addresses,
            "running": running,
            "error": self._last_error.get(instance.id, ""),
        }

    @api_method
    def list_instances(self) -> list[dict[str, Any]]:
        return [self._serialize(x) for x in self._manager.list_instances()]

    @api_method
    def set_instance_lan(self, instance_id: str, enabled: bool) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError(t("局域网开关必须是布尔值。", "LAN access must be a boolean."))
        instance = self._manager.get(instance_id)
        old = instance.allow_lan
        config_path = self._manager.instances_dir / instance_id / "config.yaml"
        import yaml
        original = config_path.read_bytes()
        config = yaml.safe_load(original) or {}
        config["allow-lan"] = bool(enabled)
        config["bind-address"] = "*" if enabled else "127.0.0.1"
        temp = config_path.with_suffix(".yaml.tmp")
        try:
            temp.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
            temp.replace(config_path)
            if self._manager.is_running(instance_id):
                api = self._api_for(instance_id)
                api.set_lan(bool(enabled))
                actual = api.request("GET", "/configs") or {}
                if actual.get("allow-lan") is not bool(enabled) or actual.get("bind-address") != ("*" if enabled else "127.0.0.1") or not port_responds(instance.proxy_port):
                    raise ValueError(t("Mihomo 未确认局域网监听状态变更。", "Mihomo did not confirm the LAN listening change."))
            self._mutate(instance_id, allow_lan=bool(enabled))
        except Exception:
            config_path.write_bytes(original)
            if self._manager.is_running(instance_id):
                try:
                    self._api_for(instance_id).set_lan(old)
                except Exception:
                    pass
            raise
        addresses = lan_ipv4_addresses()
        return {"allow_lan": bool(enabled), "lan_ipv4": addresses,
                "message": "" if addresses else t("未找到可用的局域网 IPv4 地址。", "No usable LAN IPv4 address found.")}

    @api_method
    def create_instance(self, name: str, source_type: str, source: str,
                        proxy_port: int, controller_port: int) -> dict[str, Any]:
        try:
            instance = self._manager.create(name.strip(), source_type, source.strip(),
                                            int(proxy_port), int(controller_port))
        except Exception as exc:
            raise ValueError(sanitize_error(str(exc))) from exc
        return self._serialize(instance)

    @api_method
    def delete_instance(self, instance_id: str) -> bool:
        if instance_id in self._updating:
            raise ValueError(t("订阅正在更新中，请完成后再删除实例。", "Wait for the subscription update to finish before deleting the instance."))
        self._manager.delete(instance_id)
        self._last_error.pop(instance_id, None)
        return True

    @api_method
    def start_instance(self, instance_id: str) -> dict:
        """启动实例；失败时记录错误供错误提示条与对话框使用。"""
        try:
            core = self._manager.core_path()
            if not core.is_file():
                raise ValueError(t("尚未找到 Mihomo 核心，请先下载或选择核心文件", "Mihomo core not found. Download or select a core file first."))
            self._manager.start(instance_id, core)
        except Exception as exc:
            self._last_error[instance_id] = str(exc)
            raise
        self._last_error.pop(instance_id, None)
        return self._serialize(self._manager.get(instance_id))

    @api_method
    def stop_instance(self, instance_id: str) -> dict[str, Any]:
        self._manager.stop(instance_id)
        self._last_error.pop(instance_id, None)
        return self._serialize(self._manager.get(instance_id))

    @api_method
    def open_folder(self, instance_id: str) -> bool:
        self._manager.open_folder(instance_id)
        return True

    # ---------- 代理策略 ----------

    def _api_for(self, instance_id: str) -> MihomoApi:
        return MihomoApi(self._manager, instance_id)

    @api_method
    def proxies(self, instance_id: str) -> dict[str, Any]:
        api = self._api_for(instance_id)
        mode = api.mode()
        proxies = api.proxies()
        raw_groups: dict[str, dict[str, Any]] = {}
        for name, data in (proxies or {}).items():
            if isinstance(data, dict) and isinstance(data.get("all"), list) and data.get("all"):
                raw_groups[str(name)] = {
                    "name": str(name),
                    "type": str(data.get("type", "")),
                    "now": str(data.get("now", "")),
                    "all": [str(n) for n in data["all"]],
                }
        # 展示顺序对齐 Clash Verge：按订阅配置 proxy-groups 的声明顺序，
        # 配置外的组排在最后（按名称），mihomo 内置 GLOBAL 沉底。
        declaration: list[str] = []
        try:
            import yaml
            config_path = self._manager.instances_dir / instance_id / "config.yaml"
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            if isinstance(config, dict):
                declaration = [str(g.get("name")) for g in config.get("proxy-groups") or []
                               if isinstance(g, dict) and g.get("name")]
        except Exception:
            declaration = []
        rank = {name: index for index, name in enumerate(declaration)}
        groups = sorted(raw_groups.values(),
                        key=lambda g: (rank.get(g["name"], len(declaration)), g["name"]))
        groups.sort(key=lambda g: g["name"] == "GLOBAL")
        return {"mode": mode, "groups": groups}

    @api_method
    def set_mode(self, instance_id: str, mode: str) -> bool:
        self._api_for(instance_id).set_mode(mode)
        return True

    @api_method
    def choose_node(self, instance_id: str, group: str, node: str) -> bool:
        self._api_for(instance_id).choose(group, node)
        return True

    @api_method
    def test_delay(self, instance_id: str, group: str) -> dict[str, int]:
        name = urllib.parse.quote(group, safe="")
        url = urllib.parse.quote(DELAY_URL, safe="")
        result = self._api_for(instance_id).request(
            "GET", f"/group/{name}/delay?timeout=5000&url={url}") or {}
        return {str(k): int(v) for k, v in result.items() if isinstance(v, (int, float))}

    # ---------- 连接 / 规则 / 日志 ----------

    @api_method
    def dynamic(self, instance_id: str) -> dict[str, Any]:
        payload = self._api_for(instance_id).request("GET", "/connections") or {}
        if not isinstance(payload, dict):
            payload = {}
        connections = list(payload.get("connections") or [])
        return {
            "down": int(payload.get("downloadTotal", 0) or 0),
            "up": int(payload.get("uploadTotal", 0) or 0),
            "count": len(connections),
            "list": connections,
        }

    @api_method
    def close_connection(self, instance_id: str, connection_id: str) -> bool:
        self._api_for(instance_id).close_connection(connection_id)
        return True

    @api_method
    def close_all_connections(self, instance_id: str) -> bool:
        self._api_for(instance_id).close_all_connections()
        return True

    @api_method
    def rules(self, instance_id: str) -> list[dict[str, Any]]:
        result = self._api_for(instance_id).request("GET", "/rules") or {}
        return list(result.get("rules", [])) if isinstance(result, dict) else []

    @api_method
    def read_log(self, instance_id: str) -> str:
        path = self._manager.instances_dir / instance_id / "mihomo.log"
        if not path.is_file():
            return ""
        with path.open("rb") as source:
            source.seek(max(0, path.stat().st_size - LOG_TAIL_BYTES))
            return source.read().decode("utf-8", errors="replace")

    # ---------- 订阅 ----------

    @api_method
    def update_subscription(self, instance_id: str) -> dict[str, Any]:
        """更新订阅。

        运行中的实例走「候选校验 + 热加载」路径：先下载解析为独立候选文件，
        mihomo -t 完整校验通过后才替换 config.yaml 并热加载，失败自动回滚，
        绝不因不合法订阅打断已运行的代理。错误文案统一隐去订阅地址。
        """
        if instance_id in self._updating:
            raise ValueError(t("订阅正在更新中。", "Subscription update already in progress."))
        self._updating.add(instance_id)
        try:
            if self._manager.is_running(instance_id):
                return self._update_running(instance_id)
            self._manager.update(instance_id)
            return self._serialize(self._manager.get(instance_id))
        except Exception as exc:
            raise ValueError(sanitize_error(str(exc))) from exc
        finally:
            self._updating.discard(instance_id)

    def _update_running(self, instance_id: str) -> dict[str, Any]:
        core = self._manager.core_path()
        if not core.is_file():
            raise ValueError(t("尚未找到 Mihomo 核心，无法校验新订阅。", "Mihomo core not found. Cannot validate the new subscription."))
        api = self._api_for(instance_id)
        selections = api.group_selections()
        previous = self._manager.get(instance_id)
        instance, candidate = self._manager.prepare_candidate(instance_id)
        config_path = self._manager.instances_dir / instance_id / "config.yaml"
        try:
            self._manager.validate_candidate(instance.id, candidate, core)
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        try:
            backup = self._manager.commit_candidate(instance, candidate)
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        try:
            api.reload_config(config_path)
            self._verify_reload(api, instance)
            api.apply_selections(selections)
        except Exception as exc:
            self._rollback_reload(api, instance, previous, config_path, backup, selections, exc)
        return self._serialize(self._manager.get(instance_id))

    def _verify_reload(self, api: MihomoApi, instance: Instance) -> None:
        """热加载核查：用已提交配置的期望值核对控制器实际运行配置。

        PUT /configs 返回 204 只代表指令受理，不能证明新配置已生效；必须读取
        已提交的 config.yaml，比对 mixed-port / allow-lan / bind-address，并在
        配置声明 mode 时比对 mode。任一项不一致都视为未生效并触发回滚。
        """
        import yaml

        config_path = self._manager.instances_dir / instance.id / "config.yaml"
        try:
            expected = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(t("热加载后无法读取配置文件：{exc}", "Could not read configuration after hot reload: {exc}", exc=exc)) from exc
        if not isinstance(expected, dict):
            raise ValueError(t("热加载后配置文件格式无效。", "Invalid configuration format after hot reload."))
        runtime = api.request("GET", "/configs", timeout=8)
        if not isinstance(runtime, dict):
            raise ValueError(t("热加载后控制器未返回运行配置。", "Controller returned no running configuration after hot reload."))
        mismatches: list[str] = []
        expected_mixed = expected.get("mixed-port", instance.proxy_port)
        if runtime.get("mixed-port") != expected_mixed:
            mismatches.append(t("mixed-port 期望 {expected_mixed}，实际 {actual}", "mixed-port expected {expected_mixed}, got {actual}", expected_mixed=expected_mixed, actual=runtime.get('mixed-port')))
        for key in ("allow-lan", "bind-address", "external-controller"):
            if key in expected and key in runtime and runtime[key] != expected[key]:
                mismatches.append(t("{key} 期望 {wanted}，实际 {actual}", "{key} expected {wanted}, got {actual}", key=key, wanted=expected[key], actual=runtime[key]))
        if "mode" in expected:
            if str(runtime.get("mode", "")).lower() != str(expected["mode"]).lower():
                mismatches.append(t("mode 期望 {wanted}，实际 {actual}", "mode expected {wanted}, got {actual}", wanted=expected['mode'], actual=runtime.get('mode')))
        if mismatches:
            raise ValueError(t("热加载后运行配置未应用新配置：", "Running configuration does not match the new configuration after hot reload: ") + "；".join(mismatches))
        if not port_responds(instance.proxy_port):
            raise ValueError(t("热加载后代理端口不再监听。", "Proxy port is no longer listening after hot reload."))

    def _rollback_reload(self, api: MihomoApi, instance: Instance, previous: Instance,
                         config_path: Path, backup: Path, selections: dict[str, str],
                         exc: Exception) -> None:
        """热加载失败回滚：恢复磁盘配置与清单，尽力回退运行配置并还原节点选择。"""
        detail = str(exc)
        try:
            self._manager.rollback_candidate(previous, backup)
        except Exception as restore_exc:
            raise ValueError(
                t("热加载新配置失败，且恢复旧配置文件失败，请勿关闭实例并手动检查配置目录：{restore_exc}；热加载失败原因：{detail}",
                  "Hot reload failed and the old configuration could not be restored. Do not close the instance; inspect its configuration folder manually: {restore_exc}; hot reload error: {detail}",
                  restore_exc=restore_exc, detail=detail)) from exc
        note = t("进程仍在运行原配置，代理服务未中断。", "The process is still using the original configuration; proxy service was not interrupted.")
        try:
            api.reload_config(config_path)
            api.apply_selections(selections)
            self._verify_reload(api, previous)
        except Exception:
            if port_responds(instance.proxy_port) and self._controller_alive(api):
                note = t("已恢复磁盘配置，进程仍在服务原配置。", "Disk configuration restored; the process is still serving the original configuration.")
            else:
                note = t("代理端口已失去服务，请手动重启该实例。", "The proxy port is no longer serving. Restart this instance manually.")
        raise ValueError(t("热加载新配置失败，已恢复原配置（{note}）：{detail}", "Hot reload failed; original configuration restored ({note}): {detail}", note=note, detail=detail)) from exc

    def _controller_alive(self, api: MihomoApi) -> bool:
        try:
            return isinstance(api.request("GET", "/configs", timeout=4), dict)
        except Exception:
            return False

    @api_method
    def test_node_delay(self, instance_id: str, node: str) -> dict[str, Any]:
        """单节点延迟测试；返回 {status: ok/timeout/error, delay?, message?}。"""
        return self._api_for(instance_id).node_delay(node, DELAY_URL, 5000)

    @api_method
    def get_close_behavior(self) -> str:
        if self._tray is None:
            raise ValueError(t("系统托盘尚未就绪。", "System tray is not ready."))
        return self._tray.get_close_behavior()

    @api_method
    def set_close_behavior(self, behavior: str) -> str:
        if self._tray is None:
            raise ValueError(t("系统托盘尚未就绪。", "System tray is not ready."))
        return self._tray.set_close_behavior(behavior)

    # ---------- 实例设置 ----------

    @api_method
    def get_instance_settings(self, instance_id: str) -> dict[str, Any]:
        instance = self._manager.get(instance_id)
        settings = {"source_type": instance.source_type}
        if instance.source_type == "url":
            settings["source"] = instance.source
        return settings

    @api_method
    def save_settings(self, instance_id: str, name: str, proxy_port: int,
                      controller_port: int, source: str | None = None) -> dict[str, Any]:
        instance = self._manager.get(instance_id)
        name = str(name).strip()
        proxy_port, controller_port = int(proxy_port), int(controller_port)
        others = [x for x in self._manager.list_instances() if x.id != instance_id]
        used = {p for x in others for p in (x.proxy_port, x.controller_port, x.dns_port) if p}
        error = validate_instance_settings(name, proxy_port, controller_port,
                                           self._manager.is_running(instance_id),
                                           (instance.proxy_port, instance.controller_port), used)
        if error:
            raise ValueError(error)
        ports_changed = (proxy_port, controller_port) != (instance.proxy_port, instance.controller_port)
        source_changed = False
        if source is not None:
            if instance.source_type != "url" or not isinstance(source, str):
                raise ValueError(t("仅订阅实例可修改订阅地址。", "Only subscription instances can change the subscription URL."))
            source = source.strip()
            try:
                parsed = urllib.parse.urlsplit(source)
                valid = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not any(c.isspace() or ord(c) < 32 for c in source)
                parsed.port
            except ValueError:
                valid = False
            if not valid:
                raise ValueError(t("请输入有效的 HTTP 或 HTTPS 订阅地址。", "Enter a valid HTTP or HTTPS subscription URL."))
            source_changed = source != instance.source
        if source_changed and ports_changed:
            raise ValueError(t("请分开保存订阅地址与端口，避免修改地址时应用配置。", "Save the subscription URL and ports separately to avoid applying configuration when changing the URL."))
        if ports_changed:
            self._mutate(instance_id, proxy_port=proxy_port, controller_port=controller_port)
            try:
                self._manager.update(instance_id)
            except Exception as exc:
                self._mutate(instance_id, proxy_port=instance.proxy_port,
                             controller_port=instance.controller_port)
                if config_ports_match(self._manager.instances_dir, instance_id,
                                      proxy_port, controller_port):
                    hint = t("配置文件已按新端口写入，清单端口已还原；请重新打开实例设置再保存一次以恢复一致。", "Configuration contains the new ports, but catalog ports were restored. Reopen instance settings and save again to restore consistency.")
                else:
                    hint = t("配置文件未写入，端口设置保持原样。", "Configuration was not written; port settings are unchanged.")
                raise ValueError(t("写入配置失败，端口设置已还原：{exc}（{hint}）", "Could not write configuration; port settings restored: {exc} ({hint})", exc=exc, hint=hint))
        fields = {}
        if name != instance.name:
            fields["name"] = name
        if source_changed:
            fields["source"] = source
        if fields:
            self._mutate(instance_id, **fields)
        return self._serialize(self._manager.get(instance_id))

    def _mutate(self, instance_id: str, **fields: Any) -> None:
        """修改实例清单中的字段并保存（配置文件重写由 manager.update 负责）。"""
        items = self._manager.list_instances()
        for row in items:
            if row.id == instance_id:
                for key, value in fields.items():
                    setattr(row, key, value)
                self._manager._save(items)
                return
        raise ValueError(t("找不到该实例。", "Instance not found."))

    # ---------- 核心管理 ----------

    @api_method
    def core_info(self) -> dict[str, Any]:
        core = self._manager.core_path()
        return {"path": str(core), "name": core.name, "installed": core.is_file()}

    @api_method
    def get_app_settings(self) -> dict[str, str]:
        preference = load_language(self._manager.data_dir / LANGUAGE_SETTINGS_FILENAME)
        return {"download_proxy": self._manager.get_download_proxy(),
                "platform": sys.platform,
                "language": preference,
                "resolved_language": resolve_language(preference)}

    @api_method
    def set_language(self, value: str) -> str:
        return save_language(self._manager.data_dir / LANGUAGE_SETTINGS_FILENAME, value)

    @api_method
    def set_download_proxy(self, value: str) -> str:
        return self._manager.set_download_proxy(value)

    @api_method
    def open_core_folder(self) -> bool:
        folder = self._manager.core_dir
        folder.mkdir(parents=True, exist_ok=True)
        open_directory(folder)
        return True

    @api_method
    def install_core(self) -> dict[str, Any]:
        """下载/更新核心；默认经本机代理，进度通过 coreProgress 事件推送。"""
        path = self._manager.install_latest_core(progress=self._core_progress)
        return {"path": str(path), "name": path.name}

    @api_method
    def choose_core_file(self) -> str:
        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=(() if sys.platform in ('linux', 'darwin') else
                        (t("Windows 程序 (*.exe)", "Windows programs (*.exe)"), t("所有文件 (*.*)", "All files (*.*)"))))
        return result[0] if result else ""

    @api_method
    def save_core_path(self, path: str) -> dict[str, Any]:
        target = self._manager.import_core(Path(path))
        return {"path": str(target), "name": target.name, "installed": True}

    # ---------- 剪贴板 / 文件选择 ----------

    @api_method
    def copy_text(self, text: str) -> bool:
        copy_to_clipboard(text)
        return True

    @api_method
    def choose_yaml_file(self) -> str:
        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=(t("YAML 文件 (*.yaml;*.yml)", "YAML files (*.yaml;*.yml)"), t("所有文件 (*.*)", "All files (*.*)")))
        return result[0] if result else ""


def main() -> None:
    _language.set(resolve_language("auto"))
    guard = SingleInstance()
    if not guard.is_primary:
        try:
            guard.activate()
        finally:
            guard.close()
        return
    try:
        _run_window(guard)
    finally:
        guard.close()


def _run_window(guard: SingleInstance) -> None:
    manager = InstanceManager()
    preference = load_language(manager.data_dir / LANGUAGE_SETTINGS_FILENAME)
    language = resolve_language(preference)
    _language.set(language)
    bridge = Bridge(manager)
    window = webview.create_window(
        "Mihomo Multi-Instance Manager" if language == "en" else "Mihomo 多实例管理器",
        url=resource_path("ui-preview.html").as_uri(),
        js_api=bridge,
        width=1280, height=900, min_size=(1060, 680),
    )
    bridge._window = window
    tray = TrayRuntime(manager, window, language=language)
    bridge._tray = tray
    window.events.closing += tray.on_closing
    try:
        tray.start()
        webview.start(lambda: guard.listen(tray.show_window),
                      gui={'linux': 'gtk', 'darwin': 'cocoa'}.get(sys.platform),
                      localization=native_localization(language),
                      private_mode=False, storage_path=str(manager.data_dir / "webview"))
    finally:
        tray.stop()
        manager.stop_all()


if __name__ == "__main__":
    main()
