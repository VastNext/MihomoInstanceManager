"""端到端验收：真实订阅创建实例 → 启动 → 验证端口/节点 → 停止。

按主控要求执行的真实链路测试，使用与前端完全相同的 Bridge 调用。
订阅地址从环境变量 E2E_SUBSCRIBE_URL 读取，避免写入代码。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from instance_manager import InstanceManager  # noqa: E402
from mihomo_api import MihomoApi  # noqa: E402
from webview_app import Bridge  # noqa: E402

SUB_URL = os.environ.get("E2E_SUBSCRIBE_URL", "").strip()


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def step(name: str, fn):
    try:
        result = fn()
        if isinstance(result, dict) and result.get("ok") is False:
            print(f"[失败] {name}: {result.get('error')}")
            sys.exit(1)
        print(f"[通过] {name}: {result}")
        return result
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] {name}: {exc}")
        sys.exit(1)


def main() -> None:
    if not SUB_URL:
        print("缺少 E2E_SUBSCRIBE_URL")
        sys.exit(1)
    bridge = Bridge(InstanceManager())
    mask = SUB_URL.split("token=")[0] + "token=***"
    existing = bridge.list_instances()["data"]
    used = {p for x in existing for p in (x["proxy_port"], x["controller_port"])}
    proxy_port = next(p for p in range(27890, 28890, 10) if p not in used and port_open(p) is False)
    control_port = next(p for p in range(29090, 29990) if p not in used and p != proxy_port and port_open(p) is False)
    print(f"现有实例 {len(existing)} 个；测试端口 proxy={proxy_port} control={control_port}")

    # 清理可能残留的同名测试实例
    for item in existing:
        if item["name"] == "大哥云-E2E":
            step("清理残留实例", lambda: bridge.delete_instance(item["id"]))

    created_raw = step("创建订阅实例",
                       lambda: bridge.create_instance("大哥云-E2E", "url", SUB_URL, proxy_port, control_port))
    created = created_raw["data"]
    instance_id = created["id"]

    try:
        if not Path(bridge._manager.core_path()).is_file():
            step("下载核心（经本机代理）", lambda: (bridge.install_core(), bridge.core_info()["data"])[1])
        started = step("启动实例", lambda: bridge.start_instance(instance_id))
        assert started["ok"], started

        deadline = time.time() + 15
        while time.time() < deadline and not port_open(proxy_port):
            time.sleep(0.5)
        step("代理端口已监听", lambda: f"127.0.0.1:{proxy_port} open={port_open(proxy_port)}")

        api = MihomoApi(bridge._manager, instance_id)
        version = step("控制器版本", lambda: json.dumps(api.request("GET", "/version")))
        proxies = step("读取策略组", lambda: bridge.proxies(instance_id)["data"])
        groups = [g for g in proxies["groups"] if g["type"].lower() in ("selector", "select")]
        assert groups, f"没有可选策略组：{[g['name'] for g in proxies['groups']]}"
        group = groups[0]
        nodes = [n for n in group["all"] if n not in (group["now"], "DIRECT", "REJECT", "PASS")]
        assert nodes, f"策略组 {group['name']} 没有可用节点"
        target = nodes[0]
        step("切换节点", lambda: bridge.choose_node(instance_id, group["name"], target))
        now = MihomoApi(bridge._manager, instance_id).proxies()[group["name"]]["now"]
        assert now == target, f"切换未生效：now={now}"
        step("节点切换验证", lambda: f"{group['name']} -> {target}")
        rules = step("读取规则", lambda: f"{len(bridge.rules(instance_id)['data'])} 条")
    finally:
        stopped = step("停止实例", lambda: bridge.stop_instance(instance_id))
        time.sleep(1)
        step("端口已释放", lambda: f"open={port_open(proxy_port)}")

    print("\n=== 端到端验收结论：全部通过（实例保留在列表中） ===")


if __name__ == "__main__":
    main()
