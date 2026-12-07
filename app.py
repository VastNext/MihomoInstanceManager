"""Mihomo 实例管理器的 Windows 桌面界面。"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from pathlib import Path

from instance_manager import DEFAULT_CORE, DEFAULT_USER_AGENT, InstanceManager


BG = "#111719"
PANEL = "#1a2325"
PANEL_ALT = "#202a2c"
TEXT = "#edf4f2"
MUTED = "#91a3a1"
ACCENT = "#58d6b1"
RED = "#ff857a"


class ManagerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.manager = InstanceManager()
        self.core_path = self.manager.core_path()
        self.selected_id: str | None = None
        self.title("Mihomo 实例管理器")
        self.geometry("1040x700")
        self.minsize(900, 580)
        self.configure(bg=BG)
        self._configure_styles()
        self._build()
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(1000, self._tick)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", background=PANEL, foreground=TEXT, fieldbackground=PANEL,
                        rowheight=42, borderwidth=0, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", background=BG, foreground=MUTED, relief="flat",
                        font=("Segoe UI Semibold", 9))
        style.map("Treeview", background=[("selected", "#25453e")], foreground=[("selected", TEXT)])
        style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)

    def _button(self, parent: tk.Widget, label: str, command, primary: bool = False) -> tk.Button:
        color = ACCENT if primary else PANEL_ALT
        fg = "#10201c" if primary else TEXT
        return tk.Button(parent, text=label, command=command, bg=color, fg=fg,
                         activebackground="#78e6c5" if primary else "#2d3a3c",
                         activeforeground=fg, relief="flat", bd=0, padx=15, pady=9,
                         cursor="hand2", font=("Segoe UI Semibold", 9))

    def _build(self) -> None:
        header = tk.Frame(self, bg=BG, padx=30, pady=22)
        header.pack(fill="x")
        title = tk.Frame(header, bg=BG)
        title.pack(side="left", fill="x", expand=True)
        tk.Label(title, text="MIHOMO / INSTANCE DESK", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w")
        tk.Label(title, text="代理实例", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 25)).pack(anchor="w", pady=(5, 1))
        tk.Label(title, text="每个实例独立运行、独立端口，应用按需连接。", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(anchor="w")
        self._button(header, "＋ 订阅", lambda: self._add("url"), True).pack(side="right", padx=(8, 0), pady=18)
        self._button(header, "导入 YAML", lambda: self._add("file")).pack(side="right", pady=18)

        corebar = tk.Frame(self, bg=PANEL, padx=18, pady=12)
        corebar.pack(fill="x", padx=30, pady=(0, 20))
        tk.Label(corebar, text="MIHOMO 核心", bg=PANEL, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(side="left")
        self.core_label = tk.Label(corebar, text=str(self.core_path), bg=PANEL, fg=TEXT,
                                   font=("Segoe UI", 9), anchor="w")
        self.core_label.pack(side="left", padx=14, fill="x", expand=True)
        self._button(corebar, "选择核心…", self._select_core).pack(side="right")

        body = tk.Frame(self, bg=BG, padx=30)
        body.pack(fill="both", expand=True)
        table_wrap = tk.Frame(body, bg=PANEL, padx=12, pady=12)
        table_wrap.pack(side="left", fill="both", expand=True)
        self.tree = ttk.Treeview(table_wrap, columns=("name", "status", "proxy", "controller", "source"), show="headings", selectmode="browse")
        self.tree.heading("name", text="实例")
        self.tree.heading("status", text="状态")
        self.tree.heading("proxy", text="代理端口")
        self.tree.heading("controller", text="控制端口")
        self.tree.heading("source", text="配置来源")
        self.tree.column("name", width=160, anchor="w", stretch=False)
        self.tree.column("status", width=90, anchor="w", stretch=False)
        self.tree.column("proxy", width=105, anchor="center", stretch=False)
        self.tree.column("controller", width=105, anchor="center", stretch=False)
        self.tree.column("source", width=190, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self.tree.bind("<Double-1>", lambda _event: self._toggle())

        self.detail = tk.Frame(body, bg=PANEL, width=255, padx=18, pady=18)
        self.detail.pack(side="right", fill="y", padx=(14, 0))
        self.detail.pack_propagate(False)
        tk.Label(self.detail, text="实例详情", bg=PANEL, fg=MUTED,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w")
        self.detail_name = tk.Label(self.detail, text="选择一个实例", bg=PANEL, fg=TEXT,
                                    wraplength=215, justify="left", font=("Segoe UI Semibold", 17))
        self.detail_name.pack(anchor="w", pady=(14, 18))
        self.detail_source = self._detail_row("来源")
        self.detail_proxy = self._detail_row("应用代理地址")
        self.detail_controller = self._detail_row("控制端口")
        self.action = self._button(self.detail, "启动实例", self._toggle, True)
        self.action.pack(fill="x", pady=(24, 8))
        self._button(self.detail, "更新订阅", self._update).pack(fill="x", pady=4)
        self._button(self.detail, "复制 HTTP 代理地址", lambda: self._copy("http")).pack(fill="x", pady=4)
        self._button(self.detail, "复制 SOCKS5 地址", lambda: self._copy("socks5")).pack(fill="x", pady=4)
        self._button(self.detail, "打开实例目录", self._open_folder).pack(fill="x", pady=4)
        self._button(self.detail, "删除实例", self._delete).pack(fill="x", pady=(18, 4))

        footer = tk.Frame(self, bg=BG, padx=30, pady=14)
        footer.pack(fill="x")
        self.status_label = tk.Label(footer, text="就绪", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.status_label.pack(side="left")
        self.count_label = tk.Label(footer, text="0 个实例 · 0 个运行中", bg=BG, fg=MUTED,
                                    font=("Segoe UI", 9))
        self.count_label.pack(side="right")

    def _detail_row(self, label: str) -> tk.Label:
        frame = tk.Frame(self.detail, bg=PANEL)
        frame.pack(fill="x", pady=6)
        tk.Label(frame, text=label.upper(), bg=PANEL, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w")
        value = tk.Label(frame, text="—", bg=PANEL, fg=TEXT, anchor="w", justify="left",
                         wraplength=210, font=("Segoe UI", 10))
        value.pack(anchor="w", pady=(4, 0))
        return value

    def refresh(self) -> None:
        for row in self.tree.get_children():
            self.tree.delete(row)
        instances = self.manager.list_instances()
        running = 0
        for item in instances:
            active = self.manager.is_running(item.id)
            running += int(active)
            source_label = "远程订阅" if item.source_type == "url" else Path(item.source).name
            self.tree.insert("", "end", iid=item.id,
                             values=(item.name, "运行中" if active else "已停止", item.proxy_port,
                                     item.controller_port, source_label))
        self.count_label.configure(text=f"{len(instances)} 个实例 · {running} 个运行中")
        self.core_label.configure(text=str(self.core_path))
        if self.selected_id and self.tree.exists(self.selected_id):
            self.tree.selection_set(self.selected_id)
            self._show_detail(self.manager.get(self.selected_id))
        else:
            self.selected_id = None
            self._show_empty()

    def _show_empty(self) -> None:
        self.detail_name.configure(text="选择一个实例")
        for label in (self.detail_source, self.detail_proxy, self.detail_controller):
            label.configure(text="—")
        self.action.configure(text="启动实例", state="disabled")

    def _show_detail(self, item) -> None:
        self.detail_name.configure(text=item.name)
        self.detail_source.configure(text="远程订阅" if item.source_type == "url" else Path(item.source).name)
        self.detail_proxy.configure(text=f"127.0.0.1:{item.proxy_port}")
        self.detail_controller.configure(text=str(item.controller_port))
        self.action.configure(text="停止实例" if self.manager.is_running(item.id) else "启动实例", state="normal")

    def _select(self, _event=None) -> None:
        selection = self.tree.selection()
        self.selected_id = selection[0] if selection else None
        if self.selected_id:
            self._show_detail(self.manager.get(self.selected_id))
        else:
            self._show_empty()

    def _add(self, source_type: str) -> None:
        AddInstanceDialog(self, self.manager, source_type, self._added)

    def _added(self, instance) -> None:
        self.selected_id = instance.id
        self.refresh()
        self.status_label.configure(text=f"已添加实例：{instance.name}", fg=ACCENT)

    def _select_core(self) -> None:
        path = filedialog.askopenfilename(title="选择 Mihomo 核心", filetypes=[("Windows 程序", "*.exe"), ("所有文件", "*.*")])
        if path:
            self.core_path = Path(path)
            self.manager.save_core_path(self.core_path)
            self.refresh()

    def _toggle(self) -> None:
        if not self.selected_id:
            return
        try:
            if self.manager.is_running(self.selected_id):
                self.manager.stop(self.selected_id)
                self.status_label.configure(text="实例已停止", fg=MUTED)
            else:
                self.manager.start(self.selected_id, self.core_path)
                self.status_label.configure(text="实例正在启动…", fg=ACCENT)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("无法启动实例", str(exc), parent=self)

    def _update(self) -> None:
        if not self.selected_id:
            return
        if self.manager.is_running(self.selected_id):
            messagebox.showinfo("请先停止实例", "更新配置前请先停止这个实例。", parent=self)
            return
        try:
            self.manager.update(self.selected_id)
            self.status_label.configure(text="配置已更新；旧配置保存在实例目录中。", fg=ACCENT)
        except Exception as exc:
            messagebox.showerror("更新失败", str(exc), parent=self)

    def _copy(self, scheme: str) -> None:
        if self.selected_id:
            item = self.manager.get(self.selected_id)
            address = f"{scheme}://127.0.0.1:{item.proxy_port}"
            self.clipboard_clear()
            self.clipboard_append(address)
            self.status_label.configure(text=f"已复制 {address}", fg=ACCENT)

    def _open_folder(self) -> None:
        if self.selected_id:
            self.manager.open_folder(self.selected_id)

    def _delete(self) -> None:
        if not self.selected_id:
            return
        item = self.manager.get(self.selected_id)
        if messagebox.askyesno("删除实例", f"删除“{item.name}”及其本地配置和日志？", parent=self):
            self.manager.delete(item.id)
            self.selected_id = None
            self.refresh()
            self.status_label.configure(text="实例已删除", fg=MUTED)

    def _tick(self) -> None:
        self.refresh()
        self.after(1000, self._tick)

    def _close(self) -> None:
        running = [x for x in self.manager.list_instances() if self.manager.is_running(x.id)]
        if running and not messagebox.askyesno("仍有实例运行", "关闭管理器时同时停止所有 Mihomo 实例？", parent=self):
            return
        self.manager.stop_all()
        self.destroy()


class AddInstanceDialog(tk.Toplevel):
    def __init__(self, parent: ManagerApp, manager: InstanceManager, source_type: str, on_added) -> None:
        super().__init__(parent)
        self.parent = parent
        self.manager = manager
        self.source_type = source_type
        self.on_added = on_added
        self.title("添加代理实例")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.name_var = tk.StringVar()
        self.source_var = tk.StringVar()
        self.user_agent_var = tk.StringVar(value=DEFAULT_USER_AGENT)
        self.proxy_var = tk.StringVar(value=str(self._next_port(17890)))
        self.controller_var = tk.StringVar(value=str(self._next_port(19090)))
        self._build()
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{x}+{y}")

    def _next_port(self, start: int) -> int:
        used = {p for item in self.manager.list_instances() for p in (item.proxy_port, item.controller_port)}
        while start in used:
            start += 1
        return start

    def _build(self) -> None:
        frame = tk.Frame(self, bg=BG, padx=26, pady=24)
        frame.pack(fill="both", expand=True)
        title = "添加订阅实例" if self.source_type == "url" else "导入 Mihomo YAML"
        tk.Label(frame, text=title, bg=BG, fg=TEXT, font=("Segoe UI Semibold", 18)).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 5))
        tk.Label(frame, text="实例会复制配置到独立目录，并自动分配本机端口。", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 18))
        self._field(frame, 2, "实例名称", self.name_var)
        label = "HTTPS 订阅地址" if self.source_type == "url" else "YAML 配置文件"
        self._field(frame, 3, label, self.source_var)
        if self.source_type == "file":
            tk.Button(frame, text="浏览…", command=self._browse, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=10, pady=7).grid(row=3, column=2, sticky="e", padx=(8, 0), pady=6)
        self._field(frame, 4, "订阅 User-Agent", self.user_agent_var)
        self._field(frame, 5, "本地代理端口（HTTP + SOCKS）", self.proxy_var)
        self._field(frame, 6, "本地控制端口", self.controller_var)
        tk.Label(frame, text="订阅内容需是 Clash/Mihomo YAML 或代理节点 YAML。保存后可随时更新。",
                 bg=BG, fg=MUTED, wraplength=440, justify="left", font=("Segoe UI", 9)).grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 16))
        actions = tk.Frame(frame, bg=BG)
        actions.grid(row=8, column=0, columnspan=3, sticky="e")
        tk.Button(actions, text="取消", command=self.destroy, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=15, pady=8).pack(side="left", padx=5)
        tk.Button(actions, text="添加实例", command=self._save, bg=ACCENT, fg="#10201c", relief="flat", padx=15, pady=8,
                  font=("Segoe UI Semibold", 9)).pack(side="left", padx=5)

    def _field(self, parent, row: int, label: str, variable: tk.StringVar) -> None:
        tk.Label(parent, text=label, bg=BG, fg=MUTED, font=("Segoe UI Semibold", 9)).grid(row=row, column=0, sticky="w", pady=6)
        entry = tk.Entry(parent, textvariable=variable, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         relief="flat", highlightthickness=1, highlightbackground="#2a393a", highlightcolor=ACCENT,
                         width=49, font=("Segoe UI", 10))
        entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(14, 0), ipady=8, pady=6)
        if row in (2, 3):
            entry.grid(columnspan=1)

    def _browse(self) -> None:
        path = filedialog.askopenfilename(title="选择 Mihomo YAML", filetypes=[("YAML 文件", "*.yaml *.yml"), ("所有文件", "*.*")], parent=self)
        if path:
            self.source_var.set(path)
            if not self.name_var.get().strip():
                self.name_var.set(Path(path).stem)

    def _save(self) -> None:
        try:
            item = self.manager.create(
                self.name_var.get(), self.source_type, self.source_var.get(),
                int(self.proxy_var.get()), int(self.controller_var.get()), self.user_agent_var.get(),
            )
        except ValueError as exc:
            messagebox.showerror("无法添加实例", str(exc), parent=self)
            return
        except Exception as exc:
            messagebox.showerror("无法添加实例", f"添加失败：{exc}", parent=self)
            return
        self.on_added(item)
        self.destroy()


if __name__ == "__main__":
    ManagerApp().mainloop()
