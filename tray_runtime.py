"""系统托盘运行时：把「关闭窗口」与「彻底退出」解耦。

设计目标
--------
- 关闭行为可持久化：``quit`` 彻底退出（停止全部实例）、``minimize`` 隐藏到托盘
  （保留运行中的实例）。
- 托盘菜单只保留两项：``显示窗口``、``退出``。
- 对外只暴露少量稳定方法，内部对 ``manager`` / ``window`` / ``icon`` 一律用私有名，
  避免被 pywebview 的 js_api 属性扫描器递归进入富对象。

与 webview_app 的集成方式（不在本模块导入 webview）::

    manager = InstanceManager()
    bridge = Bridge(manager)
    window = webview.create_window(..., js_api=bridge)

    tray = TrayRuntime(manager, window)
    tray.start()
    window.events.closing += tray.on_closing   # 返回 False 时取消关闭

    webview.start()
    tray.stop()                                 # 窗口循环结束后兜底清理

``on_closing`` 的返回值遵循 pywebview 约定：``True`` 允许关闭，``False`` 取消关闭。
``start()`` 返回托盘是否成功运行；``minimize`` 关闭时若托盘不可用会自动退回退出。

关闭行为映射（存储值 ↔ 前端值）::

    quit     ↔ exit   彻底退出（默认）
    minimize ↔ tray   隐藏到托盘并保持实例运行

``get_close_behavior`` / ``set_close_behavior`` 直接对接前端语义，
``close_action`` / ``set_close_action`` 使用持久化存储值。
"""

from __future__ import annotations

from language_settings import translate as t
from language_settings import resolve_language

import json
import sys
import threading
from pathlib import Path
from typing import Any, Callable

DEFAULT_CLOSE_ACTION = "quit"
CLOSE_ACTIONS = ("quit", "minimize")
SETTINGS_FILENAME = "tray-settings.json"
TRAY_ICON_FILENAME = "tray.png"
APP_ICON_FILENAME = "app.ico"

# 存储值（quit/minimize）与前端语义（exit/tray）的映射。
BEHAVIOR_TO_ACTION = {"exit": "quit", "tray": "minimize"}
ACTION_TO_BEHAVIOR = {"quit": "exit", "minimize": "tray"}


def resource_path(name: str) -> Path:
    """定位打包进程序的静态资源（经 ``sys._MEIPASS``）。

    仅用于图标、HTML 等只读静态资源；持久数据必须走
    ``portable_config`` / ``manager.data_dir``，不能写入 ``_MEIPASS``。
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def build_icon_image(size: int = 256, supersample: int = 4):
    """绘制原创「绿色多出口」图标，返回 RGBA ``PIL.Image``。

    视觉：绿色渐变的圆角方块代表应用本体，白色中心节点向三个方向射出箭头，
    表达「一份管理器、多个独立代理出口」。
    """
    from PIL import Image, ImageDraw

    base = max(size, 64) * max(1, supersample)
    image = Image.new("RGBA", (base, base), (0, 0, 0, 0))

    # 对角渐变背景：从亮绿到深绿。
    top = (34, 197, 94)
    bottom = (4, 120, 87)
    gradient = Image.new("RGBA", (base, base))
    pixels = gradient.load()
    for y in range(base):
        ratio = y / max(1, base - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3)) + (255,)
        for x in range(base):
            pixels[x, y] = color

    mask = Image.new("L", (base, base), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, base - 1, base - 1), radius=int(base * 0.22), fill=255)
    image.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(image)
    center = base / 2
    hub_radius = base * 0.115
    draw.ellipse(
        (center - hub_radius, center - hub_radius,
         center + hub_radius, center + hub_radius),
        fill=(255, 255, 255, 255))

    # 三个出口方向（数学角度，y 轴向上）：上、左下、右下。
    import math

    for angle in (90, 210, 330):
        radians = math.radians(angle)
        direction_x = math.cos(radians)
        direction_y = -math.sin(radians)  # 屏幕坐标 y 向下
        start = base * 0.155
        tip = base * 0.345
        shaft_end = tip - base * 0.045
        line_width = max(2, int(base * 0.038))

        start_point = (center + direction_x * start, center + direction_y * start)
        shaft_point = (center + direction_x * shaft_end, center + direction_y * shaft_end)
        draw.line([start_point, shaft_point], fill=(255, 255, 255, 255), width=line_width)

        # 箭头：垂直于方向的两个底角 + 尖端。
        perpendicular = (-direction_y, direction_x)
        head_half = base * 0.052
        tip_point = (center + direction_x * tip, center + direction_y * tip)
        left_point = (
            shaft_point[0] + perpendicular[0] * head_half,
            shaft_point[1] + perpendicular[1] * head_half,
        )
        right_point = (
            shaft_point[0] - perpendicular[0] * head_half,
            shaft_point[1] - perpendicular[1] * head_half,
        )
        draw.polygon([tip_point, left_point, right_point], fill=(255, 255, 255, 255))

    return image.resize((size, size), Image.LANCZOS)


class TrayRuntime:
    """托盘生命周期与关闭策略；不依赖 webview，可在纯单测中驱动。"""

    def __init__(
        self,
        manager: Any,
        window: Any,
        *,
        settings_path: Path | None = None,
        language: str = "auto",
        icon_path: Path | None = None,
        icon_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._manager = manager
        self._language = resolve_language(language)
        self._window = window
        base = Path(getattr(manager, "data_dir", Path.cwd()))
        self._settings_path = Path(settings_path) if settings_path else base / SETTINGS_FILENAME
        self._icon_path = Path(icon_path) if icon_path else resource_path(
            Path("assets") / TRAY_ICON_FILENAME)
        self._icon_factory = icon_factory
        self._icon: Any = None
        self._icon_started = False
        self._quitting = False
        self._lock = threading.Lock()
        self._close_action = self._load_close_action()

    # ---------- 设置持久化 ----------

    def _load_close_action(self) -> str:
        try:
            payload = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return DEFAULT_CLOSE_ACTION
        action = payload.get("close_action") if isinstance(payload, dict) else None
        return action if action in CLOSE_ACTIONS else DEFAULT_CLOSE_ACTION

    def _save_close_action(self, action: str) -> None:
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._settings_path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"close_action": action}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self._settings_path)

    @property
    def close_action(self) -> str:
        return self._close_action

    def set_close_action(self, action: str) -> str:
        """切换关闭行为并立即落盘；返回归一化后的值。"""
        if action not in CLOSE_ACTIONS:
            raise ValueError(t("关闭行为只能是 quit 或 minimize。", "Close action must be quit or minimize."))
        self._save_close_action(action)
        self._close_action = action
        return action

    def hides_on_close(self) -> bool:
        return self._close_action == "minimize"

    # ---------- 前端语义适配（exit / tray） ----------

    def get_close_behavior(self) -> str:
        """返回前端使用的 ``exit`` / ``tray``。"""
        if sys.platform in ('linux', 'darwin'):
            return "exit"
        return ACTION_TO_BEHAVIOR[self._close_action]

    def set_close_behavior(self, behavior: str) -> str:
        """接收前端 ``exit`` / ``tray``，落盘为 ``quit`` / ``minimize``。"""
        if sys.platform in ('linux', 'darwin') and behavior == "tray":
            raise ValueError(t("当前平台未启用托盘；关闭窗口将停止实例并退出。", "Tray is disabled; closing stops instances and exits."))
        action = BEHAVIOR_TO_ACTION.get(behavior)
        if action is None:
            raise ValueError(t("关闭行为只能是 exit 或 tray。", "Close behavior must be exit or tray."))
        self.set_close_action(action)
        return behavior

    # ---------- pywebview closing 回调 ----------

    def on_closing(self, window: Any = None) -> bool:
        """返回 ``True`` 允许关闭窗口，``False`` 取消并隐藏到托盘。

        pywebview 5.x 会以窗口对象作为位置参数调用 closing 回调，因此保留
        ``window`` 形参；本类始终使用构造时绑定的窗口。
        """
        if self._quitting:
            return True
        if self.hides_on_close() and self._ensure_tray():
            # WinForms 的 closing 在 GUI 线程触发，hide() 内部 Invoke 不能在此同步等待。
            threading.Thread(target=self.hide_window, daemon=True).start()
            return False
        # 未启用托盘或托盘启动失败时退回彻底退出，避免窗口隐藏后无处退出。
        self._shutdown()
        return True

    # ---------- 窗口操作 ----------

    def show_window(self) -> None:
        if sys.platform == 'darwin':
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._window.restore)
            self._window.show()
            return
        if sys.platform == "linux":
            from linux_desktop import gtk_call
            gtk_call(lambda: (self._window.show(), self._window.restore()))
            return
        try:
            self._window.show()
            self._window.restore()
        except Exception:
            pass

    def hide_window(self) -> None:
        try:
            self._window.hide()
        except Exception:
            pass

    # ---------- 托盘菜单回调 ----------

    def _on_show(self, icon: Any = None, item: Any = None) -> None:
        self.show_window()

    def _on_quit(self, icon: Any = None, item: Any = None) -> None:
        self.request_exit()

    def request_exit(self) -> None:
        """停止全部实例、收起托盘并销毁窗口。"""
        with self._lock:
            if self._quitting:
                return
            self._quitting = True
        threading.Thread(target=self._finish_exit, daemon=True).start()

    def quit_app(self) -> None:
        self.request_exit()

    def _finish_exit(self) -> None:
        try:
            self._manager.stop_all()
        except Exception:
            pass
        finally:
            self.stop()
        try:
            self._window.destroy()
        except Exception:
            pass

    def _shutdown(self) -> None:
        with self._lock:
            if self._quitting:
                return
            self._quitting = True
        try:
            self._manager.stop_all()
        except Exception:
            pass
        self.stop()

    # ---------- 托盘生命周期 ----------

    def _create_icon(self) -> Any:
        import pystray

        if self._icon_path.is_file():
            from PIL import Image

            with Image.open(self._icon_path) as source:
                image = source.convert("RGBA")
        else:
            image = build_icon_image(256)
        menu = pystray.Menu(
            pystray.MenuItem("Show window" if self._language == "en" else "显示窗口", self._on_show, default=True),
            pystray.MenuItem("Exit" if self._language == "en" else "退出", self._on_quit),
        )
        title = "Mihomo Multi-Instance Manager"
        return pystray.Icon("mihomo-instance-manager", image, title, menu)

    def _tray_ready(self) -> bool:
        return self._icon is not None and self._icon_started

    def _ensure_tray(self) -> bool:
        """确保托盘图标已运行；返回是否可用于隐藏窗口。"""
        return self._tray_ready() or self.start()

    def start(self) -> bool:
        """在后台线程启动托盘图标；成功返回 ``True``，重复调用无副作用。"""
        if sys.platform in ('linux', 'darwin'):
            return False
        if self._tray_ready():
            return True
        factory = self._icon_factory or self._create_icon
        icon: Any = None
        try:
            icon = factory()
            icon.run_detached()
        except Exception:
            if icon is not None:
                try:
                    icon.stop()
                except Exception:
                    pass
            self._icon = None
            self._icon_started = False
            return False
        self._icon = icon
        self._icon_started = True
        return True

    def stop(self) -> None:
        """收起托盘图标；未启动时安全返回。"""
        icon = self._icon
        self._icon = None
        self._icon_started = False
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
