# -*- coding: utf-8 -*-
"""Minimal tkinter desktop front-end.

Read-only refresh is the default action. The Apply and Restore buttons always
open a confirmation dialog before calling the write path, and every write is
backed up by the engine.
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .backup import find_baseline
from .config import RECIPES_DIR, discover_exe
from .engine import READY, apply_plan, build_plan, restore
from .recipes import RecipeError, load_recipes


class App:
    def __init__(self, root: tk.Tk, exe_arg: str | None, recipes_arg: str | None):
        self.root = root
        self.exe_arg = exe_arg
        self.recipes_arg = recipes_arg
        self.enabled_overrides: dict[str, bool] = {}
        self.plan = None
        self.rs = None
        self.exe: Path | None = None
        self.data = b""

        root.title(f"agy-prompt-patcher {__version__}")
        root.geometry("1080x720")
        root.minsize(900, 600)

        top = ttk.Frame(root, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="二进制：").grid(row=0, column=0, sticky="w")
        self.exe_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.exe_var, width=88).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(top, text="浏览", command=self.pick_exe).grid(row=0, column=2, padx=2)
        ttk.Button(top, text="刷新(只读)", command=self.refresh).grid(row=0, column=3, padx=2)

        ttk.Label(top, text="规则集：").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.recipe_var = tk.StringVar()
        self.recipe_box = ttk.Combobox(top, textvariable=self.recipe_var, width=60, state="readonly")
        self.recipe_box.grid(row=1, column=1, sticky="w", padx=4, pady=(8, 0))
        self.recipe_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        ttk.Button(top, text="重载规则集", command=self.load_recipe_list).grid(row=1, column=2, padx=2, pady=(8, 0))

        self.info_var = tk.StringVar(value="尚未扫描")
        ttk.Label(top, textvariable=self.info_var, foreground="#555").grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))

        mid = ttk.Frame(root, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        cols = ("on", "id", "group", "status", "offset", "length", "note")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        headings = {
            "on": ("启用", 56), "id": ("规则 ID", 260), "group": ("分组", 130),
            "status": ("状态", 100), "offset": ("偏移", 110),
            "length": ("槽长", 70), "note": ("说明", 300),
        }
        for c in cols:
            self.tree.heading(c, text=headings[c][0])
            self.tree.column(c, width=headings[c][1], anchor="w")
        vs = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.on_tree_click)
        self.tree.tag_configure("ready", foreground="#0a6b3d")
        self.tree.tag_configure("bad", foreground="#b3261e")
        self.tree.tag_configure("muted", foreground="#777")

        bottom = ttk.Frame(root, padding=10)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="预览计划(只读)", command=self.preview).pack(side="left", padx=3)
        ttk.Button(bottom, text="应用补丁", command=self.apply).pack(side="left", padx=3)
        ttk.Button(bottom, text="还原出厂", command=self.restore).pack(side="left", padx=3)
        ttk.Button(bottom, text="备份列表", command=self.backups).pack(side="left", padx=3)
        self.summary_var = tk.StringVar(value="")
        ttk.Label(bottom, textvariable=self.summary_var).pack(side="right", padx=6)

        logf = ttk.LabelFrame(root, text="日志", padding=6)
        logf.pack(fill="x", padx=10, pady=(0, 10))
        self.log = tk.Text(logf, height=9, wrap="word")
        self.log.pack(fill="x")
        self.log.configure(state="disabled")

        self.load_recipe_list()
        exe = discover_exe(exe_arg)
        self.exe_var.set(str(exe) if exe else "")
        self.refresh()

    # ------------------------------------------------------------------ helpers
    def say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def pick_exe(self) -> None:
        p = filedialog.askopenfilename(title="选择 language_server 二进制")
        if p:
            self.exe_var.set(p)
            self.exe_arg = p
            self.refresh()

    def load_recipe_list(self) -> None:
        files = sorted(RECIPES_DIR.glob("*.json"))
        names = [p.name for p in files]
        self.recipe_box["values"] = names
        if self.recipes_arg:
            self.recipe_var.set(Path(self.recipes_arg).name)
        elif files and not self.recipe_var.get():
            default_name = "2.31.2.json" if "2.31.2.json" in names else files[-1].name
            self.recipe_var.set(default_name)

    def selected_recipe_path(self) -> Path:
        if self.recipes_arg:
            return Path(self.recipes_arg)
        return RECIPES_DIR / self.recipe_var.get()

    # ------------------------------------------------------------------ read only
    def refresh(self) -> None:
        try:
            exe = discover_exe(self.exe_arg or self.exe_var.get() or None)
            if exe is None:
                self.info_var.set("找不到二进制，请手动选择")
                return
            self.exe = exe
            self.data = exe.read_bytes()
            self.rs = load_recipes(self.selected_recipe_path())
            for r in self.rs.recipes:
                if r.id in self.enabled_overrides:
                    r.enabled = self.enabled_overrides[r.id]
            self.plan = build_plan(exe, self.data, self.rs)
        except (OSError, RecipeError) as e:
            self.info_var.set(f"错误：{e}")
            self.say(f"[X] {e}")
            return

        self.info_var.set(
            f"版本 {self.plan.product_version} · {self.plan.exe_size} B · "
            f"{self.plan.slot_count} 槽 · SHA256 {self.plan.exe_sha256[:16]}…"
        )
        for item in self.tree.get_children():
            self.tree.delete(item)
        for a in self.plan.actions:
            r = next((x for x in self.rs.recipes if x.id == a.recipe_id), None)
            on = "☑" if (r and r.enabled) else "☐"
            off = f"0x{a.offset:x}" if a.offset >= 0 else "-"
            tag = "ready" if a.status == READY else ("bad" if a.status in
                  ("TOO_LONG", "CONFLICT", "PLACEHOLDER", "ERROR") else "muted")
            self.tree.insert("", "end", iid=a.recipe_id + "#" + str(len(self.tree.get_children())),
                             values=(on, a.recipe_id, a.group, a.status, off,
                                     a.length or "-", a.message or a.title), tags=(tag,))
        c = self.plan.counts()
        self.summary_var.set("  ".join(f"{k}:{v}" for k, v in sorted(c.items())))
        self.say(f"[刷新] {len(self.plan.actions)} 条动作，READY {len(self.plan.ready)}，阻断 {len(self.plan.blocking)}")

    def on_tree_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        if self.tree.identify_column(event.x) != "#1":
            return
        row = self.tree.identify_row(event.y)
        if not row or not self.rs:
            return
        rid = self.tree.item(row, "values")[1]
        recipe = next((x for x in self.rs.recipes if x.id == rid), None)
        if recipe:
            recipe.enabled = not recipe.enabled
            self.enabled_overrides[rid] = recipe.enabled
            self.say(f"[切换] {rid} -> {'启用' if recipe.enabled else '停用'}")
            self.refresh()

    def preview(self) -> None:
        if not self.plan:
            return
        self.say("=" * 70)
        self.say("补丁计划预览（不写文件）")
        for a in self.plan.ready:
            self.say(f"  [{a.recipe_id}] @0x{a.offset:x} {a.length}B")
            self.say(f"    - {a.short_original}")
            self.say(f"    + {a.short_new}")
        self.say(f"合计 READY {len(self.plan.ready)} / 阻断 {len(self.plan.blocking)}")

    # ------------------------------------------------------------------ write paths
    def apply(self) -> None:
        if not self.plan or not self.exe:
            return
        if not self.plan.ready:
            messagebox.showinfo("无改动", "没有 READY 条目，无需写入。")
            return
        if self.plan.blocking:
            messagebox.showerror("存在阻断项", "先修正状态为 TOO_LONG / CONFLICT / PLACEHOLDER 的规则。")
            return
        if not messagebox.askyesno(
            "确认写入",
            f"即将写入 {len(self.plan.ready)} 条等长补丁到：\n{self.exe}\n\n"
            "会自动备份到 .agybak/，并逐条读回校验。\n"
            "请先完全退出 Antigravity。确认继续？",
        ):
            return
        self.say("[应用] 开始写入…")
        result = apply_plan(self.exe, self.data, self.plan, confirm=True)
        for m in result.messages:
            self.say("  " + m)
        if result.ok:
            messagebox.showinfo("完成", f"{result.written} 条补丁已写入并校验通过。\n备份 {result.backup_id}")
        else:
            messagebox.showerror("失败", "\n".join(result.messages))
        self.refresh()

    def restore(self) -> None:
        if not self.exe:
            return
        bl = find_baseline(self.exe)
        bid = bl.id if bl is not None else None
        prompt = (f"将二进制还原为出厂基线 ({bid})：\n{self.exe}\n\n确认继续？"
                  if bid else f"从最近备份还原：\n{self.exe}\n\n确认继续？")
        if not messagebox.askyesno("确认还原", prompt):
            return
        ok, msg = restore(self.exe, bid, confirm=True)
        self.say(("  [✓] " if ok else "  [X] ") + msg)
        self.refresh()

    def backups(self) -> None:
        from .backup import list_backups
        if not self.exe:
            return
        items = list_backups(self.exe)
        self.say(f"[备份] 共 {len(items)} 份")
        for b in items:
            self.say(f"  {b.id}  {b.created[:19]}  {b.size}B  {b.patches} 条补丁")


def launch(exe: str | None = None, recipes: str | None = None) -> None:
    root = tk.Tk()
    App(root, exe, recipes)
    root.mainloop()
