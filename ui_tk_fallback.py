"""Mihomo 实例管理器桌面应用。

界面布局与视觉对齐 ui-preview.html 交互原型：
左侧实例列表与新建入口，右侧实例标题与状态、三列状态摘要、
代理 / 连接 / 规则 / 日志标签页、底部状态条。
所有数据来自 InstanceManager 与 MihomoApi 的真实接口；
接口没有提供的数据（实时速率、订阅额度、到期时间等）明确显示"未提供"，不作模拟。
"""

from __future__ import annotations

import re
import threading
import tkinter as tk
import urllib.parse
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import yaml

from instance_manager import DEFAULT_USER_AGENT, InstanceManager
from mihomo_api import MihomoApi

# ---- 视觉常量：对应 ui-preview.html 的 :root CSS 变量 ----
BG = "#FBFBFA"            # --bg
PANEL = "#FFFFFF"         # --panel
SIDE = "#F3F4F2"          # --side
INK = "#252B29"           # --ink
MUTED = "#727B76"         # --muted
LINE = "#E3E7E3"          # --line
ACCENT = "#237459"        # --accent
ACCENT_HOVER = "#195D45"  # .primary:hover
SOFT = "#E9F3ED"          # --soft
GREEN_DOT = "#29815C"     # .dot.on
RED = "#B54437"           # --red
GRAY_DOT = "#9AA09C"      # .dot 默认灰
NOTICE_BG = "#FFF5EE"     # .notice
NOTICE_BORDER = "#EDC7B3"
NOTICE_TEXT = "#914C30"
BADGE_BG = "#F1EEE4"      # topbar 徽章
BADGE_BORDER = "#E7DFC9"
BADGE_TEXT = "#776741"
AMBER = "#9B6B24"         # .latency.bad
LOG_BG = "#202824"        # .log
LOG_FG = "#C9D9D0"
TOAST_BG = "#25372D"
TOAST_ERROR_BG = "#4A2A22"
NODE_SELECTED_BG = "#F4FAF6"
GROUP_ACTIVE_BORDER = "#BCD7C8"
REGION_SELECTED_BORDER = "#C5DECF"
RESERVED_PORTS = {7890, 9090}

TAB_KEYS = ("代理", "连接", "规则", "日志")
MODE_LABELS = {"rule": "规则", "global": "全局", "direct": "直连"}
MODE_KEYS = {label: key for key, label in MODE_LABELS.items()}
DELAY_URL = "http://www.gstatic.com/generate_204"


def font(size_px: int, weight: str = "normal", mono: bool = False) -> ctk.CTkFont:
    """把原型 CSS 的 px 字号近似换算成 tkinter 的 pt 字号。"""
    family = "Consolas" if mono else "Segoe UI"
    return ctk.CTkFont(family, max(8, round(size_px * 0.75)), weight=weight)


def fmt_bytes(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if number < 1024 or unit == "TB":
            return f"{number:.1f} {unit}"
        number /= 1024


def state_name(running: bool, errored: bool) -> str:
    return "运行中" if running else ("启动失败" if errored else "已停止")


def dot_color(running: bool, errored: bool) -> str:
    return GREEN_DOT if running else (RED if errored else GRAY_DOT)


class ManagerApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("light")
        self.manager = InstanceManager()
        self.core_path = self.manager.core_path()
        self.instances: list = []
        self.selected_id: str | None = None
        self._tab = "代理"
        self._api: MihomoApi | None = None
        self._api_for: str | None = None
        self._last_error: dict[str, str] = {}
        self._busy: set[str] = set()      # 正在启动 / 停止的实例
        self._updating: set[str] = set()  # 正在更新订阅的实例
        self._gen = 0                     # 动态数据拉取代数，用于丢弃过期响应
        self._proxy_data: dict | None = None
        self._proxy_fetching = False
        self._proxy_gen = 0
        self._group = ""
        self._query = ""
        self._sort_lat = False
        self._latency: dict[str, int] = {}
        self._latency_busy = False
        self._rules: object | None = None
        self._rules_gen = 0
        self._dyn = {"down": 0, "up": 0, "count": 0, "list": []}
        self._dyn_signature = ("init",)
        self._conn_signature = ("init",)
        self._summary_refs: dict = {}
        self._view_host: ctk.CTkFrame | None = None
        self._tabs_bar: ctk.CTkFrame | None = None
        self._toast_label: ctk.CTkLabel | None = None
        self._toast_after = None
        self.title("Mihomo 实例管理器")
        self.geometry("1280x900")
        self.minsize(1060, 680)
        self.configure(fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_shell()
        self.refresh_instances()
        self._render_sidebar_list()
        self._render_instances()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(3000, self._tick)

    # ---------- 通用小部件 ----------

    def _button(self, parent, text, command, kind="secondary", width=None, height=None,
                font_size=14, **kwargs):
        styles = {
            "primary": (ACCENT, PANEL, ACCENT_HOVER, ACCENT, 0),
            "secondary": (PANEL, INK, SIDE, LINE, 1),
            "ghost": ("transparent", MUTED, SIDE, LINE, 0),
            "dashed": ("transparent", INK, SIDE, LINE, 1),
            "danger": ("transparent", RED, NOTICE_BG, LINE, 1),
        }
        fg, text_color, hover, border, border_width = styles[kind]
        return ctk.CTkButton(parent, text=text, command=command,
                             width=width or 0, height=height or 0,
                             fg_color=fg, text_color=text_color, hover_color=hover,
                             border_width=border_width, border_color=border,
                             corner_radius=7, font=font(font_size), **kwargs)

    def _label(self, parent, text, size=14, color=INK, weight="normal", mono=False, **kwargs):
        return ctk.CTkLabel(parent, text=text, text_color=color,
                            font=font(size, weight, mono), **kwargs)

    def _dot(self, parent, color):
        return ctk.CTkLabel(parent, text="●", text_color=color,
                            font=ctk.CTkFont("Segoe UI", 8), width=14)

    def _pill(self, parent, text):
        # CTkLabel 不支持边框，用浅灰底色近似原型的描边 pill
        return ctk.CTkLabel(parent, text=text, fg_color="#EBEEE9", text_color=MUTED,
                            corner_radius=5, font=font(11), padx=8, height=22)

    def _hairline(self, parent, horizontal=True):
        # CTkFrame 默认请求 200x200；显式 height=1 再靠 sticky 拉伸，避免撑高布局行
        kwargs = {"height": 1} if horizontal else {"width": 1, "height": 1}
        return ctk.CTkFrame(parent, fg_color=LINE, corner_radius=0, **kwargs)

    def _bind_tree(self, widget, callback):
        widget.bind("<Button-1>", callback)
        for child in widget.winfo_children():
            self._bind_tree(child, callback)

    def _toast(self, text, error=False):
        if self._toast_label is not None and self._toast_label.winfo_exists():
            self._toast_label.destroy()
        if self._toast_after is not None:
            try:
                self.after_cancel(self._toast_after)
            except Exception:
                pass
        label = ctk.CTkLabel(self, text=text, fg_color=TOAST_ERROR_BG if error else TOAST_BG,
                             text_color=PANEL, corner_radius=8, font=font(12),
                             padx=20, pady=11)
        label.place(relx=0.5, rely=1.0, anchor="s", y=-40)
        self._toast_label = label
        self._toast_after = self.after(3000, label.destroy)

    def _copy(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self._toast(f"已复制：{text}")

    # ---------- 左侧栏 ----------

    def _build_sidebar(self):
        bar = ctk.CTkFrame(self, width=244, fg_color=SIDE, corner_radius=0)
        bar.grid(row=0, column=0, sticky="nsew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_rowconfigure(2, weight=1)
        self.sidebar = bar
        # 右侧 1px 分隔线（对应原型 .sidebar border-right）
        self._hairline(self, horizontal=False).grid(row=0, column=0, sticky="nsw")

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w", padx=26, pady=(20, 0))
        ctk.CTkLabel(brand, text="≋", width=32, height=32, corner_radius=9,
                     fg_color=INK, text_color=PANEL,
                     font=ctk.CTkFont("Segoe UI", 15)).pack(side="left")
        ctk.CTkLabel(brand, text="Mihomo", text_color=INK,
                     font=ctk.CTkFont("Segoe UI", 13, weight="bold")).pack(side="left", padx=(10, 7))
        self._pill(brand, "多实例").pack(side="left")

        ctk.CTkLabel(bar, text="工作空间 / 实例", text_color=MUTED, anchor="w",
                     font=ctk.CTkFont("Segoe UI", 8)).grid(row=1, column=0, sticky="ew",
                                                           padx=28, pady=(18, 8))

        self.instance_list = ctk.CTkScrollableFrame(
            bar, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        self.instance_list.grid(row=2, column=0, sticky="nsew", padx=16)
        self.instance_list.grid_columnconfigure(0, weight=1)

        self.add_button = self._button(bar, "＋ 新建实例", self._open_create,
                                       kind="dashed", height=34)
        self.add_button.grid(row=3, column=0, sticky="ew", padx=16, pady=(7, 0))

        bottom = ctk.CTkFrame(bar, fg_color="transparent")
        bottom.grid(row=4, column=0, sticky="ew", padx=26, pady=(12, 14))
        bottom.grid_columnconfigure(0, weight=1)
        count_row = ctk.CTkFrame(bottom, fg_color="transparent")
        count_row.grid(row=0, column=0, sticky="w")
        self._dot(count_row, GREEN_DOT).pack(side="left")
        self.side_count = self._label(count_row, "0 个运行中 / 0 个实例", size=12, color=MUTED)
        self.side_count.pack(side="left")
        self._label(bottom, "一个实例，一个独立出口。\n让应用使用各自的代理端口。",
                    size=12, color=MUTED, justify="left").grid(row=1, column=0, sticky="w", pady=(10, 10))
        self._hairline(bottom).grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self._label(bottom, "本机环境", size=11, color=MUTED).grid(row=3, column=0, sticky="w")
        self._label(bottom, "Windows · Mihomo", size=12, mono=True).grid(row=4, column=0, sticky="w", pady=(3, 0))
        self._label(bottom, "系统代理与 TUN 均不接管", size=11, color=MUTED).grid(row=5, column=0, sticky="w", pady=(2, 10))
        self._hairline(bottom).grid(row=6, column=0, sticky="ew", pady=(0, 9))

        # 真实功能入口：核心下载 / 更换（原型没有此区域，任务要求下载核心入口可达）
        core = ctk.CTkFrame(bottom, fg_color="transparent")
        core.grid(row=7, column=0, sticky="ew")
        core.grid_columnconfigure(0, weight=1)
        self._label(core, "MIHOMO 核心", size=11, color=MUTED).grid(row=0, column=0, sticky="w")
        self.core_name_label = self._label(core, self.core_path.name, size=12, mono=True)
        self.core_name_label.grid(row=1, column=0, sticky="w", pady=(3, 1))
        self.core_status_label = self._label(
            core, "已安装" if self.core_path.is_file() else "尚未安装，无法启动实例",
            size=11, color=MUTED)
        self.core_status_label.grid(row=2, column=0, sticky="w")
        core_actions = ctk.CTkFrame(core, fg_color="transparent")
        core_actions.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._button(core_actions, "下载 / 更新核心", self._install_core,
                     kind="secondary", height=28, font_size=12).pack(side="left", padx=(0, 6))
        self._button(core_actions, "更换核心…", self._select_core,
                     kind="ghost", height=28, font_size=12).pack(side="left")

    def _render_sidebar_list(self):
        for child in self.instance_list.winfo_children():
            child.destroy()
        running_total = sum(self.manager.is_running(x.id) for x in self.instances)
        self.side_count.configure(text=f"{running_total} 个运行中 / {len(self.instances)} 个实例")
        if not self.instances:
            self._label(self.instance_list, "还没有实例。\n点击下方按钮创建第一个。",
                        size=12, color=MUTED, justify="left").grid(row=0, column=0, sticky="ew", pady=8)
            return
        for idx, item in enumerate(self.instances):
            active = item.id == self.selected_id
            running = self.manager.is_running(item.id)
            errored = not running and item.id in self._last_error
            card = ctk.CTkFrame(self.instance_list,
                                fg_color=PANEL if active else "transparent",
                                border_color=LINE, border_width=1 if active else 0,
                                corner_radius=8, cursor="hand2")
            card.grid(row=idx, column=0, sticky="ew", pady=(0, 7))
            card.grid_columnconfigure(0, weight=1)
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.grid(row=0, column=0, sticky="ew")
            top.grid_columnconfigure(0, weight=1)
            name_row = ctk.CTkFrame(top, fg_color="transparent")
            name_row.grid(row=0, column=0, sticky="w")
            self._dot(name_row, dot_color(running, errored)).pack(side="left")
            ctk.CTkLabel(name_row, text=item.name, text_color=INK,
                         font=ctk.CTkFont("Segoe UI", 10, weight="bold")).pack(side="left", padx=(5, 0))
            ctk.CTkLabel(top, text="!" if errored else f"{idx + 1:02d}",
                         text_color=MUTED, font=font(10)).grid(row=0, column=1, sticky="e", padx=4)
            ctk.CTkLabel(card, text=f"{item.proxy_port} · {state_name(running, errored)}",
                         text_color=MUTED, font=font(12), anchor="w").grid(
                row=1, column=0, sticky="ew", padx=(21, 4), pady=(2, 0))
            command = lambda _event=None, instance_id=item.id: self._select_instance(instance_id)
            self._bind_tree(card, command)

    # ---------- 右侧外壳：topbar + 内容 ----------

    def _build_shell(self):
        shell = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        shell.grid(row=0, column=1, sticky="nsew")
        shell.grid_columnconfigure(0, weight=1)
        shell.grid_rowconfigure(2, weight=1)

        topbar = ctk.CTkFrame(shell, height=65, fg_color=PANEL, corner_radius=0)
        topbar.grid(row=0, column=0, sticky="ew")
        topbar.grid_propagate(False)
        topbar.grid_columnconfigure(0, weight=1)
        crumb = ctk.CTkFrame(topbar, fg_color="transparent")
        crumb.grid(row=0, column=0, sticky="w", padx=34)
        self._label(crumb, "工作空间", size=12, color=MUTED).pack(side="left")
        self._label(crumb, "/", size=12, color=MUTED).pack(side="left", padx=12)
        self.breadcrumb = self._label(crumb, "—", size=12, color=MUTED)
        self.breadcrumb.pack(side="left")
        badge = self._pill(topbar, "本地管理 · 不改变系统网络设置")
        badge.configure(fg_color=BADGE_BG, text_color=BADGE_TEXT)
        badge.grid(row=0, column=1, sticky="e", padx=34)
        self._hairline(shell).grid(row=1, column=0, sticky="ew")

        # 内容容器：窗口超过 1280px 时左右留白居中（对应原型 .content max-width）
        wrap = ctk.CTkFrame(shell, fg_color="transparent", corner_radius=0)
        wrap.grid(row=2, column=0, sticky="nsew")
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_columnconfigure(1, weight=0)
        wrap.grid_columnconfigure(2, weight=1)
        wrap.grid_rowconfigure(0, weight=1)
        self.content = ctk.CTkFrame(wrap, fg_color="transparent", corner_radius=0)
        self.content.grid(row=0, column=1, sticky="ns", pady=(18, 10))
        self.content.grid_propagate(False)
        wrap.bind("<Configure>", self._on_wrap_resize)

    def _on_wrap_resize(self, event):
        width = min(max(720, event.width - 72), 1280)
        self.content.configure(width=width)

    # ---------- 主内容区构建 ----------

    def _selected_item(self):
        return next((x for x in self.instances if x.id == self.selected_id), None)

    def _is_running(self, item) -> bool:
        return item is not None and self.manager.is_running(item.id)

    def _render_instances(self):
        """重建主内容区（标题 / 错误提示 / 摘要 / 标签页 / 视图 / 状态条）。"""
        for child in self.content.winfo_children():
            child.destroy()
        self._summary_refs = {}
        self._view_host = None
        self._tabs_bar = None
        item = self._selected_item()
        if item is None:
            self.breadcrumb.configure(text="—")
            self.content.grid_columnconfigure(0, weight=1)
            self.content.grid_rowconfigure(0, weight=1)
            self._empty_card(self.content, "还没有实例",
                             "创建独立实例：独立订阅、独立端口、独立进程，互不影响。",
                             "＋ 新建实例", self._open_create)
            return
        self.breadcrumb.configure(text=item.name)
        running = self._is_running(item)
        errored = not running and item.id in self._last_error
        self.content.grid_columnconfigure(0, weight=1)
        for row, weight in ((0, 0), (1, 0), (2, 0), (3, 0), (4, 1), (5, 0), (6, 0)):
            self.content.grid_rowconfigure(row, weight=weight)
        self._build_title(item, running, errored)
        if errored:
            self._build_error_notice(item)
        self._build_summary(item, running)
        self._build_tabs()
        self._view_host = ctk.CTkFrame(self.content, fg_color="transparent", corner_radius=0)
        self._view_host.grid(row=4, column=0, sticky="nsew", pady=(0, 4))
        self._build_foot(item, running)
        self._render_view()

    def _build_title(self, item, running, errored):
        title = ctk.CTkFrame(self.content, fg_color="transparent")
        title.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        title.grid_columnconfigure(0, weight=1)
        left = ctk.CTkFrame(title, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w")
        name_row = ctk.CTkFrame(left, fg_color="transparent")
        name_row.pack(anchor="w")
        ctk.CTkLabel(name_row, text=item.name, text_color=INK,
                     font=ctk.CTkFont("Segoe UI", 20, weight="bold")).pack(side="left")
        status_row = ctk.CTkFrame(name_row, fg_color="transparent")
        status_row.pack(side="left", padx=(16, 0), pady=(8, 0))
        self._dot(status_row, dot_color(running, errored)).pack(side="left")
        self._label(status_row, state_name(running, errored), size=12,
                    color=RED if errored else ACCENT).pack(side="left")
        source_label = "远程订阅" if item.source_type == "url" else Path(item.source).name
        self._label(left, f"{source_label}  /  独立配置与进程  /  仅本机可连接",
                    size=12, color=MUTED).pack(anchor="w", pady=(8, 0))

        right = ctk.CTkFrame(title, fg_color="transparent")
        right.grid(row=0, column=1, sticky="e")
        busy = item.id in self._busy
        if busy:
            power_text, power_kind, power_state = "… 处理中", "secondary", "disabled"
        elif running:
            power_text, power_kind, power_state = "■ 停止实例", "secondary", "normal"
        else:
            power_text, power_kind, power_state = "▷ 启动实例", "primary", "normal"
        self._button(right, "实例设置", self._open_settings,
                     kind="secondary", height=32).pack(side="left", padx=(0, 10))
        power = self._button(right, power_text, lambda _i=item.id: self._toggle_power(_i),
                             kind=power_kind, height=32, state=power_state)
        power.pack(side="left")

    def _build_error_notice(self, item):
        notice = ctk.CTkFrame(self.content, fg_color=NOTICE_BG,
                              border_color=NOTICE_BORDER, border_width=1, corner_radius=7)
        notice.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        notice.grid_columnconfigure(0, weight=1)
        text_row = ctk.CTkFrame(notice, fg_color="transparent")
        text_row.grid(row=0, column=0, sticky="w", padx=17, pady=11)
        self._label(text_row, "启动失败", size=12, color=NOTICE_TEXT, weight="bold").pack(side="left")
        self._label(text_row, "　该实例未能启动，其他实例不受影响。", size=12, color=NOTICE_TEXT).pack(side="left")
        self._button(notice, "查看原因 →", lambda _i=item.id: self._open_error(_i),
                     kind="secondary", height=26, font_size=11).grid(row=0, column=1, sticky="e", padx=17, pady=8)

    def _build_summary(self, item, running):
        # 原型 .summary：三列 1.25fr 1fr 1fr，列间竖分隔线
        summary = ctk.CTkFrame(self.content, fg_color=PANEL,
                               border_color=LINE, border_width=1, corner_radius=10)
        summary.grid(row=2, column=0, sticky="ew", pady=(0, 16))
        for col, weight in ((0, 125), (1, 100), (2, 100)):
            summary.grid_columnconfigure(col * 2, weight=weight)
            if col:
                self._hairline(summary, horizontal=False).grid(
                    row=0, column=col * 2 - 1, sticky="nsw", pady=16)
        self._summary_metric(summary, 0, "应用连接地址 · HTTP / SOCKS5",
                             value=f"127.0.0.1:{item.proxy_port}", mono=True,
                             copy_target=f"127.0.0.1:{item.proxy_port}",
                             small="已监听 · 可供应用使用" if running else "未监听 · 启动后可供应用使用")
        self._summary_metric(summary, 2, "当前流量 ↓ / ↑", value="…", small="正在读取")
        self._summary_metric(summary, 4, "活跃连接 / 本次已用", value="…", small="正在读取")
        self._apply_summary_text(running)

    def _summary_metric(self, summary, column, label, value, small,
                        mono=False, copy_target=None):
        metric = ctk.CTkFrame(summary, fg_color="transparent")
        metric.grid(row=0, column=column, sticky="nsew", padx=24, pady=14)
        metric.grid_columnconfigure(0, weight=1)
        self._label(metric, label, size=11, color=MUTED).grid(row=0, column=0, sticky="w", pady=(0, 6))
        value_row = ctk.CTkFrame(metric, fg_color="transparent")
        value_row.grid(row=1, column=0, sticky="ew")
        value_label = self._label(value_row, value, size=23, mono=mono)
        value_label.pack(side="left")
        if copy_target:
            self._button(value_row, "⧉", lambda _t=copy_target: self._copy(_t),
                         kind="ghost", width=34, height=28).pack(side="right")
        small_label = self._label(metric, small, size=11, color=MUTED)
        small_label.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self._summary_refs[column] = {"value": value_label, "small": small_label}

    def _apply_summary_text(self, running=None):
        """只更新摘要指标的文本，不重建结构（防闪烁）。"""
        refs = self._summary_refs
        if len(refs) < 3:
            return
        item = self._selected_item()
        if item is None:
            return
        if running is None:
            running = self._is_running(item)
        traffic_refs = refs[2]
        conn_refs = refs[4]
        if running:
            down, up = self._dyn["down"], self._dyn["up"]
            traffic_refs["value"].configure(text=fmt_bytes(down + up))
            traffic_refs["small"].configure(text=f"↓ {fmt_bytes(down)} · ↑ {fmt_bytes(up)} · 实时速率未提供")
            conn_refs["value"].configure(text=str(self._dyn["count"]))
            conn_refs["small"].configure(text=f"本次运行累计 · {self._dyn['count']} 个活跃连接")
        else:
            traffic_refs["value"].configure(text="—")
            traffic_refs["small"].configure(text="暂无流量")
            conn_refs["value"].configure(text="0")
            conn_refs["small"].configure(text="启动后显示连接信息")

    def _build_tabs(self):
        if self._tabs_bar is not None and self._tabs_bar.winfo_exists():
            self._tabs_bar.destroy()
        bar = ctk.CTkFrame(self.content, fg_color="transparent")
        bar.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        for index, key in enumerate(TAB_KEYS):
            active = key == self._tab
            button = ctk.CTkButton(bar, text=key, command=lambda k=key: self._switch_tab(k),
                                   width=0, height=34, corner_radius=0,
                                   fg_color="transparent", hover_color=BG,
                                   text_color=INK if active else MUTED,
                                   font=font(14, "bold" if active else "normal"))
            button.grid(row=0, column=index, sticky="w", padx=(0, 26))
        bar.grid_columnconfigure(len(TAB_KEYS), weight=1)
        # 整行 1px 分隔线；active 标签列覆盖 2px 强调条（同一单元格，后放置者在上层）
        self._hairline(bar).grid(row=1, column=0, columnspan=len(TAB_KEYS) + 1, sticky="ew")
        if self._tab in TAB_KEYS:
            ctk.CTkFrame(bar, height=2, fg_color=ACCENT, corner_radius=1).grid(
                row=1, column=TAB_KEYS.index(self._tab), sticky="ew", padx=(0, 26))
        self._tabs_bar = bar

    def _switch_tab(self, key):
        if key == self._tab:
            return
        self._tab = key
        self._build_tabs()
        self._render_view()

    def _goto_tab(self, key):
        self._tab = key
        self._render_instances()

    def _open_settings(self):
        self._tab = "设置"
        self._render_instances()

    def _build_foot(self, item, running):
        self._hairline(self.content).grid(row=5, column=0, sticky="ew", pady=(14, 0))
        foot = ctk.CTkFrame(self.content, fg_color="transparent")
        foot.grid(row=6, column=0, sticky="ew", pady=(14, 0))
        foot.grid_columnconfigure(0, weight=1)
        left = ctk.CTkFrame(foot, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w")
        errored = not running and item.id in self._last_error
        self._dot(left, dot_color(running, errored)).pack(side="left")
        self._label(left, f"{'核心运行中' if running else '核心未运行'}  ·  控制端口 {item.controller_port}",
                    size=10, color=MUTED).pack(side="left")
        self._label(foot, "本地管理 · 不修改系统代理，不开启 TUN", size=10, color=MUTED).grid(row=0, column=1, sticky="e")

    # ---------- 视图分发 ----------

    def _render_view(self):
        host = self._view_host
        if host is None or not host.winfo_exists():
            return
        for child in host.winfo_children():
            child.destroy()
        host.grid_columnconfigure(0, weight=1)
        host.grid_rowconfigure(0, weight=1)
        builders = {
            "代理": self._render_proxy_view,
            "连接": self._render_connections_view,
            "规则": self._render_rules_view,
            "日志": self._render_logs_view,
            "设置": self._render_settings_view,
        }
        builders[self._tab]()

    def _empty_card(self, parent, title, detail, button_text=None, command=None, row=0):
        card = ctk.CTkFrame(parent, fg_color="transparent", border_color=LINE,
                            border_width=1, corner_radius=9)
        card.grid(row=row, column=0, sticky="nsew", pady=20)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        center = ctk.CTkFrame(card, fg_color="transparent")
        center.grid(row=0, column=0, pady=40)
        self._label(center, title, size=14, weight="bold").pack()
        self._label(center, detail, size=12, color=MUTED,
                    justify="center", wraplength=430).pack(pady=(8, 16))
        if button_text and command:
            self._button(center, button_text, command, kind="primary", height=32).pack()
        return card

    # ---------- 代理标签页 ----------

    def _render_proxy_view(self):
        item = self._selected_item()
        running = self._is_running(item)
        if running and self._proxy_data is None and not self._proxy_fetching:
            self._load_proxies()

        view = ctk.CTkFrame(self._view_host, fg_color="transparent")
        view.grid(row=0, column=0, sticky="nsew")
        view.grid_columnconfigure(0, weight=1)
        view.grid_columnconfigure(1, minsize=26)
        view.grid_columnconfigure(2, minsize=254)
        view.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(view, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_columnconfigure(0, weight=1)
        # 行 weight 在布局完成后按 nodes_area 实际所在行动态分配（notice 条会使行号后移）

        row_index = 1  # row 0 由工具行占用，动态内容从 row 1 开始

        # 工具行：标题 + 模式分段切换
        toolbar = ctk.CTkFrame(left, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        toolbar.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(toolbar, fg_color="transparent")
        head.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(head, text="代理策略", text_color=INK, font=font(15, "bold")).pack(anchor="w")
        self._label(head, f"仅作用于「{item.name}」实例", size=12, color=MUTED).pack(anchor="w")

        mode_box = ctk.CTkFrame(toolbar, fg_color="transparent")
        mode_box.grid(row=0, column=1, sticky="e")
        mode_label = "规则"
        if running and self._proxy_data:
            mode_label = MODE_LABELS.get(str(self._proxy_data.get("mode", "rule")), "规则")
        segmented = ctk.CTkSegmentedButton(
            mode_box, values=list(MODE_LABELS.values()), height=30, font=font(12),
            fg_color=SIDE, selected_color=PANEL, selected_hover_color=PANEL,
            unselected_color=SIDE, unselected_hover_color=LINE,
            text_color=INK, border_width=0, corner_radius=7,
            command=self._change_mode)
        segmented.set(mode_label)
        if not running:
            segmented.configure(state="disabled")
        segmented.pack()

        # 读取失败 / 直连提示条
        data_error = self._proxy_data.get("error") if self._proxy_data else None
        if data_error:
            bar = ctk.CTkFrame(left, fg_color=NOTICE_BG, border_color=NOTICE_BORDER,
                               border_width=1, corner_radius=7)
            bar.grid(row=row_index, column=0, sticky="ew", pady=(0, 14))
            bar.grid_columnconfigure(0, weight=1)
            self._label(bar, data_error, size=12, color=NOTICE_TEXT, wraplength=700,
                        justify="left").grid(row=0, column=0, sticky="w", padx=17, pady=11)
            self._button(bar, "重试", lambda: self._load_proxies(),
                         kind="secondary", height=28, font_size=11).grid(row=0, column=1, sticky="e", padx=17, pady=8)
            row_index += 1
        elif running and mode_label == "直连":
            bar = ctk.CTkFrame(left, fg_color=NOTICE_BG, border_color=NOTICE_BORDER,
                               border_width=1, corner_radius=7)
            bar.grid(row=row_index, column=0, sticky="ew", pady=(0, 14))
            self._label(bar, "直连模式下，应用连接不经过代理节点。",
                        size=12, color=NOTICE_TEXT).pack(anchor="w", padx=17, pady=11)
            row_index += 1

        # 策略组行
        groups_row = ctk.CTkFrame(left, fg_color="transparent")
        groups_row.grid(row=row_index, column=0, sticky="ew", pady=(0, 4))
        row_index += 1
        groups = (self._proxy_data or {}).get("groups", [])
        if self._proxy_data is None and running:
            self._label(groups_row, "正在读取策略组…", size=12, color=MUTED).pack(side="left")
        elif not running:
            self._label(groups_row, "实例未运行，启动后可读取策略组。", size=12, color=MUTED).pack(side="left")
        elif data_error:
            pass
        elif not groups:
            self._label(groups_row, "当前配置没有可手动管理的策略组。", size=12, color=MUTED).pack(side="left")
        else:
            for group in groups:
                active = group["name"] == self._group
                chip = self._button(groups_row, group["name"],
                                    self._group_chip_command(group["name"]),
                                    kind="secondary", height=28, font_size=12)
                if active:
                    chip.configure(fg_color=SOFT, border_color=GROUP_ACTIVE_BORDER, text_color=ACCENT)
                chip.pack(side="left", padx=(0, 8))

        # 搜索与操作工具行
        tools = ctk.CTkFrame(left, fg_color="transparent")
        tools.grid(row=row_index, column=0, sticky="ew", pady=(12, 12))
        tools.grid_columnconfigure(0, weight=1)
        row_index += 1
        search = ctk.CTkEntry(tools, placeholder_text="⌕ 搜索节点或地区", width=210, height=32,
                              fg_color=PANEL, border_color=LINE, text_color=INK,
                              font=font(12), corner_radius=6)
        search.grid(row=0, column=0, sticky="w")
        if self._query:
            search.insert(0, self._query)
        search.bind("<KeyRelease>", lambda _event: self._on_search(search.get()))
        tool_right = ctk.CTkFrame(tools, fg_color="transparent")
        tool_right.grid(row=0, column=1, sticky="e")
        sort_button = self._button(tool_right, "默认排序" if self._sort_lat else "按延迟排序 ↓",
                                   self._toggle_sort, kind="ghost", height=28, font_size=11)
        has_groups = bool(groups)
        if not (running and has_groups and self._latency) or self._latency_busy:
            sort_button.configure(state="disabled")
        sort_button.pack(side="left", padx=(0, 6))
        test_button = self._button(tool_right, "测试中…" if self._latency_busy else "◴ 测试延迟",
                                   self._test_latency, kind="secondary", height=28, font_size=11)
        if not running or not has_groups or self._latency_busy:
            test_button.configure(state="disabled")
        test_button.pack(side="left")

        # 节点网格
        self._nodes_area = ctk.CTkScrollableFrame(
            left, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        nodes_row = row_index
        self._nodes_area.grid(row=row_index, column=0, sticky="nsew", pady=(0, 10))
        row_index += 1
        self._nodes_area.grid_columnconfigure(0, weight=1, uniform="node")
        self._nodes_area.grid_columnconfigure(1, weight=1, uniform="node")
        self._render_nodes(running, has_groups, data_error)

        helper = self._label(left, self._proxy_helper_text(running, mode_label),
                             size=11, color=MUTED, justify="left", wraplength=720)
        helper.grid(row=row_index, column=0, sticky="w")

        # 布局完成后分配行 weight：仅节点网格行伸展
        for row in range(row_index + 1):
            left.grid_rowconfigure(row, weight=1 if row == nodes_row else 0)

        self._render_inspector(view, item, running)

    def _proxy_helper_text(self, running, mode_label):
        if not running:
            return "实例未运行：模式与节点选择需在实例启动后操作，停止时不暂存任何选择。"
        if mode_label == "直连":
            return "直连模式：应用连接不经过代理节点，无需选择节点。"
        return "手动选择 · 点击节点立即切换当前策略组；各实例互不影响。"

    def _on_search(self, text):
        self._query = text
        self._render_nodes(self._is_running(self._selected_item()),
                           bool((self._proxy_data or {}).get("groups")),
                           (self._proxy_data or {}).get("error"))

    def _toggle_sort(self):
        if not self._latency:
            self._toast("请先执行延迟测试，再按延迟排序")
            return
        self._sort_lat = not self._sort_lat
        self._render_view()

    def _current_group(self):
        for group in (self._proxy_data or {}).get("groups", []):
            if group["name"] == self._group:
                return group
        return None

    def _render_nodes(self, running, has_groups, data_error):
        area = getattr(self, "_nodes_area", None)
        if area is None or not area.winfo_exists():
            return
        for child in area.winfo_children():
            child.destroy()
        if data_error or (self._proxy_data is None and running) or not has_groups:
            return
        group = self._current_group()
        if group is None:
            return
        nodes = [n for n in group["all"] if self._query.casefold() in n.casefold()]
        if self._sort_lat and self._latency:
            nodes.sort(key=lambda n: self._latency.get(n, 10 ** 9))
        if not nodes:
            ctk.CTkLabel(area, text="没有匹配的节点，请尝试其他名称或地区。",
                         text_color=MUTED, font=font(12)).grid(
                row=0, column=0, columnspan=2, sticky="w", pady=16)
            return
        selectable = str(group.get("type", "")).lower() in {"selector", "select"} and running
        now = str(group.get("now", ""))
        for idx, node in enumerate(nodes):
            row, col = divmod(idx, 2)
            card = self._node_card(area, node, node == now, selectable)
            card.grid(row=row, column=col, sticky="nsew",
                      padx=(0, 10) if col == 0 else (0, 0), pady=(0, 10))

    def _node_card(self, parent, node, selected, selectable):
        card = ctk.CTkFrame(parent, fg_color=NODE_SELECTED_BG if selected else PANEL,
                            border_color=ACCENT if selected else LINE,
                            border_width=2 if selected else 1, corner_radius=7)
        card.grid_columnconfigure(1, weight=1)
        card.configure(cursor="hand2" if selectable else "arrow")
        region = ctk.CTkLabel(card, text=node[:2], width=33, height=33, corner_radius=99,
                              fg_color=SOFT if selected else SIDE,
                              border_width=1,
                              border_color=REGION_SELECTED_BORDER if selected else LINE,
                              text_color=ACCENT if selected else MUTED,
                              font=ctk.CTkFont("Consolas", 8))
        region.grid(row=0, column=0, rowspan=2, sticky="w", padx=13, pady=15)
        name_row = ctk.CTkFrame(card, fg_color="transparent")
        name_row.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(13, 0))
        ctk.CTkLabel(name_row, text=node, text_color=INK, anchor="w",
                     font=font(12, "bold")).pack(side="left")
        if selected:
            ctk.CTkLabel(name_row, text="✓", text_color=ACCENT, font=font(11)).pack(side="left", padx=(5, 0))
        latency = self._latency.get(node)
        latency_text = f"{latency} ms" if latency is not None else "—"
        latency_color = AMBER if latency and latency > 150 else (ACCENT if latency is not None else MUTED)
        ctk.CTkLabel(card, text=latency_text, text_color=latency_color,
                     font=ctk.CTkFont("Consolas", 9)).grid(
            row=0, column=2, rowspan=2, sticky="e", padx=13, pady=13)
        sub = ctk.CTkFrame(card, fg_color="transparent")
        sub.grid(row=1, column=1, sticky="w", padx=(0, 8), pady=(0, 12))
        self._label(sub, "点击切换该组出口" if selectable else "由 Mihomo 自动选择",
                    size=10, color=MUTED).pack(side="left")
        if selectable:
            command = lambda _event=None, n=node: self._pick_node(n)
            self._bind_tree(card, command)
        return card

    def _group_chip_command(self, group_name):
        """为策略组 chip 构建命令；显式按参数捕获组名，避免循环晚绑定。"""
        return lambda _n=group_name: self._choose_group(group_name)

    def _select_instance(self, instance_id):
        """切换当前实例并重置视图态。"""
        if self.selected_id == instance_id:
            return
        self.selected_id = instance_id
        self._tab = "代理"
        self._query = ""
        self._group = ""
        self._latency = {}
        self._sort_lat = False
        self._proxy_data = None
        self._proxy_fetching = False
        self._rules = None
        self._api = None
        self._api_for = None
        self._gen += 1
        self._dyn_signature = ("init",)
        self._conn_signature = ("init",)
        self._render_sidebar_list()
        self._render_instances()

    def _choose_group(self, name):
        if self._group == name:
            return
        self._group = name
        self._latency = {}
        self._sort_lat = False
        self._render_view()

    def _load_proxies(self):
        """后台读取当前实例的模式与策略组（真实 Mihomo API）。"""
        item = self._selected_item()
        if item is None or not self.manager.is_running(item.id):
            self._proxy_data = {"stopped": True, "groups": []}
            if self._tab == "代理":
                self._render_view()
            return
        self._proxy_fetching = True
        self._proxy_gen += 1
        gen = self._proxy_gen
        # 主线程捕获与该实例绑定的 API；后台线程不触碰共享字段
        api = self._api_for_instance(item.id)

        def work():
            try:
                mode = api.mode()
                proxies = api.proxies()
            except Exception as exc:
                self.after(0, lambda g=gen, e=str(exc): self._apply_proxies(g, error=e))
                return
            groups = []
            for name, data in (proxies or {}).items():
                if isinstance(data, dict) and isinstance(data.get("all"), list) and data.get("all"):
                    groups.append({
                        "name": str(name),
                        "type": str(data.get("type", "")),
                        "now": str(data.get("now", "")),
                        "all": [str(n) for n in data["all"]],
                    })
            self.after(0, lambda g=gen, m=mode, gr=groups:
                       self._apply_proxies(g, data={"mode": m, "groups": gr}))

        threading.Thread(target=work, daemon=True).start()

    def _apply_proxies(self, gen, data=None, error=None):
        self._proxy_fetching = False
        if gen != self._proxy_gen:
            return
        if error is not None:
            self._proxy_data = {"error": error, "groups": []}
        else:
            self._proxy_data = data
            names = {g["name"] for g in data.get("groups", [])}
            if self._group not in names:
                groups = data.get("groups", [])
                self._group = groups[0]["name"] if groups else ""
            self._latency = {}
            self._sort_lat = False
        if self._tab == "代理":
            self._render_view()

    def _change_mode(self, label):
        item = self._selected_item()
        if item is None or not self.manager.is_running(item.id):
            self._toast("实例未运行，模式切换需启动实例后操作", error=True)
            return
        mode = MODE_KEYS.get(label, "rule")
        api = self._api_for_instance(item.id)

        def work():
            try:
                api.set_mode(mode)
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._toast(e, error=True))
                return
            self.after(0, lambda: self._load_proxies())

        self._toast(f"正在切换为「{label}」模式…")
        threading.Thread(target=work, daemon=True).start()

    def _pick_node(self, node):
        item = self._selected_item()
        group_name = self._group
        if item is None or not self.manager.is_running(item.id):
            self._toast("实例未运行，节点选择需启动实例后操作", error=True)
            return
        api = self._api_for_instance(item.id)

        def work():
            try:
                api.choose(group_name, node)
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._toast(e, error=True))
                return
            self.after(0, lambda: self._load_proxies())

        self._toast(f"正在切换「{group_name}」→ {node}")
        threading.Thread(target=work, daemon=True).start()

    def _test_latency(self):
        item = self._selected_item()
        group = self._current_group()
        if item is None or group is None or not self.manager.is_running(item.id):
            return
        self._latency_busy = True
        self._render_view()
        api = self._api_for_instance(item.id)
        group_name = self._group

        def work():
            try:
                name = urllib.parse.quote(group_name, safe="")
                url = urllib.parse.quote(DELAY_URL, safe="")
                result = api.request(
                    "GET", f"/group/{name}/delay?timeout=5000&url={url}") or {}
            except Exception:
                result = {}
            self.after(0, lambda r=result: self._apply_latency(r))

        threading.Thread(target=work, daemon=True).start()

    def _apply_latency(self, result):
        self._latency_busy = False
        self._latency = {str(k): int(v) for k, v in result.items()
                         if isinstance(v, (int, float))}
        if self._tab == "代理":
            self._render_view()
        if self._latency:
            self._toast(f"延迟测试完成，{len(self._latency)} 个节点返回结果")
        else:
            self._toast("延迟测试没有返回结果", error=True)

    # ---------- 代理页右侧信息栏 ----------

    def _inspector_section(self, parent, row):
        section = ctk.CTkFrame(parent, fg_color="transparent")
        section.grid(row=row, column=0, sticky="ew")
        section.grid_columnconfigure(0, weight=1)
        return section

    def _kv(self, parent, row, key, value, mono=False, muted_value=False):
        row_frame = ctk.CTkFrame(parent, fg_color="transparent")
        row_frame.grid(row=row, column=0, sticky="ew", pady=4)
        row_frame.grid_columnconfigure(0, weight=1)
        self._label(row_frame, key, size=12, color=MUTED).grid(row=0, column=0, sticky="w")
        self._label(row_frame, value, size=12,
                    color=MUTED if muted_value else INK, mono=mono).grid(row=0, column=1, sticky="e")

    def _render_inspector(self, view, item, running):
        inspector = ctk.CTkFrame(view, fg_color="transparent")
        inspector.grid(row=0, column=2, sticky="nsew")
        inspector.grid_columnconfigure(1, weight=1)
        self._hairline(inspector, horizontal=False).grid(row=0, column=0, sticky="ns")
        body = ctk.CTkFrame(inspector, fg_color="transparent")
        body.grid(row=0, column=1, sticky="nsew", padx=(24, 0))
        body.grid_columnconfigure(0, weight=1)

        # 第一节：应用如何连接
        s1 = self._inspector_section(body, 0)
        ctk.CTkLabel(s1, text="应用如何连接", text_color=INK, font=font(14)).grid(
            row=0, column=0, sticky="w", pady=(0, 12))
        self._label(s1, "在目标应用的代理设置中填写：", size=11, color=MUTED).grid(row=1, column=0, sticky="w")
        address = ctk.CTkFrame(s1, fg_color=SIDE, corner_radius=6)
        address.grid(row=2, column=0, sticky="ew", pady=(10, 4))
        ctk.CTkLabel(address, text=f"127.0.0.1:{item.proxy_port}", text_color=INK,
                     font=ctk.CTkFont("Consolas", 9), anchor="w").pack(anchor="w", padx=11, pady=11)
        self._kv(s1, 3, "协议", "HTTP / SOCKS5")
        self._kv(s1, 4, "监听地址", "127.0.0.1", mono=True)
        self._button(s1, "复制 HTTP 代理 URL",
                     lambda _addr=f"http://127.0.0.1:{item.proxy_port}": self._copy(_addr),
                     kind="secondary", height=32).grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self._hairline(body).grid(row=1, column=0, sticky="ew", pady=(18, 0))

        # 第二节：当前订阅（订阅额度 / 到期数据接口未提供，明确标注，不编造）
        s2 = self._inspector_section(body, 2)
        head = ctk.CTkFrame(s2, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="当前订阅", text_color=INK, font=font(14)).grid(row=0, column=0, sticky="w")
        self._pill(head, "本机" if item.source_type == "file" else "远程").grid(row=0, column=1, sticky="e")
        sub_name = Path(item.source).name if item.source_type == "file" else "远程订阅"
        self._label(s2, sub_name, size=13).grid(row=1, column=0, sticky="w")
        self._kv(s2, 2, "已用流量", "未提供", muted_value=True)
        self._kv(s2, 3, "到期时间", "未提供", muted_value=True)
        self._kv(s2, 4, "上次更新", "未记录", muted_value=True)
        self._label(s2, "订阅额度与到期信息由服务商响应头提供，本工具未记录该数据。",
                    size=10, color=MUTED, wraplength=210, justify="left").grid(
            row=5, column=0, sticky="w", pady=(4, 10))
        updating = item.id in self._updating
        update_button = self._button(s2, "更新中…" if updating else "↻ 更新订阅",
                                     lambda _i=item.id: self._update_subscription(_i),
                                     kind="secondary", height=32)
        update_button.configure(state="disabled" if updating else "normal")
        update_button.grid(row=6, column=0, sticky="ew")
        self._hairline(body).grid(row=3, column=0, sticky="ew", pady=(18, 0))

        # 第三节：隔离边界
        s3 = self._inspector_section(body, 4)
        self._label(s3, "隔离边界", size=11, color=MUTED).grid(row=0, column=0, sticky="w")
        self._label(s3, "独立端口与配置目录。\n不修改系统代理，不开启 TUN。",
                    size=11, color=MUTED, justify="left").grid(row=1, column=0, sticky="w", pady=(6, 0))

    # ---------- 连接标签页 ----------

    def _render_connections_view(self):
        item = self._selected_item()
        running = self._is_running(item)
        wrap = ctk.CTkFrame(self._view_host, fg_color="transparent")
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)
        if not running:
            self._empty_card(wrap, "暂无活跃连接", "启动实例后，在这里查看应用连接、策略和出口。")
            return
        if self._dyn_signature == ("init",):
            self._poll_dynamic_now()

        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        bar.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(bar, fg_color="transparent")
        head.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(head, text="活跃连接", text_color=INK, font=font(15, "bold")).pack(side="left")
        self._pill(head, f"共 {self._dyn['count']} 条").pack(side="left", padx=10)
        self._label(bar, "按实例隔离查看 · 每 3 秒自动刷新", size=11, color=MUTED).grid(row=0, column=1, sticky="e")
        self._button(bar, "刷新", self._poll_dynamic_now, kind="secondary", height=30).grid(
            row=0, column=2, sticky="e", padx=(10, 0))
        self._button(bar, "关闭全部", self._close_all_connections, kind="danger", height=30).grid(
            row=0, column=3, sticky="e", padx=(8, 0))

        panel = ctk.CTkFrame(wrap, fg_color=PANEL, border_color=LINE, border_width=1, corner_radius=10)
        panel.grid(row=1, column=0, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(1, weight=1)
        columns = (("目标地址", 3), ("应用", 2), ("策略", 2), ("下载 / 上传", 2), ("", 0))
        header = ctk.CTkFrame(panel, fg_color=SIDE, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        for idx, (label, weight) in enumerate(columns):
            header.grid_columnconfigure(idx, weight=weight)
            self._label(header, label, size=12, color=MUTED).grid(row=0, column=idx, sticky="w",
                                                                  padx=12, pady=12)
        scroll = ctk.CTkScrollableFrame(panel, fg_color="transparent", corner_radius=0,
                                        scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)
        conns = self._dyn.get("list") or []
        if not conns:
            ctk.CTkLabel(scroll, text="当前没有活跃连接。",
                         text_color=MUTED, font=font(12)).grid(row=0, column=0, sticky="w", pady=18)
            return
        for idx, conn in enumerate(conns):
            self._connection_row(scroll, conn).grid(row=idx, column=0, sticky="ew")

    def _connection_row(self, parent, conn):
        meta = conn.get("metadata", {}) if isinstance(conn, dict) else {}
        host = meta.get("host") or meta.get("destinationIP", "—")
        target = f"{host}:{meta.get('destinationPort', '')}"
        process = str(meta.get("process") or "—")
        chains = " → ".join(str(c) for c in (conn.get("chains") or ["—"]))
        traffic = f"{fmt_bytes(conn.get('download', 0))} / {fmt_bytes(conn.get('upload', 0))}"
        cell = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
        cell.grid_columnconfigure(0, weight=3)
        cell.grid_columnconfigure(1, weight=2)
        cell.grid_columnconfigure(2, weight=2)
        cell.grid_columnconfigure(3, weight=2)
        cell.grid_columnconfigure(4, weight=0)
        self._label(cell, target, size=12, mono=True).grid(row=0, column=0, sticky="w", padx=12, pady=11)
        self._label(cell, process, size=12).grid(row=0, column=1, sticky="w", padx=12, pady=11)
        self._label(cell, chains, size=12, color=MUTED).grid(row=0, column=2, sticky="w", padx=12, pady=11)
        self._label(cell, traffic, size=12, color=MUTED, mono=True).grid(row=0, column=3, sticky="w", padx=12, pady=11)
        self._button(cell, "×", lambda _c=str(conn.get("id", "")): self._close_connection(_c),
                     kind="ghost", width=26, height=26).grid(row=0, column=4, sticky="e", padx=(0, 8))
        self._hairline(cell).grid(row=1, column=0, columnspan=5, sticky="ew")
        return cell

    def _close_connection(self, connection_id):
        item = self._selected_item()
        if item is None or not connection_id:
            return
        # 网络请求放后台线程；api 与目标实例在主线程绑定
        api = self._api_for_instance(item.id)
        target_id = item.id

        def work():
            try:
                api.close_connection(connection_id)
                error = None
            except Exception as exc:
                error = str(exc)
            self.after(0, lambda e=error, tid=target_id: self._close_done(tid, e))

        threading.Thread(target=work, daemon=True).start()

    def _close_all_connections(self):
        item = self._selected_item()
        if item is None or not messagebox.askyesno("关闭全部连接", "确定关闭当前实例的全部活跃连接？", parent=self):
            return
        api = self._api_for_instance(item.id)
        target_id = item.id

        def work():
            try:
                api.close_all_connections()
                error = None
            except Exception as exc:
                error = str(exc)
            self.after(0, lambda e=error, tid=target_id: self._close_done(tid, e, all_done=True))

        threading.Thread(target=work, daemon=True).start()

    def _close_done(self, instance_id, error, all_done=False):
        if error:
            self._toast(error, error=True)
            return
        if all_done:
            self._toast("已关闭全部连接")
        # 仅当仍在查看同一实例时刷新连接数据
        if self.selected_id == instance_id:
            self._poll_dynamic_now()

    # ---------- 规则标签页 ----------

    def _render_rules_view(self):
        item = self._selected_item()
        running = self._is_running(item)
        wrap = ctk.CTkFrame(self._view_host, fg_color="transparent")
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)
        if not running:
            self._empty_card(wrap, "暂无路由规则", "启动实例后，在这里查看当前配置的路由规则（只读预览）。")
            return

        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        bar.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(bar, fg_color="transparent")
        head.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(head, text="路由规则", text_color=INK, font=font(15, "bold")).pack(anchor="w")
        self._label(head, "来自当前实例配置，按顺序匹配 · 只读预览", size=12, color=MUTED).pack(anchor="w")
        self._button(bar, "刷新", lambda: self._load_rules(force=True), kind="secondary", height=30).grid(
            row=0, column=1, sticky="e")

        if self._rules is None:
            self._load_rules()
            ctk.CTkLabel(wrap, text="正在读取路由规则…", text_color=MUTED, font=font(12)).grid(
                row=1, column=0, sticky="w")
            return
        if isinstance(self._rules, str):
            card = self._empty_card(wrap, "读取路由规则失败", self._rules, "重试",
                                    lambda: self._load_rules(force=True), row=1)
            return

        panel = ctk.CTkFrame(wrap, fg_color=PANEL, border_color=LINE, border_width=1, corner_radius=10)
        panel.grid(row=1, column=0, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(panel, fg_color=SIDE, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        for idx, (label, weight) in enumerate((("类型", 2), ("匹配内容", 4), ("出口策略", 3))):
            header.grid_columnconfigure(idx, weight=weight)
            self._label(header, label, size=12, color=MUTED).grid(row=0, column=idx, sticky="w",
                                                                  padx=12, pady=12)
        scroll = ctk.CTkScrollableFrame(panel, fg_color="transparent", corner_radius=0,
                                        scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)
        rules = self._rules or []
        if not rules:
            ctk.CTkLabel(scroll, text="当前配置没有路由规则。",
                         text_color=MUTED, font=font(12)).grid(row=0, column=0, sticky="w", pady=18)
            return
        for idx, rule in enumerate(rules):
            rule = rule if isinstance(rule, dict) else {}
            cell = ctk.CTkFrame(scroll, fg_color="transparent", corner_radius=0)
            cell.grid(row=idx, column=0, sticky="ew")
            cell.grid_columnconfigure(0, weight=2)
            cell.grid_columnconfigure(1, weight=4)
            cell.grid_columnconfigure(2, weight=3)
            self._label(cell, str(rule.get("type", "—")), size=12).grid(row=0, column=0, sticky="w", padx=12, pady=11)
            self._label(cell, str(rule.get("payload", "—")), size=12, mono=True).grid(row=0, column=1, sticky="w", padx=12, pady=11)
            self._label(cell, str(rule.get("proxy", "—")), size=12, color=MUTED).grid(row=0, column=2, sticky="w", padx=12, pady=11)
            self._hairline(cell).grid(row=1, column=0, columnspan=3, sticky="ew")

    def _load_rules(self, force=False):
        if self._rules is not None and not force:
            return
        item = self._selected_item()
        if item is None or not self.manager.is_running(item.id):
            return
        self._rules_gen += 1
        gen = self._rules_gen
        api = self._api_for_instance(item.id)

        def work():
            try:
                result = api.request("GET", "/rules") or {}
                rules = list(result.get("rules", [])) if isinstance(result, dict) else []
            except Exception as exc:
                self.after(0, lambda g=gen, e=str(exc): self._apply_rules(g, e))
                return
            self.after(0, lambda g=gen, r=rules: self._apply_rules(g, r))

        threading.Thread(target=work, daemon=True).start()

    def _apply_rules(self, gen, payload):
        if gen != self._rules_gen:
            return
        self._rules = payload
        if self._tab == "规则":
            self._render_view()

    # ---------- 日志标签页 ----------

    def _render_logs_view(self):
        item = self._selected_item()
        wrap = ctk.CTkFrame(self._view_host, fg_color="transparent")
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        bar.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(bar, fg_color="transparent")
        head.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(head, text="实例日志", text_color=INK, font=font(15, "bold")).pack(side="left")
        self._pill(head, "来自 mihomo.log · 只读").pack(side="left", padx=10)
        self._button(bar, "刷新日志", lambda: self._render_view(), kind="secondary", height=30).grid(
            row=0, column=1, sticky="e")

        path = self.manager.instances_dir / item.id / "mihomo.log"
        text = "日志文件尚未生成。启动实例后，这里会显示核心日志。"
        if path.is_file():
            try:
                with path.open("rb") as source:
                    source.seek(max(0, path.stat().st_size - 256 * 1024))
                    text = source.read().decode("utf-8", errors="replace")
            except OSError as exc:
                text = f"读取日志失败：{exc}"
        box = ctk.CTkTextbox(wrap, fg_color=LOG_BG, text_color=LOG_FG,
                             font=ctk.CTkFont("Consolas", 9), wrap="none", corner_radius=8)
        box.grid(row=1, column=0, sticky="nsew")
        box.insert("1.0", text)
        box.configure(state="disabled")

    # ---------- 实例设置视图 ----------

    def _field(self, parent, label, initial, row, col, disabled=False):
        field = ctk.CTkFrame(parent, fg_color="transparent")
        field.grid(row=row, column=col, sticky="ew",
                   padx=(0, 18) if col == 0 else 0, pady=(0, 14))
        field.grid_columnconfigure(0, weight=1)
        self._label(field, label, size=12).grid(row=0, column=0, sticky="w", pady=(0, 7))
        variable = tk.StringVar(value=str(initial))
        entry = ctk.CTkEntry(field, textvariable=variable, height=34, fg_color=PANEL,
                             border_color=LINE, text_color=INK, font=font(12), corner_radius=6)
        entry.grid(row=1, column=0, sticky="ew")
        if disabled:
            entry.configure(state="disabled")
        return variable

    def _render_settings_view(self):
        item = self._selected_item()
        running = self._is_running(item)
        wrap = ctk.CTkFrame(self._view_host, fg_color="transparent")
        wrap.grid(row=0, column=0, sticky="nw")
        wrap.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(wrap, text="实例设置", text_color=INK, font=font(15, "bold")).pack(anchor="w")
        note = "运行中的实例不可修改端口；修改端口会重新拉取配置源并重写配置文件。"
        self._label(wrap, note, size=12, color=MUTED, wraplength=560, justify="left").pack(
            anchor="w", pady=(6, 18))

        form = ctk.CTkFrame(wrap, fg_color="transparent")
        form.pack(fill="x")
        form.grid_columnconfigure(0, weight=1)
        form.grid_columnconfigure(1, weight=1)
        name_var = self._field(form, "实例名称", item.name, 0, 0)
        name_entry = name_var
        # 占满两列的名称字段
        for child in form.grid_slaves(row=0, column=0):
            child.grid_configure(columnspan=2)
        port_var = self._field(form, "代理端口 · HTTP / SOCKS5", item.proxy_port, 1, 0, disabled=running)
        control_var = self._field(form, "控制端口", item.controller_port, 1, 1, disabled=running)
        error_label = self._label(form, "", size=12, color=RED)
        error_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))

        actions = ctk.CTkFrame(wrap, fg_color="transparent")
        actions.pack(fill="x", pady=(10, 0))
        self._button(actions, "返回代理", self._goto_proxy, kind="secondary", height=32).pack(side="right", padx=(8, 0))
        self._button(actions, "保存设置",
                     lambda: self._save_settings(item, name_var, port_var, control_var, error_label),
                     kind="primary", height=32).pack(side="right")

        self._hairline(wrap).pack(fill="x", pady=(22, 16))
        danger = ctk.CTkFrame(wrap, fg_color="transparent")
        danger.pack(fill="x")
        self._button(danger, "打开实例目录", lambda _i=item.id: self._open_folder(_i),
                     kind="secondary", height=32).pack(side="left")
        self._button(danger, "删除实例…", lambda _i=item.id: self._delete(_i),
                     kind="danger", height=32).pack(side="left", padx=(10, 0))

    def _goto_proxy(self):
        self._goto_tab("代理")

    def _save_settings(self, item, name_var, port_var, control_var, error_label):
        name = name_var.get().strip()
        error = ""
        try:
            new_port = int(port_var.get())
            new_control = int(control_var.get())
        except ValueError:
            new_port, new_control = item.proxy_port, item.controller_port
            error = "端口必须是数字。"
        running = self._is_running(item)
        if not error:
            if not name:
                error = "请输入实例名称。"
            elif running and (new_port != item.proxy_port or new_control != item.controller_port):
                # 即使输入框被绕过禁用，也拒绝修改运行中实例的端口
                error = "实例运行中不可修改端口；请先停止实例再调整端口。"
            elif not (1 <= new_port <= 65535 and 1 <= new_control <= 65535):
                error = "端口必须是 1–65535 的数字。"
            elif new_port == new_control:
                error = "代理端口与控制端口不能相同。"
            elif new_port in RESERVED_PORTS or new_control in RESERVED_PORTS:
                error = "该端口为常见代理保留端口，请换一个。"
            else:
                try:
                    others = [x for x in self.manager.list_instances() if x.id != item.id]
                except Exception:
                    others = []
                used = {p for x in others for p in (x.proxy_port, x.controller_port, x.dns_port) if p}
                if new_port in used or new_control in used:
                    error = "端口已由其他实例使用，请选择不同端口。"
        if error:
            error_label.configure(text=error)
            return
        ports_changed = new_port != item.proxy_port or new_control != item.controller_port
        if ports_changed:
            # 端口写入实例清单后，用 manager.update 按新端口重写配置；失败则还原清单
            self._mutate_instance(item.id, proxy_port=new_port, controller_port=new_control)
            try:
                self.manager.update(item.id)
            except Exception as exc:
                self._mutate_instance(item.id, proxy_port=item.proxy_port, controller_port=item.controller_port)
                if self._config_ports_match(item.id, new_port, new_control):
                    # 极端情况：配置文件已按新端口写入而清单未能同步；再次保存即可拉齐
                    hint = "配置文件已按新端口写入，清单端口已还原；请重新打开实例设置再保存一次以恢复一致。"
                else:
                    hint = "配置文件未写入，端口设置保持原样。"
                error_label.configure(text=f"写入配置失败，端口设置已还原：{exc}（{hint}）")
                return
        if name != item.name:
            self._mutate_instance(item.id, name=name)
        self.refresh_instances()
        self._render_sidebar_list()
        self._goto_tab("代理")
        self._toast("实例设置已保存")

    def _config_ports_match(self, instance_id, proxy_port, controller_port):
        """校验实例配置文件中的监听端口与给定端口是否一致（失败回滚后的自检）。"""
        path = self.manager.instances_dir / instance_id / "config.yaml"
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return False
        if not isinstance(config, dict):
            return False
        return (config.get("mixed-port") == proxy_port
                and config.get("external-controller") == f"127.0.0.1:{controller_port}")

    def _mutate_instance(self, instance_id, **fields):
        """修改实例清单中的字段并保存（配置文件重写由 manager.update 负责）。"""
        items = self.manager.list_instances()
        for row in items:
            if row.id == instance_id:
                for key, value in fields.items():
                    setattr(row, key, value)
                self.manager._save(items)
                return
        raise ValueError("找不到该实例。")

    def _open_folder(self, instance_id):
        try:
            self.manager.open_folder(instance_id)
        except Exception as exc:
            self._toast(str(exc), error=True)

    def _delete(self, instance_id):
        try:
            item = self.manager.get(instance_id)
        except Exception as exc:
            self._toast(str(exc), error=True)
            return
        if not messagebox.askyesno("删除实例", f"删除「{item.name}」及本地配置与日志？该操作不可恢复。", parent=self):
            return
        try:
            self.manager.delete(instance_id)
        except Exception as exc:
            self._toast(str(exc), error=True)
            return
        self._last_error.pop(instance_id, None)
        if self.selected_id == instance_id:
            self.selected_id = None
        self._proxy_data = None
        self._rules = None
        self.refresh_instances()
        self._render_sidebar_list()
        self._render_instances()
        self._toast("实例已删除")

    # ---------- 启动 / 停止 / 订阅 ----------

    def _toggle_power(self, instance_id):
        if instance_id in self._busy:
            return
        if not Path(self.core_path).is_file():
            self._toast("尚未找到 Mihomo 核心，请先在左下角下载或选择核心文件", error=True)
            return
        running = self.manager.is_running(instance_id)
        self._busy.add(instance_id)
        self._render_instances()

        def work():
            try:
                if running:
                    self.manager.stop(instance_id)
                else:
                    self.manager.start(instance_id, self.core_path)
                error = None
            except Exception as exc:
                error = str(exc)
            self.after(0, lambda e=error, r=running: self._power_done(instance_id, r, e))

        threading.Thread(target=work, daemon=True).start()

    def _power_done(self, instance_id, was_running, error):
        self._busy.discard(instance_id)
        if was_running:
            if error:
                self._toast(f"停止实例失败：{error}", error=True)
            else:
                self._last_error.pop(instance_id, None)
                self._dyn_signature = ("stopped",)
                self._conn_signature = ("stopped",)
                self._dyn = {"down": 0, "up": 0, "count": 0, "list": []}
                self._proxy_data = None
                self._toast("实例已停止")
        else:
            if error:
                self._last_error[instance_id] = error
                self._toast("实例启动失败", error=True)
            else:
                self._last_error.pop(instance_id, None)
                self._proxy_data = None
                self._toast("实例已启动")
        self.refresh_instances()
        self._render_sidebar_list()
        self._render_instances()
        if not was_running and error:
            self._open_error(instance_id)

    def _update_subscription(self, instance_id):
        if self.manager.is_running(instance_id):
            messagebox.showinfo("请先停止实例", "更新配置前请先停止该实例。", parent=self)
            return
        self._updating.add(instance_id)
        self._render_view()

        def work():
            try:
                self.manager.update(instance_id)
                error = None
            except Exception as exc:
                error = str(exc)
            self.after(0, lambda e=error: self._update_done(instance_id, e))

        threading.Thread(target=work, daemon=True).start()

    def _update_done(self, instance_id, error):
        self._updating.discard(instance_id)
        if error:
            self._toast(f"订阅更新失败：{error}", error=True)
        else:
            self._toast("订阅已更新，旧配置已备份")
        self.refresh_instances()
        self._render_sidebar_list()
        self._render_instances()

    def _api_for_instance(self, instance_id) -> MihomoApi:
        if self._api is None or self._api_for != instance_id:
            self._api = MihomoApi(self.manager, instance_id)
            self._api_for = instance_id
        return self._api

    # ---------- 核心管理 ----------

    def _install_core(self):
        self.core_status_label.configure(text="正在从 GitHub 下载…")

        def work():
            try:
                path = self.manager.install_latest_core()
                self.after(0, lambda p=path: self._core_done(p, None))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._core_done(None, e))

        threading.Thread(target=work, daemon=True).start()

    def _core_done(self, path, error):
        if error:
            self.core_status_label.configure(text="安装失败")
            messagebox.showerror("核心下载失败", error, parent=self)
            return
        self.core_path = path
        self.core_name_label.configure(text=path.name)
        self.core_status_label.configure(text="已安装")
        self._toast("Mihomo 核心安装完成")

    def _select_core(self):
        path = filedialog.askopenfilename(title="选择 Mihomo 核心",
                                          filetypes=[("Windows 程序", "*.exe"), ("所有文件", "*.*")])
        if not path:
            return
        self.core_path = Path(path)
        self.manager.save_core_path(self.core_path)
        self.core_name_label.configure(text=self.core_path.name)
        self.core_status_label.configure(text="已安装" if self.core_path.is_file() else "文件不存在")
        self._toast(f"核心已切换：{self.core_path.name}")

    # ---------- 数据刷新（防闪烁：快照比对 + 签名比对） ----------

    def refresh_instances(self):
        try:
            self.instances = self.manager.list_instances()
        except Exception as exc:
            self.instances = []
            self._toast(str(exc), error=True)
        current = next((x for x in self.instances if x.id == self.selected_id), None)
        if current is None:
            self.selected_id = self.instances[0].id if self.instances else None
        if self.selected_id != self._api_for:
            self._api = None
            self._api_for = self.selected_id

    def _instance_snapshot(self):
        return tuple((item.id, item.name, item.source_type, item.source, item.proxy_port,
                      item.controller_port, self.manager.is_running(item.id)) for item in self.instances)

    def _tick(self):
        try:
            exists = self.winfo_exists()
        except (tk.TclError, AttributeError):
            return
        if not exists:
            return
        snapshot = self._instance_snapshot()
        self.refresh_instances()
        # 实例清单或运行状态变化时才整体重绘；数据级变化只更新文本
        if self._instance_snapshot() != snapshot:
            self._render_sidebar_list()
            self._render_instances()
        self._poll_dynamic()
        self.after(3000, self._tick)

    def _poll_dynamic(self):
        item = self._selected_item()
        running = self._is_running(item)
        if not running:
            if self._dyn_signature != ("stopped",):
                self._dyn_signature = ("stopped",)
                self._conn_signature = ("stopped",)
                self._dyn = {"down": 0, "up": 0, "count": 0, "list": []}
                self._apply_summary_text()
                if self._tab == "连接":
                    self._render_view()
            return
        self._request_dynamic()

    def _poll_dynamic_now(self):
        item = self._selected_item()
        if self._is_running(item):
            self._request_dynamic()

    def _request_dynamic(self):
        """通过 GET /connections 读取真实累计流量与活跃连接。"""
        item = self._selected_item()
        if item is None or not self.manager.is_running(item.id):
            return
        self._gen += 1
        gen = self._gen
        api = self._api_for_instance(item.id)

        def work():
            try:
                payload = api.request("GET", "/connections") or {}
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            data = {
                "down": int(payload.get("downloadTotal", 0) or 0),
                "up": int(payload.get("uploadTotal", 0) or 0),
                "list": list(payload.get("connections") or []),
            }
            data["count"] = len(data["list"])
            self.after(0, lambda g=gen: self._apply_dyn(g, data))

        threading.Thread(target=work, daemon=True).start()

    def _apply_dyn(self, gen, data):
        if gen != self._gen:
            return
        self._dyn = data
        signature = (data["down"], data["up"], data["count"])
        if signature != self._dyn_signature:
            self._dyn_signature = signature
            self._apply_summary_text()
        if self._tab == "连接":
            conn_signature = tuple(
                (str(c.get("id")), int(c.get("download", 0)), int(c.get("upload", 0)))
                for c in data["list"])
            if conn_signature != self._conn_signature:
                self._conn_signature = conn_signature
                self._render_view()

    # ---------- 错误对话框 ----------

    def _open_error(self, instance_id):
        detail = self._last_error.get(instance_id, "未记录到错误详情。")
        dialog = ctk.CTkToplevel(self)
        dialog.title("实例未能启动")
        dialog.configure(fg_color=PANEL)
        dialog.geometry("560x440")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        body = ctk.CTkFrame(dialog, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=28, pady=24)
        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x")
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="实例未能启动", text_color=INK,
                     font=ctk.CTkFont("Segoe UI", 15, weight="bold")).grid(row=0, column=0, sticky="w")
        self._button(head, "✕", dialog.destroy, kind="ghost", width=30, height=30).grid(row=0, column=1, sticky="e")
        notice = ctk.CTkFrame(body, fg_color=NOTICE_BG, border_color=NOTICE_BORDER,
                              border_width=1, corner_radius=7)
        notice.pack(fill="x", pady=(14, 12))
        self._label(notice, "该实例启动失败，其他运行中的实例不受影响。",
                    size=12, color=NOTICE_TEXT).pack(anchor="w", padx=17, pady=11)
        log = ctk.CTkTextbox(body, fg_color=LOG_BG, text_color=LOG_FG,
                             font=ctk.CTkFont("Consolas", 9), wrap="word", height=170, corner_radius=8)
        log.pack(fill="both", expand=True, pady=(0, 6))
        log.insert("1.0", detail)
        log.configure(state="disabled")
        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.pack(fill="x", pady=(8, 0))
        self._button(actions, "知道了", dialog.destroy, kind="secondary", height=32).pack(side="right", padx=(8, 0))
        self._button(actions, "查看实例日志",
                     lambda: (dialog.destroy(), self._goto_tab("日志")),
                     kind="primary", height=32).pack(side="right")

    # ---------- 新建实例对话框 ----------

    def _open_create(self):
        CreateInstanceDialog(self)

    def _created(self, item):
        self.selected_id = item.id
        self._api = None
        self._api_for = None
        self._tab = "代理"
        self._proxy_data = None
        self._rules = None
        self._latency = {}
        self._group = ""
        self.refresh_instances()
        self._render_sidebar_list()
        self._render_instances()
        self._toast(f"已创建实例「{item.name}」")

    # ---------- 关闭 ----------

    def _close(self):
        running = [x for x in self.instances if self.manager.is_running(x.id)]
        if running and not messagebox.askyesno("仍有实例运行", "关闭管理器时同时停止所有 Mihomo 实例？", parent=self):
            return
        self.manager.stop_all()
        self.destroy()


class CreateInstanceDialog(ctk.CTkToplevel):
    """新建独立实例：订阅链接或本地 YAML，默认端口自动避让。"""

    def __init__(self, app: ManagerApp):
        super().__init__(app)
        self.app = app
        self.manager = app.manager
        self.title("新建独立实例")
        self.configure(fg_color=PANEL)
        self.geometry("520x640")
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()
        try:
            rows = self.manager.list_instances()
        except Exception:
            rows = []
        used = {p for item in rows for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
        used.update(RESERVED_PORTS)
        self.proxy_var = tk.StringVar(str(self._next_port(37890, used, step=1000)))
        self.control_var = tk.StringVar(str(self._next_port(19093, used, step=1)))
        self.name_var = tk.StringVar()
        self.source_var = tk.StringVar()
        self.error = ""
        self._build()
        self.after(120, self.grab_set)

    @staticmethod
    def _next_port(start: int, used: set[int], step: int) -> int:
        while start in used:
            start += step
        return start

    def _build(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=28, pady=24)
        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x")
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="新建独立实例", text_color=INK,
                     font=ctk.CTkFont("Segoe UI", 15, weight="bold")).grid(row=0, column=0, sticky="w")
        self.app._button(head, "✕", self.destroy, kind="ghost", width=30, height=30).grid(row=0, column=1, sticky="e")
        self.app._label(body, "独立订阅、独立端口、独立进程。不会影响其他实例。",
                        size=12, color=MUTED).pack(anchor="w", pady=(8, 20))

        self.app._label(body, "实例名称", size=12).pack(anchor="w", pady=(0, 6))
        ctk.CTkEntry(body, textvariable=self.name_var, height=34, fg_color=PANEL,
                     border_color=LINE, text_color=INK, font=font(12),
                     corner_radius=6, placeholder_text="例如：开发工具").pack(fill="x", pady=(0, 14))

        self.app._label(body, "配置来源", size=12).pack(anchor="w", pady=(0, 6))
        self.source_menu = ctk.CTkOptionMenu(body, values=["订阅链接", "本地 YAML 文件"],
                                             height=34, fg_color=SIDE, button_color=LINE,
                                             button_hover_color=MUTED, text_color=INK,
                                             font=font(12), corner_radius=6,
                                             command=lambda _v: self._switch_source())
        self.source_menu.set("订阅链接")
        self.source_menu.pack(fill="x", pady=(0, 14))

        self.url_frame = ctk.CTkFrame(body, fg_color="transparent")
        self.url_frame.pack(fill="x")
        self.app._label(self.url_frame, "订阅地址", size=12).pack(anchor="w", pady=(0, 6))
        ctk.CTkEntry(self.url_frame, textvariable=self.source_var, height=34, fg_color=PANEL,
                     border_color=LINE, text_color=INK, font=font(12), corner_radius=6,
                     placeholder_text="https://example.com/subscribe").pack(fill="x")
        self.app._label(self.url_frame, "订阅需返回 Mihomo/Clash YAML；服务商要求特定标识时，"
                        "请使用其推荐的订阅地址。",
                        size=10, color=MUTED, wraplength=440, justify="left").pack(anchor="w", pady=(6, 0))

        self.file_frame = ctk.CTkFrame(body, fg_color="transparent")
        file_row = ctk.CTkFrame(self.file_frame, fg_color="transparent")
        file_row.pack(fill="x")
        file_row.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(file_row, textvariable=self.source_var, height=34, fg_color=PANEL,
                     border_color=LINE, text_color=INK, font=font(12), corner_radius=6,
                     placeholder_text="尚未选择文件").grid(row=0, column=0, sticky="ew")
        self.app._button(file_row, "浏览…", self._browse, kind="secondary", height=34).grid(
            row=0, column=1, sticky="e", padx=(8, 0))

        ports = ctk.CTkFrame(body, fg_color="transparent")
        ports.pack(fill="x", pady=(14, 0))
        ports.grid_columnconfigure(0, weight=1)
        ports.grid_columnconfigure(1, weight=1)
        self.app._label(ports, "代理端口", size=12).grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.app._label(ports, "控制端口", size=12).grid(row=0, column=1, sticky="w", padx=(18, 0), pady=(0, 6))
        ctk.CTkEntry(ports, textvariable=self.proxy_var, height=34, fg_color=PANEL,
                     border_color=LINE, text_color=INK, font=font(12), corner_radius=6).grid(
            row=1, column=0, sticky="ew")
        ctk.CTkEntry(ports, textvariable=self.control_var, height=34, fg_color=PANEL,
                     border_color=LINE, text_color=INK, font=font(12), corner_radius=6).grid(
            row=1, column=1, sticky="ew", padx=(18, 0))

        self.error_label = self.app._label(body, "", size=12, color=RED)
        self.error_label.pack(anchor="w", pady=(12, 0))

        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.pack(side="bottom", fill="x")
        self.app._button(actions, "取消", self.destroy, kind="secondary", height=32).pack(side="right", padx=(8, 0))
        self.create_button = self.app._button(actions, "创建实例", self._save, kind="primary", height=32)
        self.create_button.pack(side="right")

    def _switch_source(self):
        is_file = self.source_menu.get() == "本地 YAML 文件"
        self.url_frame.pack_forget()
        self.file_frame.pack_forget()
        (self.file_frame if is_file else self.url_frame).pack(fill="x", after=self.source_menu)
        self.error_label.configure(text="")

    def _browse(self):
        path = filedialog.askopenfilename(title="选择 Mihomo YAML",
                                          filetypes=[("YAML 文件", "*.yaml *.yml"), ("所有文件", "*.*")],
                                          parent=self)
        if not path:
            return
        self.source_var.set(path)
        if not self.name_var.get().strip():
            self.name_var.set(Path(path).stem)
        self.error_label.configure(text="")

    def _validate(self, source_type, source):
        if not self.name_var.get().strip():
            return "请输入实例名称。"
        if source_type == "url":
            if not re.match(r"^https?://", source.strip()):
                return "请输入 HTTP 或 HTTPS 订阅地址。"
        elif not source.strip():
            return "请选择本地 YAML 文件。"
        try:
            proxy_port = int(self.proxy_var.get())
            control_port = int(self.control_var.get())
        except ValueError:
            return "端口必须是数字。"
        if not (1 <= proxy_port <= 65535 and 1 <= control_port <= 65535):
            return "端口必须是 1–65535 的数字。"
        if proxy_port == control_port:
            return "代理端口与控制端口不能相同。"
        if proxy_port in RESERVED_PORTS or control_port in RESERVED_PORTS:
            return "该端口为常见代理保留端口，请换一个。"
        try:
            rows = self.manager.list_instances()
        except Exception:
            rows = []
        used = {p for item in rows for p in (item.proxy_port, item.controller_port, item.dns_port) if p}
        if proxy_port in used or control_port in used:
            return "端口已由其他实例使用，请选择不同端口。"
        return ""

    def _save(self):
        # 全部表单值在主线程读取；后台线程不得访问 Tk 变量或组件
        name = self.name_var.get().strip()
        source_type = "url" if self.source_menu.get() == "订阅链接" else "file"
        source = self.source_var.get().strip()
        try:
            proxy_port = int(self.proxy_var.get())
            control_port = int(self.control_var.get())
        except ValueError:
            self.error_label.configure(text="端口必须是数字。")
            return
        error = self._validate(source_type, source)
        if error:
            self.error_label.configure(text=error)
            return
        self.create_button.configure(state="disabled", text="创建中…")
        self.error_label.configure(text="")

        def work():
            try:
                item = self.manager.create(name, source_type, source, proxy_port, control_port)
                self.after(0, lambda i=item: self._done(i, None))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._done(None, e))

        threading.Thread(target=work, daemon=True).start()

    def _done(self, item, error):
        if error:
            self.create_button.configure(state="normal", text="创建实例")
            self.error_label.configure(text=error)
            return
        self.destroy()
        self.app._created(item)


def main() -> None:
    ManagerApp().mainloop()


if __name__ == "__main__":
    main()
