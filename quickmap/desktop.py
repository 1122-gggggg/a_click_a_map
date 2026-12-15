"""Native desktop front end. All reconstruction runs in a separate process."""

from __future__ import annotations

import multiprocessing as mp
import os
import subprocess
import tempfile
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .pipeline import explain, worker
from .settings import Calibration, manual, profile

BG = "#f1f5f5"
INK = "#17363b"
MUTED = "#48676b"
TEAL = "#00695c"
FONT = "Microsoft JhengHei UI" if os.name == "nt" else "Noto Sans CJK TC"


def button(parent, text, command, primary=False):
    return tk.Button(
        parent,
        text=text,
        command=command,
        relief="flat",
        bd=0,
        padx=16,
        pady=7,
        cursor="hand2",
        bg=TEAL if primary else "#dfecea",
        fg="white" if primary else INK,
        activebackground="#b6dcd6",
        font=(FONT, 11, "bold"),
    )


def label(parent, text, size=11, bold=False, color=INK, **kwargs):
    return tk.Label(
        parent,
        text=text,
        bg=parent["bg"],
        fg=color,
        font=(FONT, size, "bold" if bold else "normal"),
        anchor="w",
        **kwargs,
    )


def edit_camera(parent, initial, save):
    dialog = tk.Toplevel(parent, bg="white", padx=24, pady=20)
    dialog.title("設定所選影片的相機")
    dialog.transient(parent)
    dialog.grab_set()
    label(dialog, "相機內參", 16, True).pack(fill="x")
    label(dialog, "不清楚相機型號時，請保留自動估算。", color=MUTED).pack(
        fill="x", pady=(4, 12)
    )
    mode = tk.StringVar(
        value="auto"
        if not initial.values
        else "anafi"
        if initial.label == "ANAFI 預設"
        else "manual"
    )
    fields = []

    def change():
        for entry in fields:
            entry.configure(state="normal" if mode.get() == "manual" else "disabled")

    for key, text in [
        ("auto", "自動估算，每支影片獨立計算"),
        ("anafi", "Parrot ANAFI 預設（1280 × 720，同視角 16:9）"),
        ("manual", "自行輸入或匯入相機檔"),
    ]:
        tk.Radiobutton(
            dialog,
            text=text,
            variable=mode,
            value=key,
            command=change,
            bg="white",
            fg=INK,
            font=(FONT, 11),
        ).pack(anchor="w", pady=2)
    body = tk.Frame(dialog, bg="white")
    body.pack(fill="x", pady=12)
    for i, name in enumerate(
        ("原始寬度", "原始高度", "焦距 fx", "焦距 fy", "光心 cx", "光心 cy")
    ):
        row, col = divmod(i, 2)
        label(body, name, 10).grid(row=row, column=col * 2, sticky="w", padx=(0, 6))
        entry = ttk.Entry(body, width=13)
        entry.grid(row=row, column=col * 2 + 1, padx=(0, 16), pady=4)
        fields.append(entry)

    def populate(values):
        for field, value in zip(fields, values):
            field.configure(state="normal")
            field.delete(0, "end")
            field.insert(0, str(value))
        change()

    populate(initial.values)
    change()
    label(
        dialog,
        "單位為像素。固定參數僅適用已去畸變的畫面。\n更換鏡頭、裁切或防手震模式後，請重新設定。",
        color=MUTED,
        justify="left",
        size=10,
    ).pack(fill="x")

    def load():
        path = filedialog.askopenfilename(
            parent=dialog, filetypes=[("相機設定", "*.json")]
        )
        if not path:
            return
        try:
            values = profile(path).values
        except ValueError as exc:
            messagebox.showerror("設定檔無法使用", str(exc), parent=dialog)
            return
        mode.set("manual")
        populate(values)

    def apply():
        try:
            result = (
                manual([e.get() for e in fields])
                if mode.get() == "manual"
                else profile(mode.get())
            )
        except ValueError as exc:
            messagebox.showerror("請檢查輸入值", str(exc), parent=dialog)
            return
        save(result)
        dialog.destroy()

    actions = tk.Frame(dialog, bg="white")
    actions.pack(fill="x", pady=(20, 0))
    button(actions, "匯入 JSON", load).pack(side="left")
    button(actions, "套用設定", apply, True).pack(side="right")


class Desktop:
    def __init__(self, root):
        self.root = root
        root.title("一鍵建圖  |  A Click A Map")
        root.configure(bg=BG)
        root.minsize(720, 610)
        root.geometry("860x730")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.inputs = {}
        self.process = None
        self.base = Path.home() / "ACAM_Maps"
        self.output = None
        self.controls = []
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Treeview", font=(FONT, 10), rowheight=32, background="white", borderwidth=0
        )
        style.configure(
            "Treeview.Heading",
            font=(FONT, 10, "bold"),
            foreground=INK,
            background="#edf4f3",
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", "#bde3de")],
            foreground=[("selected", INK)],
        )
        style.configure(
            "Horizontal.TProgressbar",
            background=TEAL,
            troughcolor="#deebea",
            borderwidth=0,
        )
        header = tk.Frame(root, bg=INK, padx=28, pady=17)
        header.pack(fill="x")
        label(header, "一鍵建圖", 20, True, "white").pack(side="left")
        label(
            header,
            "影片轉 3D 地圖    /    自動驗證定位    /    匯出 ZIP",
            10,
            color="#c3e3dd",
        ).pack(side="right")
        main = tk.Frame(root, bg=BG, padx=24, pady=15)
        main.pack(fill="both", expand=True)
        card = tk.Frame(main, bg="white", padx=18, pady=14)
        card.pack(fill="both", expand=True)
        bar = tk.Frame(card, bg="white")
        bar.pack(fill="x")
        self.count = label(bar, "1    選擇建圖影片", 13, True)
        self.count.pack(side="left")
        for caption, callback in [
            ("加入影片", self.pick),
            ("相機設定", self.calibrate),
            ("移除", self.remove),
        ]:
            control = button(bar, caption, callback, caption == "加入影片")
            control.pack(side="right", padx=(8, 0))
            self.controls.append(control)
        label(
            card,
            "可一次選多支影片。預設逐支估算相機，選取清單中的影片可改用 ANAFI 或自訂參數。",
            size=10,
            color=MUTED,
            wraplength=660,
            justify="left",
        ).pack(fill="x", pady=(6, 9))
        self.table = ttk.Treeview(
            card, columns=("name", "camera"), show="headings", height=5
        )
        self.table.heading("name", text="影片名稱", anchor="w")
        self.table.heading("camera", text="相機設定", anchor="w")
        self.table.column("name", width=380)
        self.table.column("camera", width=190)
        scroll = ttk.Scrollbar(card, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Double-Button-1>", lambda e: self.calibrate())
        destination = tk.Frame(main, bg="white", padx=18, pady=12)
        destination.pack(fill="x", pady=12)
        change = button(destination, "更換位置", self.choose)
        change.pack(side="right")
        self.controls.append(change)
        label(destination, "2    儲存位置", 12, True).pack(fill="x")
        self.path = label(
            destination, str(self.base), 10, color=MUTED, wraplength=515, justify="left"
        )
        self.path.pack(fill="x")
        self.status = label(
            main,
            "請加入有共同地標、拍攝時保持水平的影片。",
            11,
            True,
            wraplength=660,
            justify="left",
        )
        self.status.pack(fill="x", pady=(2, 8))
        self.progress = ttk.Progressbar(main, maximum=100)
        self.progress.pack(fill="x")
        bottom = tk.Frame(main, bg=BG)
        bottom.pack(fill="x", pady=(12, 0))
        self.go = button(bottom, "一鍵建圖並打包", self.start, True)
        self.go.pack(side="right")
        self.open_button = button(bottom, "開啟成果資料夾", self.open_folder)
        self.open_button.pack(side="right", padx=10)
        self.open_button.configure(state="disabled")
        self.timer = label(bottom, "所有影片只在本機處理", 10, color=MUTED)
        self.timer.pack(side="left")
        self.refresh()

    def pick(self):
        paths = filedialog.askopenfilenames(
            title="加入影片",
            filetypes=[
                ("影片", "*.mp4 *.MP4 *.mov *.MOV *.avi *.mkv *.m4v *.mts"),
                ("全部檔案", "*"),
            ],
        )
        self.add(paths)

    def add(self, paths):
        for name in paths:
            self.inputs.setdefault(Path(name).resolve(), Calibration())
        self.refresh()

    def refresh(self):
        self.table.delete(*self.table.get_children())
        for i, (path, camera) in enumerate(self.inputs.items()):
            self.table.insert("", "end", iid=str(i), values=(path.name, camera.label))
        self.count.configure(text=f"1    建圖影片（{len(self.inputs)}）")
        self.go.configure(state="normal" if self.inputs else "disabled")
        for control in self.controls[1:3]:
            control.configure(state="normal" if self.inputs else "disabled")

    def selected(self):
        items = list(self.inputs)
        return [items[int(i)] for i in self.table.selection()]

    def remove(self):
        selected = self.selected()
        if not selected:
            messagebox.showinfo(
                "移除影片", "請先點選要從清單移除的影片。原始檔案會保留。"
            )
        for item in selected:
            del self.inputs[item]
        self.refresh()

    def calibrate(self):
        if self.process or not self.inputs:
            return
        chosen = self.selected()
        if not chosen and len(self.inputs) > 1:
            messagebox.showinfo(
                "相機設定", "請先選取需要設定的影片，按住 Ctrl 可選多支。"
            )
            return
        chosen = chosen or list(self.inputs)

        def save(camera):
            self.inputs.update(dict.fromkeys(chosen, camera))
            self.refresh()

        edit_camera(self.root, self.inputs[chosen[0]], save)

    def choose(self):
        path = filedialog.askdirectory(title="儲存位置（每次建圖會自動建立新資料夾）")
        if path:
            self.base = Path(path)
            self.path.configure(text=path)

    def open_folder(self):
        try:
            if os.name == "nt":
                os.startfile(self.output)
            else:
                subprocess.Popen(["xdg-open", str(self.output)])
        except OSError:
            messagebox.showinfo("成果位置", str(self.output))

    def start(self):
        if self.process:
            self.cancel()
            return
        ctx = mp.get_context("spawn")
        self.output = self.base / datetime.now().strftime("map_%Y%m%d_%H%M%S_%f")
        try:
            self.output.mkdir(parents=True)
            self.work = tempfile.TemporaryDirectory(dir=self.output)
            self.receive, sender = ctx.Pipe(duplex=False)
            self.process = ctx.Process(
                target=worker,
                args=(
                    list(self.inputs),
                    list(self.inputs.values()),
                    self.output,
                    self.work.name,
                    sender.send,
                ),
            )
            self.process.start()
            sender.close()
        except (OSError, RuntimeError) as exc:
            self.process = None
            messagebox.showerror("無法開始", explain(exc))
            return
        self.started = time.monotonic()
        self.result = None
        self.progress["value"] = 0
        self.status.configure(text="正在檢查影片與可用記憶體…", fg=INK)
        for control in [*self.controls, self.open_button]:
            control.configure(state="disabled")
        self.go.configure(text="停止建圖")
        self.root.after(150, self.poll)

    def poll(self):
        # Check process state first so a result arriving at exit is always drained.
        alive = self.process.is_alive()
        try:
            while self.receive.poll():
                kind, amount, text = self.receive.recv()
                if kind == "progress":
                    self.progress["value"] = amount
                    self.status.configure(text=f"{amount}%    {text}")
                else:
                    self.result = (kind, text)
        except (EOFError, OSError):
            pass
        seconds = int(time.monotonic() - self.started)
        self.timer.configure(text=f"已用 {seconds // 60} 分 {seconds % 60:02} 秒")
        if alive:
            self.root.after(150, self.poll)
            return
        self.process.join()
        code = self.process.exitcode
        self.process = None
        self.receive.close()
        self.work.cleanup()
        for control in [*self.controls, self.open_button]:
            control.configure(state="normal")
        self.go.configure(text="一鍵建圖並打包")
        if not self.result:
            message = f"處理程序意外中止（代碼 {code}），原因尚未確定。請檢查可用記憶體與磁碟空間，或分批重試。"
            self.result = ("error", self.status["text"] + "\n" + message)
        kind, text = self.result
        if kind == "done":
            self.progress["value"] = 100
            self.status.configure(
                text="地圖已儲存  ·  " + text.splitlines()[0], fg=TEAL
            )
            messagebox.showinfo("建圖完成", text + "\n\n" + str(self.output))
        else:
            self.status.configure(text=text, fg="#943d25")
            if kind == "error":
                messagebox.showerror("建圖未完成", text)

    def cancel(self):
        if not messagebox.askyesno(
            "停止建圖", "要停止這次建圖嗎？原始影片不會被更動。"
        ):
            return False
        if not self.process:
            return True
        self.process.terminate()
        self.process.join()
        self.result = ("cancelled", "已停止建圖，原始影片已保留。")
        return True

    def close(self):
        if self.process:
            if not self.cancel():
                return
            self.work.cleanup()
        self.root.destroy()


def start():
    root = tk.Tk()
    Desktop(root)
    root.mainloop()
