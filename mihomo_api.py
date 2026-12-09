"""与各独立 Mihomo 控制器通信。"""

from __future__ import annotations

from language_settings import translate as t

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from instance_manager import InstanceManager


class MihomoApi:
    def __init__(self, manager: InstanceManager, instance_id: str) -> None:
        self.manager = manager
        self.instance_id = instance_id
        self.instance = manager.get(instance_id)
        config_path = manager.instances_dir / instance_id / "config.yaml"
        try:
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(t("读取实例控制凭据失败，请重新导入配置。", "Could not read instance controller credentials. Reimport the configuration.")) from exc
        self.secret = str(config.get("secret", ""))
        self.base_url = f"http://127.0.0.1:{self.instance.controller_port}"

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                timeout: float = 6) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(4 * 1024 * 1024 + 1)
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read(2048).decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            message = t("Mihomo API 返回 HTTP {code}。", "Mihomo API returned HTTP {code}.", code=exc.code)
            if detail:
                message += f" {detail[:300]}"
            raise ValueError(message) from None
        except Exception as exc:
            raise ValueError(t("无法连接该实例的 Mihomo API；请确认实例正在运行。", "Could not connect to this instance’s Mihomo API. Check that the instance is running.")) from None
        if len(body) > 4 * 1024 * 1024:
            raise ValueError(t("Mihomo API 响应超过 4 MB。", "Mihomo API response exceeds 4 MB."))
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError(t("Mihomo API 返回了无法解析的数据。", "Mihomo API returned invalid data.")) from None

    def proxies(self) -> dict[str, Any]:
        result = self.request("GET", "/proxies") or {}
        return result.get("proxies", {}) if isinstance(result, dict) else {}

    def choose(self, group: str, node: str) -> None:
        group_path = urllib.parse.quote(group, safe="")
        self.request("PUT", f"/proxies/{group_path}", {"name": node})

    def reload_config(self, config_path: Path) -> None:
        """热加载配置：PUT /configs?force=true。

        204 表示指令受理完成，但 apply 结果仍需另行核查（GET /configs + 端口监听）。
        """
        self.request("PUT", "/configs?force=true", {"path": str(config_path)}, timeout=30)

    def set_lan(self, enabled: bool) -> None:
        self.request("PATCH", "/configs?force=true", {
            "allow-lan": bool(enabled), "bind-address": "*" if enabled else "127.0.0.1"})

    def group_selections(self) -> dict[str, str]:
        """捕获各策略组当前已选节点，热加载后用于恢复原选择。"""
        return {name: str(data.get("now", "")) for name, data in self.proxies().items()
                if isinstance(data, dict) and isinstance(data.get("all"), list) and data.get("all")}

    def apply_selections(self, selections: dict[str, str]) -> None:
        """尽力恢复各组原节点：组或节点已不存在、当前已选中、单组失败均跳过，不中断整体。"""
        groups = self.proxies()
        for group, node in selections.items():
            data = groups.get(group)
            if not isinstance(data, dict) or not isinstance(data.get("all"), list):
                continue
            if node not in data["all"] or data.get("now") == node:
                continue
            try:
                self.choose(group, node)
            except Exception:
                continue

    def node_delay(self, node: str, url: str, timeout_ms: int = 5000) -> dict[str, Any]:
        """单节点延迟测试：GET /proxies/{name}/delay。

        返回 {"status": "ok", "delay": ...}，或独立的 timeout/error 状态与文案；
        不把超时/失败伪报成成功。
        """
        encoded = urllib.parse.quote(node, safe="")
        target = urllib.parse.quote(url, safe="")
        try:
            result = self.request(
                "GET", f"/proxies/{encoded}/delay?timeout={timeout_ms}&url={target}",
                timeout=max(6.0, timeout_ms / 1000 + 3.0))
        except ValueError as exc:
            text = str(exc)
            if "HTTP 504" in text:
                # mihomo 对节点测速超时统一返回 504，正文含具体原因
                detail = text.split("。" if "。" in text else ".", 1)[-1].strip()
                return {"status": "timeout", "message": detail or t("该节点未在时限内返回延迟。", "The node did not return latency within the time limit.")}
            return {"status": "error", "message": text}
        if isinstance(result, dict) and isinstance(result.get("delay"), (int, float)):
            return {"status": "ok", "delay": int(result["delay"])}
        detail = str(result.get("message", "")) if isinstance(result, dict) else ""
        return {"status": "timeout", "message": detail or t("该节点未在时限内返回延迟。", "The node did not return latency within the time limit.")}

    def mode(self) -> str:
        result = self.request("GET", "/configs") or {}
        return str(result.get("mode", "rule")) if isinstance(result, dict) else "rule"

    def set_mode(self, mode: str) -> None:
        if mode not in {"rule", "global", "direct"}:
            raise ValueError(t("未知的代理模式。", "Unknown proxy mode."))
        self.request("PATCH", "/configs?force=true", {"mode": mode})

    def connections(self) -> list[dict[str, Any]]:
        result = self.request("GET", "/connections") or {}
        return result.get("connections", []) if isinstance(result, dict) else []

    def close_connection(self, connection_id: str) -> None:
        encoded = urllib.parse.quote(connection_id, safe="")
        self.request("DELETE", f"/connections/{encoded}")

    def close_all_connections(self) -> None:
        self.request("DELETE", "/connections")
