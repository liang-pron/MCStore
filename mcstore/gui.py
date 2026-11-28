"""Native Chinese desktop interface; disk work runs away from Tk's event loop."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import nbt
from .codec import bits_per_block
from .datapack import PackResult, create_pack
from .world import Store, find_stores, open_store, recover

PROJECT = Path(__file__).resolve().parent.parent


def check_target_world(world: Path) -> None:
    level = world / "level.dat"
    if not level.is_file():
        raise ValueError("请选择存档根目录，目录内应有 level.dat 文件")
    with level.open("rb") as stream:
        raw = stream.read(nbt.MAX_NBT + 1)
    data = nbt.loads(nbt.decompress(raw, gzip=True)).get("Data", {})
    version = data.get("Version", {}).get("Name", "未知")
    if version != "26.3":
        raise ValueError(f"所选存档版本为 {version}；此原型目前只面向 Java 26.3")


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("MCStore 0.3 · 512状态方块文件存储")
        root.geometry("1000x760")
        root.minsize(840, 660)
        root.configure(bg="#f3f5f4")
        self.events = queue.Queue()
        self.busy = False
        self.result: PackResult | None = None
        self.stores: list[Store] = []
        self.scanned_world: Path | None = None
        self.output_path: Path | None = None
        self.buttons: list[ttk.Button] = []
        self.file_var = tk.StringVar()
        self.world_var = tk.StringVar()
        self.scan_world_var = tk.StringVar()
        self.restore_var = tk.StringVar(value=str(PROJECT / "output" / "restored"))
        self.compress_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="就绪 · 先选择一个小文件开始验证")
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TFrame", background="#f3f5f4")
        style.configure("TLabel", background="#f3f5f4", font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 23, "bold"), foreground="#183d2c")
        style.configure("Hint.TLabel", foreground="#57675e", font=("Microsoft YaHei UI", 10))
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(14, 8))
        style.configure("TNotebook.Tab", padding=(22, 10), font=("Microsoft YaHei UI", 11))
        style.configure("Treeview", rowheight=29, font=("Microsoft YaHei UI", 10))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"))
        outer = ttk.Frame(root, padding=24)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        ttk.Label(outer, text="MCStore", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(outer, text="把文件写进方块，再从存档完整取回。    JAVA 26.3 · 原版数据包原型", style="Hint.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 18))
        tabs = ttk.Notebook(outer)
        tabs.grid(row=2, column=0, sticky="nsew")
        write = ttk.Frame(tabs, padding=20)
        read = ttk.Frame(tabs, padding=20)
        tabs.add(write, text="写入文件")
        tabs.add(read, text="从存档还原")
        self._write_tab(write)
        self._read_tab(read)
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.grid(row=3, column=0, sticky="ew", pady=(16, 8))
        ttk.Label(outer, textvariable=self.status_var, style="Hint.TLabel", wraplength=900).grid(row=4, column=0, sticky="w")
        self.poll_token = root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._close)

    def _button(self, parent, text, command, **pack_options):
        button = ttk.Button(parent, text=text, command=command)
        button.pack(**pack_options)
        self.buttons.append(button)
        return button

    def _path_row(self, parent, label, variable, chooser):
        ttk.Label(parent, text=label).pack(anchor="w", pady=(12, 5))
        row = ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=variable, font=("Microsoft YaHei UI", 10)).pack(side="left", fill="x", expand=True)
        self._button(row, "选择…", chooser, side="left", padx=(10, 0))

    def _choose_file(self):
        path = filedialog.askopenfilename(title="选择要存入方块的文件", parent=self.root)
        if path:
            self.file_var.set(path)

    def _choose_directory(self, variable, title):
        initial = Path(variable.get()) if variable.get() else Path(os.environ.get("APPDATA", "")) / ".minecraft" / "saves"
        path = filedialog.askdirectory(title=title, initialdir=str(initial) if initial.is_dir() else str(PROJECT), parent=self.root)
        if path:
            variable.set(path)

    def _write_tab(self, frame):
        self._path_row(frame, "1  选择源文件", self.file_var, self._choose_file)
        self._path_row(frame, "2  选择目标存档（可选，选中后直接放入该存档的数据包目录）", self.world_var,
                       lambda: self._choose_directory(self.world_var, "选择 Java 26.3 存档根目录"))
        ttk.Label(frame, text="未选择存档时，数据包会生成到本工具的 output 文件夹。", style="Hint.TLabel").pack(anchor="w", pady=(6, 12))
        ttk.Checkbutton(frame, text="先压缩文件，减少所需方块（自动判断压缩是否有效）", variable=self.compress_var).pack(anchor="w")
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=16)
        self._button(actions, "生成数据包", self._encode, side="left")
        self._button(actions, "复制生成指令", self._copy_command, side="left", padx=10)
        self._button(actions, "打开输出目录", self._open_output, side="left")
        self.details = ScrolledText(frame, height=12, wrap="word", relief="flat", bg="#e7eee9", fg="#213b2c",
                               font=("Microsoft YaHei UI", 10), padx=16, pady=12)
        self.details.pack(fill="both", expand=True)
        self._set_details("生成后会在这里显示指令、方块数量和操作步骤。\n\n512 种状态编码，每个方块存 9 位；每个 16³ 单元承载 4608 字节，大文件所需方块约减少 11%。旧版 256 编码仍可还原。\n\n请在主世界空地边缘执行指令，起点在玩家东侧 2 格、南侧 2 格、上方 1 格，会覆盖生成范围。支持最大 64 MiB 源文件，压缩后最多 16 MiB，结构高度最多 128 格。")

    def _read_tab(self, frame):
        self._path_row(frame, "1  保存并退出世界，然后选择存档根目录", self.scan_world_var,
                       lambda: self._choose_directory(self.scan_world_var, "选择要还原的存档"))
        self._button(frame, "扫描已存文件", self._scan, anchor="w", pady=12)
        self.tree = ttk.Treeview(frame, columns=("id", "name", "position", "state"), show="headings", height=5, selectmode="browse")
        for key, label, width in (("id", "存储编号", 125), ("name", "文件名", 230), ("position", "起点 X / Y / Z", 180), ("state", "状态", 110)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=80)
        self.tree.pack(fill="both", expand=True)
        self._path_row(frame, "2  还原到文件夹（不会覆盖已有文件）", self.restore_var,
                       lambda: self._choose_directory(self.restore_var, "选择还原输出目录"))
        self._button(frame, "还原选中文件并校验", self._restore, anchor="w", pady=(14, 0))

    def _set_details(self, text):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")

    def _run(self, job, done):
        if self.busy:
            return
        self.busy = True
        for button in self.buttons:
            button.configure(state="disabled")
        self.progress.start(12)

        def worker():
            try:
                value = job(lambda status: self.events.put(("status", status)))
                self.events.put(("done", (done, value)))
            except Exception as exc:
                self.events.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status":
                    self.status_var.set(value)
                    continue
                self.busy = False
                self.progress.stop()
                for button in self.buttons:
                    button.configure(state="normal")
                if kind == "error":
                    self.status_var.set("操作未完成 · " + value)
                    messagebox.showerror("操作未完成", value, parent=self.root)
                else:
                    callback, result = value
                    callback(result)
        except queue.Empty:
            pass
        self.poll_token = self.root.after(100, self._poll)

    def _encode(self):
        source_text, world_text, compress = self.file_var.get().strip(), self.world_var.get().strip(), self.compress_var.get()
        if not source_text:
            messagebox.showinfo("选择源文件", "请先选择要编码的文件。", parent=self.root)
            return
        self.result = None

        def job(progress):
            if world_text:
                world = Path(world_text)
                check_target_world(world)
                output = world / "datapacks"
            else:
                output = PROJECT / "output"
            return create_pack(Path(source_text), output, compress=compress, progress=progress)

        def done(result):
            self.result = result
            self.output_path = result.path.parent
            info = result.info
            width, height, depth = info["bounds"]
            installation = ("已放入所选存档的 datapacks 文件夹。" if world_text else
                            "请先把生成的 ZIP 放进目标存档的 datapacks 文件夹。")
            self._set_details(f"数据包已生成：{result.path}\n源文件 {info['size']:,} 字节 → 保存 {info['stored_size']:,} 字节\n"
                              f"编码：{1 << bits_per_block(info['palette'])} 种状态，每块 {bits_per_block(info['palette'])} 位。\n"
                              f"结构范围 {width} × {height} × {depth} 格；实际放置 {info['sections']*4096:,} 个编码方块。\n"
                              f"按 20 TPS 计算，放置指令至少需约 {info['sections']/20:.1f} 秒，另需区块加载和保存时间。\n\n"
                              f"1. {installation}\n2. 进入主世界，执行 /reload。\n3. 站在空地边缘，执行：\n{result.command}\n"
                              f"4. 等待游戏提示“生成完成”，保存并退出世界。\n5. 切换“从存档还原”，扫描并还原文件。\n\n"
                              f"取消任务：/function {result.namespace}:cancel\n取消会保留已经放置的方块。")
            if world_text:
                self.scan_world_var.set(world_text)
            self.status_var.set("数据包已生成 · 可以复制生成指令")

        self.status_var.set("正在读取并编码文件…")
        self._run(job, done)

    def _scan(self):
        text = self.scan_world_var.get().strip()
        if not text:
            messagebox.showinfo("选择存档", "请先选择存档根目录。", parent=self.root)
            return
        world = Path(text)
        self.tree.delete(*self.tree.get_children())
        self.stores = []
        self.scanned_world = None

        def job(progress):
            if not (world / "level.dat").is_file():
                raise ValueError("请选择包含 level.dat 的存档根目录")
            stores = find_stores(world, progress)
            rows = []
            for store in stores:
                try:
                    _, _, info = open_store(world, store)
                    name = info["name"]
                    state = "可还原" if store.complete else "未完成"
                except ValueError:
                    name, state = "文件头不可读", "损坏 / 未完成"
                rows.append((store.store_id, name, " / ".join(map(str, store.origin)), state))
            return stores, rows

        def done(result):
            self.stores, rows = result
            self.scanned_world = world
            for index, row in enumerate(rows):
                self.tree.insert("", "end", iid=str(index), values=row)
            if rows:
                self.tree.selection_set("0")
            self.status_var.set(f"扫描完成 · 找到 {len(rows)} 份方块存储" if rows else "未找到定位标记 · 请确认在主世界生成完成后已保存退出")

        self.status_var.set("正在扫描存档中的定位标记…")
        self._run(job, done)

    def _restore(self):
        selection = self.tree.selection()
        if not selection or self.scanned_world is None:
            messagebox.showinfo("选择文件", "请先扫描并选择一份文件。", parent=self.root)
            return
        if Path(self.scan_world_var.get().strip()) != self.scanned_world:
            messagebox.showinfo("重新扫描", "存档路径已改变，请重新扫描。", parent=self.root)
            return
        output_text = self.restore_var.get().strip()
        if not output_text:
            messagebox.showinfo("选择输出目录", "请选择还原输出目录。", parent=self.root)
            return
        world, store = self.scanned_world, self.stores[int(selection[0])]

        def done(path):
            self.status_var.set(f"还原成功 · SHA-256 校验通过 · {path}")
            messagebox.showinfo("还原成功", f"文件已完整还原并通过 SHA-256 校验：\n{path}", parent=self.root)

        self._run(lambda progress: recover(world, store, Path(output_text), progress), done)

    def _copy_command(self):
        if self.result is None:
            messagebox.showinfo("尚未生成", "请先生成数据包。", parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.result.command)
        self.status_var.set("生成指令已复制")

    def _open_output(self):
        directory = self.output_path or PROJECT / "output"
        directory.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(directory)
        else:
            messagebox.showinfo("输出目录", str(directory), parent=self.root)

    def _close(self):
        if self.busy:
            messagebox.showinfo("正在处理", "请等待当前操作完成后再关闭窗口。", parent=self.root)
        else:
            self.root.after_cancel(self.poll_token)
            self.root.destroy()


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()
