# -*- coding: utf-8 -*-
"""归位 · 桌面收纳盒 —— 原生 Windows 桌面应用（Tkinter）。"""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox

from PIL import Image, ImageTk

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from core import COLORS, COLOR_KEYS, MAX_BOX_NAME, Organizer, OrganizerError, TYPE_GROUPS, blend  # noqa: E402

APP_TITLE = "归位 · 桌面收纳盒"

# 暖纸色主题
PAPER = "#f2ede2"
CARD = "#fffdf8"
INBOX_BG = "#f8f2e7"
INK = "#27261f"
INK2 = "#5d594d"
INK3 = "#857f70"
MUTED = "#908978"
LINE = "#e4dccb"
LINE2 = "#d4c9b5"
ACCENT = "#c6502f"
ACCENT_DARK = "#a44022"
SOFT_ACCENT = "#f6e5db"
GREEN = "#62826a"
DARK = "#27261f"

TILE_H = 94
ICON_PX = 46

TYPE_FALLBACK = {
    "doc": ("#e7eaf4", "#53628f", "文"),
    "image": ("#f5ead2", "#a0782e", "图"),
    "folder": ("#f6e7c9", "#a57a2c", "夹"),
    "shortcut": ("#f6e3da", "#b95636", "链"),
    "app": ("#f6e3da", "#b95636", "程"),
    "archive": ("#efe3f0", "#8b5c86", "包"),
    "file": ("#e8e8e0", "#74736a", "档"),
}

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def rounded_points(x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 6) -> list[float]:
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts: list[float] = []
    corners = [
        (x2 - r, y1 + r, -90),
        (x2 - r, y2 - r, 0),
        (x1 + r, y2 - r, 90),
        (x1 + r, y1 + r, 180),
    ]
    for cx, cy, start in corners:
        for i in range(steps + 1):
            ang = math.radians(start + 90.0 * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def ellipsize(text: str, font: tkfont.Font, max_width: float) -> str:
    if font.measure(text) <= max_width:
        return text
    out = text
    while out and font.measure(out + "…") > max_width:
        out = out[:-1]
    return (out.rstrip() + "…") if out else "…"


def parse_args(argv: list[str]) -> dict:
    options = {"data_dir": None, "desktop": None, "no_icons": False, "allow_multiple": False}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--data-dir" and i + 1 < len(argv):
            options["data_dir"] = argv[i + 1]
            i += 2
        elif arg == "--desktop" and i + 1 < len(argv):
            options["desktop"] = argv[i + 1]
            i += 2
        elif arg == "--no-icons":
            options["no_icons"] = True
            i += 1
        elif arg == "--allow-multiple":
            options["allow_multiple"] = True
            i += 1
        else:
            i += 1
    if not options["data_dir"]:
        options["data_dir"] = os.environ.get("GUIWEI_DATA_DIR") or str(APP_DIR / "data")
    if not options["desktop"]:
        options["desktop"] = os.environ.get("GUIWEI_DESKTOP") or None
    return options


class GuiweiApp:
    def __init__(self, root: tk.Tk, options: dict):
        self.root = root
        self.options = options
        self.data_dir = Path(options["data_dir"])
        self.core = Organizer(self.data_dir, options.get("desktop"))
        self.query = ""
        self.W, self.H = 1420, 900
        self.layout: dict = {}
        self.inbox_scroll = 0
        self.right_scroll = 0
        self.inbox_scroll_max = 0
        self.right_scroll_max = 0
        self._photos: dict = {}
        self._wrap_cache: dict = {}
        self.tag_to_item: dict[str, str] = {}
        self._box_hit_root: dict[str, tuple[float, float, float, float]] = {}
        self.drag_candidate = None
        self.drag_item = None
        self.drag_ghost = None
        self.drop_target = None
        self._last_click = (None, 0.0, 0, 0)
        self._modal = None
        self._toast_after = None
        self._toast_token = None
        self._toast_undo_rect = None
        self._toast_w = 0
        self._toast_h = 0
        self._resize_job = None
        self._icon_thread = None
        self._icon_failed: set[str] = set()
        self._icon_inflight: set[str] = set()
        self._inbox_list_size = (320, 400)
        self._closing = False
        self._pending_render = False

        self._init_fonts()
        self._init_assets()

        root.configure(bg=PAPER)
        root.title(APP_TITLE)
        root.minsize(1150, 740)
        self.main = tk.Canvas(root, bg=PAPER, height=900, width=1420, highlightthickness=0, bd=0)
        self.main.place(x=0, y=0, width=1420, height=900)
        self.inbox_panel = tk.Canvas(root, bg=PAPER, highlightthickness=0, bd=0)
        self.inbox_list = tk.Canvas(self.inbox_panel, bg=INBOX_BG, highlightthickness=0, bd=0)
        self.right_panel = tk.Canvas(root, bg=PAPER, highlightthickness=0, bd=0)
        self.board = tk.Canvas(self.right_panel, bg=PAPER, highlightthickness=0, bd=0)
        self.toast = tk.Canvas(root, bg=PAPER, highlightthickness=0, bd=0)

        self.search_var = tk.StringVar(value="")
        self.search_var.trace_add("write", self._search_changed)
        self.search_entry = tk.Entry(
            root, textvariable=self.search_var, font=self.fonts["input"], relief="flat", bd=0,
            highlightthickness=0, bg=CARD, fg=INK, insertbackground=INK, selectbackground="#f0c9b8",
            selectforeground=INK, exportselection=False,
        )
        self.search_placeholder = tk.Label(
            root, text="找一找桌面上的东西…", bg=CARD, fg="#9e9787", font=self.fonts["input"],
            bd=0, padx=0, pady=0, cursor="xterm",
        )
        self.search_placeholder.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self.search_entry.bind("<Return>", self._search_enter)
        self.search_entry.bind("<Escape>", lambda e: (self.clear_search(), "break"))
        self.search_entry.bind("<FocusIn>", lambda e: self._update_placeholder())
        self.search_entry.bind("<FocusOut>", lambda e: self._update_placeholder())
        self._search_entry_box = (0, 0, 0, 0)

        self._bind_static_tags()
        self._bind_canvas_events()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Configure>", self._on_root_configure)
        root.bind_all("<Control-k>", self._focus_search)
        root.bind_all("<Control-K>", self._focus_search)

        try:
            self.core.scan()
        except Exception as exc:
            self.core.log_error(f"初始扫描失败：{exc}")
        root.update_idletasks()
        self.W = max(800, root.winfo_width())
        self.H = max(600, root.winfo_height())
        self.render_all()
        self._ensure_icons()
        self.root.after(1800, self._poll)

    # ---------- 字体与素材 ----------

    def _init_fonts(self) -> None:
        families = set(tkfont.families(self.root))
        serif = next((f for f in ("STZhongsong", "华文中宋", "STSong", "华文宋体", "SimSun", "宋体") if f in families), "SimSun")
        sans = next((f for f in ("Microsoft YaHei UI", "Microsoft YaHei", "DengXian", "Segoe UI") if f in families), "Segoe UI")
        num = "Georgia" if "Georgia" in families else sans
        mono = "Consolas" if "Consolas" in families else sans
        self.family = {"serif": serif, "sans": sans, "num": num, "mono": mono}

        def f(family: str, px: int, bold: bool = False) -> tkfont.Font:
            return tkfont.Font(root=self.root, family=family, size=-abs(px), weight="bold" if bold else "normal")

        self.fonts = {
            "seal": f(serif, 26),
            "brand": f(serif, 25),
            "brand_sub": f(sans, 9),
            "btn_dark": f(sans, 12, True),
            "btn_small": f(sans, 11, True),
            "btn_normal": f(sans, 12, True),
            "help_q": f(num, 17, True),
            "input": f(sans, 12),
            "mono": f(mono, 9, True),
            "date": f(sans, 10),
            "h1": f(serif, 36),
            "lede": f(sans, 12),
            "progress": f(sans, 11),
            "pct": f(num, 13, True),
            "inbox_h2": f(serif, 21),
            "small": f(sans, 10),
            "tiny": f(sans, 9),
            "count": f(num, 11, True),
            "mini_btn": f(sans, 11, True),
            "tile": f(sans, 11),
            "fb": f(sans, 16, True),
            "box_name": f(serif, 18),
            "box_count": f(sans, 10),
            "index": f(num, 12, True),
            "section": f(sans, 15, True),
            "text_btn": f(sans, 11),
            "onboard_title": f(serif, 29),
            "onboard_body": f(sans, 12),
            "kicker": f(mono, 9, True),
            "dialog_title": f(serif, 25),
            "dialog_kicker": f(mono, 9, True),
            "field_label": f(sans, 11, True),
            "field_error": f(sans, 11),
            "swatch": f(sans, 11),
            "row": f(sans, 12, True),
            "row_small": f(sans, 10),
            "toast": f(sans, 11),
            "foot": f(sans, 9),
            "placeholder_title": f(sans, 13, True),
            "placeholder_body": f(sans, 10),
            "empty_title": f(serif, 22),
        }

    def _init_assets(self) -> None:
        try:
            self.root.iconbitmap(default=str(APP_DIR / "assets" / "app.ico"))
        except Exception:
            pass
        try:
            self._app_photo = ImageTk.PhotoImage(Image.open(APP_DIR / "assets" / "app.png").resize((64, 64), Image.LANCZOS))
            self.root.iconphoto(True, self._app_photo)
        except Exception:
            self._app_photo = None
        try:
            ob = Image.open(APP_DIR / "assets" / "onboarding.png").convert("RGBA")
            ob = ob.resize((220, 202), Image.LANCZOS)
            self._onboard_photo = ImageTk.PhotoImage(ob)
        except Exception:
            self._onboard_photo = None

    # ---------- 小工具 ----------

    def _rr(self, canvas: tk.Canvas, x1, y1, x2, y2, r, *, fill, outline="", width=1, tags=()):
        pts = rounded_points(x1, y1, x2, y2, r)
        return canvas.create_polygon(pts, fill=fill, outline=outline or "", width=width if outline else 0, tags=tags)

    def _tags_at(self, canvas: tk.Canvas, x: float, y: float) -> tuple:
        items = canvas.find_overlapping(x - 1, y - 1, x + 1, y + 1)
        if not items:
            return ()
        return canvas.gettags(items[-1])

    def _matches(self, item) -> bool:
        q = self.query.strip().casefold()
        if not q:
            return True
        hay = f"{item.title}\n{item.name}\n{item.type_label}\n{item.ext}".casefold()
        return q in hay

    def _visible_inbox_items(self):
        assigned = self.core.assigned_ids()
        return [item for item in self.core.items if item.id not in assigned and self._matches(item)]

    def _calc_layout(self) -> dict:
        W, H = self.W, self.H
        pad = 30
        top = 84
        left_w = 352
        right_x = pad + left_w + 26
        right_w = max(460, W - right_x - pad)
        right_y = top
        right_h = max(360, H - right_y - 22)
        h1_y = top + 30
        lede_y = h1_y + 94
        progress_y = lede_y + 60
        inbox_y = progress_y + 46
        inbox_h = max(300, H - inbox_y - 18)

        new_w = 128
        x2 = W - pad
        new_x1 = x2 - new_w
        help_x2 = new_x1 - 10
        help_x1 = help_x2 - 40
        search_x2 = help_x1 - 10
        search_x1 = search_x2 - 326
        return {
            "pad": pad, "top": top, "left_x": pad, "left_w": left_w, "h1_y": h1_y,
            "eyebrow_y": top + 10, "lede_y": lede_y, "progress_y": progress_y,
            "inbox_x": pad, "inbox_y": inbox_y, "inbox_w": left_w, "inbox_h": inbox_h,
            "right_x": right_x, "right_y": right_y, "right_w": right_w, "right_h": right_h,
            "board_w": right_w, "board_h": right_h - 56,
            "new_x1": new_x1, "new_x2": x2, "help_x1": help_x1, "help_x2": help_x2,
            "search": (search_x1, 17, search_x2, 59),
        }

    # ---------- 主渲染 ----------

    def render_all(self) -> None:
        if self._closing:
            return
        W = max(900, self.root.winfo_width())
        H = max(600, self.root.winfo_height())
        self.W, self.H = W, H
        L = self._calc_layout()
        self.layout = L
        self.main.place(x=0, y=0, width=W, height=H)
        self.main.delete("all")
        self.tag_to_item = {}
        self._draw_main(L)
        self.inbox_panel.place(x=L["inbox_x"], y=L["inbox_y"], width=L["inbox_w"], height=L["inbox_h"])
        self.right_panel.place(x=L["right_x"], y=L["right_y"], width=L["right_w"], height=L["right_h"])
        self._render_inbox()
        self._render_right()
        self._position_search_widgets(L)
        self._position_toast()

    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self.core.save_state()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        if event.width == self.W and event.height == self.H:
            return
        self.W, self.H = event.width, event.height
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.root.after(40, self._after_resize)

    def _after_resize(self) -> None:
        self._resize_job = None
        if not self._closing:
            self.render_all()

    def _draw_main(self, L: dict) -> None:
        c = self.main
        left_x = L["left_x"]
        left_w = L["left_w"]
        # 印章与品牌字样
        self._rr(c, 30, 16, 74, 60, 13, fill=ACCENT)
        c.create_text(52, 39, text="归", font=self.fonts["seal"], fill="#fff8ea")
        c.create_text(86, 17, text="归位", font=self.fonts["brand"], fill=INK, anchor="nw")
        c.create_text(88, 52, text="GUIWEI · 桌面收纳盒", font=self.fonts["brand_sub"], fill=MUTED, anchor="nw")

        # 顶栏按钮
        nx1, nx2 = L["new_x1"], L["new_x2"]
        self._rr(c, nx1, 16, nx2, 58, 21, fill=INK, tags=("btn_new",))
        c.create_text((nx1 + nx2) / 2, 37, text="＋ 新建收纳盒", font=self.fonts["btn_dark"], fill="#fbf6ee", tags=("btn_new",))
        hx1, hx2 = L["help_x1"], L["help_x2"]
        c.create_oval(hx1, 17, hx2, 57, fill=CARD, outline=LINE2, width=1, tags=("btn_help",))
        c.create_text((hx1 + hx2) / 2, 37, text="?", font=self.fonts["help_q"], fill=INK2, tags=("btn_help",))
        sx1, sy1, sx2, sy2 = L["search"]
        self._rr(c, sx1, sy1, sx2, sy2, 21, fill=CARD, outline=LINE2, width=1)
        # 放大镜
        c.create_oval(sx1 + 15, 30, sx1 + 26, 41, outline=INK3, width=1.7)
        c.create_line(sx1 + 24.5, 39.5, sx1 + 30, 45, fill=INK3, width=1.7, capstyle="round")
        if self.query:
            c.create_oval(sx2 - 32, 28, sx2 - 14, 46, fill="#ece4d7", outline="", tags=("search_clear",))
            c.create_text(sx2 - 23, 36.7, text="×", font=self.fonts["btn_small"], fill=INK2, tags=("search_clear",))

        # 左侧引语
        ey = L["eyebrow_y"]
        c.create_line(left_x, ey + 6, left_x + 22, ey + 6, fill=ACCENT, width=2, capstyle="round")
        c.create_text(left_x + 31, ey - 1, text="DESKTOP, IN ORDER", font=self.fonts["mono"], fill=INK3, anchor="nw")
        now = datetime.now()
        c.create_text(left_x + left_w - 2, ey - 1, text=f"{now.month:02d}.{now.day:02d} · {WEEKDAYS[now.weekday()]}",
                      font=self.fonts["date"], fill=INK3, anchor="ne")

        h1y = L["h1_y"]
        c.create_text(left_x, h1y, text="桌面上的，", font=self.fonts["h1"], fill=INK, anchor="nw")
        c.create_text(left_x, h1y + 48, text="都各归其位", font=self.fonts["h1"], fill=INK, anchor="nw")
        w_second = self.fonts["h1"].measure("都各归其位")
        c.create_text(left_x + w_second - 2, h1y + 48, text="。", font=self.fonts["h1"], fill=ACCENT, anchor="nw")
        lede_y = L["lede_y"]
        c.create_text(left_x, lede_y, text="拖一张卡片进盒子，文件还留在原处。", font=self.fonts["lede"], fill=INK2, anchor="nw")
        c.create_text(left_x, lede_y + 21, text="桌面清爽了，找东西也更快。", font=self.fonts["lede"], fill=INK2, anchor="nw")

        total = len(self.core.items)
        assigned = self.core.assigned_count()
        pct = round(assigned * 100 / total) if total else 0
        py = L["progress_y"]
        c.create_text(left_x, py, text=f"已归位  {assigned} / {total} 项", font=self.fonts["progress"], fill=INK2, anchor="nw")
        c.create_text(left_x + left_w - 2, py - 1, text=f"{pct}%", font=self.fonts["pct"], fill=ACCENT, anchor="ne")
        bar_y = py + 28
        self._rr(c, left_x, bar_y, left_x + left_w - 2, bar_y + 5, 2.5, fill="#e6ded0")
        if pct > 0:
            fill_w = max(5.0, (left_w - 2) * pct / 100.0)
            self._rr(c, left_x, bar_y, left_x + fill_w, bar_y + 5, 2.5, fill=ACCENT)
        c.create_text(self.W - 30, self.H - 10, text="归位 · 桌面收纳盒　原生桌面版", font=self.fonts["foot"], fill=MUTED, anchor="se")

    def _position_search_widgets(self, L: dict) -> None:
        sx1, sy1, sx2, sy2 = L["search"]
        ex, ey = sx1 + 36, sy1 + 8
        ew, eh = max(90, sx2 - sx1 - 36 - 34), 26
        self._search_entry_box = (ex, ey, ew, eh)
        self.search_entry.place(x=ex, y=ey, width=ew, height=eh)
        self.search_entry.lift()
        self._update_placeholder()

    def _update_placeholder(self) -> None:
        try:
            if self.query == "" and self.root.focus_get() is not self.search_entry:
                ex, ey, ew, eh = self._search_entry_box
                self.search_placeholder.place(x=ex + 1, y=ey + eh // 2, anchor="w")
                self.search_placeholder.lift()
            else:
                self.search_placeholder.place_forget()
        except Exception:
            pass

    # ---------- 待归位 ----------

    def _render_inbox(self) -> None:
        L = self.layout
        self._draw_inbox_panel()
        lw = max(120, L["inbox_w"] - 24)
        lh = max(80, L["inbox_h"] - 78 - 36)
        self._inbox_list_size = (lw, lh)
        self.inbox_list.place(x=12, y=78, width=lw, height=lh)
        self._draw_inbox_list()

    def _draw_inbox_panel(self) -> None:
        L = self.layout
        c = self.inbox_panel
        w, h = L["inbox_w"], L["inbox_h"]
        c.delete("all")
        hot = self.drop_target == "inbox"
        # 面板
        self._rr(c, 1, 1, w - 2, h - 2, 24, fill=INBOX_BG, outline=(ACCENT if hot else "#d7ccb8"), width=(2 if hot else 1))
        c.create_text(20, 27, text="待归位", font=self.fonts["inbox_h2"], fill=INK, anchor="w")
        tw = self.fonts["inbox_h2"].measure("待归位")
        items = self._visible_inbox_items()
        label = str(len(items))
        pw = max(24, self.fonts["count"].measure(label) + 14)
        px = 20 + tw + 9
        self._rr(c, px, 16, px + pw, 38, 11, fill="#ece4d4")
        c.create_text(px + pw / 2, 26.5, text=label, font=self.fonts["count"], fill=INK2)

        # 按类型归位按钮
        total = len(self.core.items)
        unassigned_total = total - self.core.assigned_count()
        enabled = total > 0 and unassigned_total > 0
        bw = 118
        bx2 = w - 14
        bx1 = bx2 - bw
        self._rr(c, bx1, 14, bx2, 44, 15, fill=("#f5e3d9" if enabled else "#efe9de"), outline=("#e7c4b4" if enabled else LINE), width=1, tags=("btn_organize",))
        c.create_text((bx1 + bx2) / 2, 28.5, text="按类型归位", font=self.fonts["mini_btn"],
                      fill=(ACCENT_DARK if enabled else "#b3ab9b"), tags=("btn_organize",))
        hint = "只显示待归位里与搜索匹配的卡片。" if self.query else "按住卡片，拖进右侧的收纳盒。"
        c.create_text(20, 59, text=hint, font=self.fonts["small"], fill=MUTED, anchor="w")
        c.create_text(20, h - 20, text="只记归盒位置，不动桌面文件。", font=self.fonts["tiny"], fill=MUTED, anchor="w")

    def _draw_inbox_list(self) -> None:
        c = self.inbox_list
        lw, lh = self._inbox_list_size
        c.delete("all")
        items = self._visible_inbox_items()
        cols = 3
        col_w = (lw - 4) // cols
        rows = (len(items) + cols - 1) // cols if items else 0
        content_h = rows * TILE_H + 6
        self.inbox_scroll_max = max(0, content_h - lh)
        self.inbox_scroll = min(self.inbox_scroll, self.inbox_scroll_max)
        if items:
            for idx, item in enumerate(items):
                row, col = divmod(idx, cols)
                top = -self.inbox_scroll + row * TILE_H
                if top + TILE_H < -4 or top > lh + 4:
                    continue
                self._draw_tile(c, item, 2 + col * col_w, top, col_w - 2, TILE_H, INBOX_BG)
        else:
            self._draw_inbox_placeholder(lw, lh)
        if self.inbox_scroll_max > 0:
            self._draw_scrollbar(c, lw, lh, content_h, self.inbox_scroll, self.inbox_scroll_max)

    def _draw_inbox_placeholder(self, lw: int, lh: int) -> None:
        c = self.inbox_list
        total = len(self.core.items)
        cx = lw // 2
        cy = lh // 2 - 24
        if total > 0 and not self.query:
            # 已清空：浅绿圆 + 对勾
            c.create_oval(cx - 22, cy - 22, cx + 22, cy + 22, fill="#e7efe6", outline="")
            c.create_line(cx - 8, cy, cx - 2, cy + 6, cx + 9, cy - 6, fill=GREEN, width=2.2, capstyle="round", joinstyle="round")
            c.create_text(cx, cy + 42, text="待归位已经清空", font=self.fonts["placeholder_title"], fill=INK2)
            c.create_text(cx, cy + 65, text="新放到桌面的东西，会自动出现在这里。", font=self.fonts["placeholder_body"], fill=MUTED)
        elif total == 0:
            c.create_text(cx, cy, text="桌面上没有发现项目", font=self.fonts["placeholder_title"], fill=INK2)
            c.create_text(cx, cy + 26, text="把文件或快捷方式放到桌面后，这里会自动出现。", font=self.fonts["placeholder_body"], fill=MUTED)
        else:
            c.create_text(cx, cy, text="待归位里没有匹配项", font=self.fonts["placeholder_title"], fill=INK2)
            c.create_text(cx, cy + 26, text="去右侧的收纳盒里找找，或者换个关键词。", font=self.fonts["placeholder_body"], fill=MUTED)

    def _draw_scrollbar(self, c: tk.Canvas, w: int, h: int, content_h: int, scroll: int, scroll_max: int) -> None:
        if scroll_max <= 0:
            return
        thumb_h = max(26.0, h * h / max(1, content_h))
        top = 4 + (scroll / scroll_max) * max(1.0, h - 8 - thumb_h)
        self._rr(c, w - 6, top, w - 2, top + thumb_h, 2, fill="#cbbfa9")

    def _draw_tile(self, c: tk.Canvas, item, x: float, top: float, w: float, h: float, bg: str) -> None:
        tag = "it_" + hashlib.md5(item.id.encode("utf-8")).hexdigest()[:12]
        self.tag_to_item[tag] = item.id
        tags = (tag,)
        self._rr(c, x + 1, top + 1, x + w - 1, top + h - 1, 14, fill=bg, outline="", tags=tags)
        cx = x + w / 2
        iy = top + 4
        photo = self.get_photo(item)
        if photo is not None:
            c.create_image(cx, iy + ICON_PX / 2, image=photo, tags=tags)
        else:
            fb = TYPE_FALLBACK.get(item.kind, TYPE_FALLBACK["file"])
            self._rr(c, cx - ICON_PX / 2, iy, cx + ICON_PX / 2, iy + ICON_PX, 12, fill=fb[0], tags=tags)
            c.create_text(cx, iy + ICON_PX / 2, text=fb[2], font=self.fonts["fb"], fill=fb[1], tags=tags)
        key = (item.title, int(w))
        wrapped = self._wrap_cache.get(key)
        if wrapped is None:
            wrapped = self._wrap_two(item.title, self.fonts["tile"], max(30, int(w) - 8))
            self._wrap_cache[key] = wrapped
        c.create_text(cx, iy + ICON_PX + 5, text=wrapped, font=self.fonts["tile"], fill=INK,
                      anchor="n", justify="center", tags=tags, width=max(30, int(w) - 4))

    def _wrap_two(self, text: str, font: tkfont.Font, max_width: float) -> str:
        text = text.strip()
        if font.measure(text) <= max_width:
            return text
        lines = [""]
        overflow = False
        for ch in text:
            if font.measure(lines[-1] + ch) <= max_width:
                lines[-1] += ch
            else:
                if len(lines) == 2:
                    overflow = True
                    break
                lines.append(ch)
        if overflow and len(lines) == 2:
            second = lines[1]
            while second and font.measure(second + "…") > max_width:
                second = second[:-1]
            lines[1] = second.rstrip() + "…"
        elif len(lines) == 1 and font.measure(lines[0]) > max_width:
            return ellipsize(text, font, max_width)
        return "\n".join(lines)

    def get_photo(self, item):
        path = self.core.icon_path_for(item)
        if not path.is_file():
            return None
        key = (str(path), ICON_PX)
        photo = self._photos.get(key)
        if photo is not None:
            return photo
        try:
            img = Image.open(path).convert("RGBA").resize((ICON_PX, ICON_PX), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self._photos[key] = photo
            return photo
        except Exception:
            return None

    # ---------- 右侧收纳区 ----------

    def _render_right(self) -> None:
        L = self.layout
        c = self.right_panel
        w, h = L["right_w"], L["right_h"]
        c.delete("all")
        c.create_text(2, 27, text="收纳盒", font=self.fonts["section"], fill=INK, anchor="w")
        tw = self.fonts["section"].measure("收纳盒")
        boxes = self.core.state["boxes"]
        label = str(len(boxes))
        pw = max(24, self.fonts["count"].measure(label) + 14)
        px = 2 + tw + 10
        self._rr(c, px, 16, px + pw, 38, 11, fill="", outline=LINE2, width=1)
        c.create_text(px + pw / 2, 26.5, text=label, font=self.fonts["count"], fill=INK3)
        filtered_total = sum(1 for it in self.core.items if self._matches(it))
        if self.query:
            shown = self.query.strip()
            if len(shown) > 16:
                shown = shown[:16] + "…"
            c.create_text(w - 6, 27, text=f"「{shown}」· 找到 {filtered_total} 项", font=self.fonts["text_btn"], fill=INK2, anchor="e")
        elif boxes:
            all_collapsed = all(b["collapsed"] for b in boxes)
            c.create_text(w - 6, 27, text=("全部展开" if all_collapsed else "全部折叠"), font=self.fonts["text_btn"],
                          fill=INK2, anchor="e", tags=("btn_foldall",))
        self.board.place(x=0, y=56, width=w, height=max(100, h - 56))
        self._draw_board()

    def _draw_board(self) -> None:
        L = self.layout
        c = self.board
        w, h = L["board_w"], max(100, L["board_h"])
        c.delete("all")
        self._box_hit_root = {}
        boxes = self.core.state["boxes"]
        search_active = bool(self.query.strip())
        filtered_total = sum(1 for it in self.core.items if self._matches(it))

        if not boxes and not search_active:
            self.right_scroll = 0
            self.right_scroll_max = 0
            self._draw_onboarding(w, h)
            return
        if search_active and filtered_total == 0:
            self.right_scroll = 0
            self.right_scroll_max = 0
            self._draw_no_results(w)
            return
        if not boxes and search_active:
            self.right_scroll = 0
            self.right_scroll_max = 0
            self._draw_board_message(w, h, "匹配的项目都在左侧「待归位」里。", "可以先新建一个收纳盒，再把它们拖进来。")
            return

        cols = 3 if w >= 1120 else 2
        gap = 18
        col_w = (w - 12 - gap * (cols - 1)) // cols
        col_heights = [0] * cols
        planned = []
        for idx, box in enumerate(boxes):
            items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
            if search_active:
                items = [it for it in items if self._matches(it)]
                if not items:
                    continue
            collapsed = bool(box["collapsed"]) and not search_active
            if collapsed:
                ncols, tile_w, rows, box_h = 1, col_w - 26, 0, 56
            elif items:
                ncols = max(1, (col_w - 24) // 86)
                rows = (len(items) + ncols - 1) // ncols
                tile_w = (col_w - 24) / ncols
                box_h = 46 + rows * TILE_H + 12
            else:
                ncols, tile_w, rows, box_h = 1, col_w - 26, 0, 122
            col = idx % cols
            rel = col_heights[col]
            planned.append({"box": box, "idx": idx, "items": items, "collapsed": collapsed, "col": col,
                            "rel": rel, "h": box_h, "ncols": ncols, "tile_w": tile_w, "rows": rows})
            col_heights[col] += box_h + gap
        content_h = max(0, max(col_heights) - gap) if planned else 0
        self.right_scroll_max = max(0, content_h - h)
        self.right_scroll = min(self.right_scroll, self.right_scroll_max)
        board_x0 = L["right_x"]
        board_y0 = L["right_y"] + 56
        for p in planned:
            x0 = 2 + p["col"] * (col_w + gap)
            y0 = p["rel"] - self.right_scroll
            self._draw_box(c, p, x0, y0, col_w, h)
            self._box_hit_root[p["box"]["id"]] = (board_x0 + x0, board_y0 + y0, board_x0 + x0 + col_w, board_y0 + y0 + p["h"])
        if not planned:
            self._draw_board_message(w, h, "匹配项都在左侧「待归位」里，或者已经被移出收纳盒。", "清空搜索看看吧。")
        elif self.right_scroll_max > 0:
            self._draw_scrollbar(c, w, h, content_h, self.right_scroll, self.right_scroll_max)

    def _draw_box(self, c: tk.Canvas, p: dict, x0: float, y0: float, w: float, h_board: int) -> None:
        box = p["box"]
        info = COLORS.get(box["color"], COLORS["slate"])
        bh = p["h"]
        if y0 + bh < -20 or y0 > h_board + 20:
            return
        tone, tint = info["tone"], info["tint"]
        fill = blend(tint, CARD, 0.62)
        outline = blend(tone, CARD, 0.3)
        hot = self.drop_target == box["id"]
        if hot:
            fill = blend(tint, CARD, 0.82)
            outline = ACCENT
        self._rr(c, x0, y0, x0 + w, y0 + bh, 22, fill=fill, outline=outline, width=(2.5 if hot else 1))
        ct = "collapse:" + box["id"]
        et = "edit:" + box["id"]
        # 可点击的操作区，放在最底层以免盖住图标
        self._rr(c, x0 + 4, y0 + 4, x0 + w - 78, y0 + 47, 13, fill=fill, outline="", tags=(ct,))
        edit_cx, chev_cx = x0 + w - 54, x0 + w - 24
        self._rr(c, edit_cx - 14, y0 + 11, edit_cx + 14, y0 + 40, 8, fill=fill, outline="", tags=(et,))
        self._rr(c, chev_cx - 14, y0 + 11, chev_cx + 14, y0 + 40, 8, fill=fill, outline="", tags=(ct,))
        # 序号
        self._rr(c, x0 + 14, y0 + 10, x0 + 44, y0 + 40, 9, fill=tone, tags=(ct,))
        c.create_text(x0 + 29, y0 + 25, text=f"{p['idx'] + 1:02d}", font=self.fonts["index"], fill="#fff8eb", tags=(ct,))
        # 名称与数量
        maxw = w - 14 - 54 - 78 - 44
        name = ellipsize(box["name"], self.fonts["box_name"], max(40, maxw))
        c.create_text(x0 + 54, y0 + 25, text=name, font=self.fonts["box_name"], fill=INK, anchor="w", tags=(ct,))
        nw = self.fonts["box_name"].measure(name)
        cnt = f"{len(p['items'])} 项"
        pw = self.fonts["box_count"].measure(cnt) + 14
        cx = x0 + 54 + nw + 8
        if cx + pw < x0 + w - 76:
            self._rr(c, cx, y0 + 16, cx + pw, y0 + 36, 10, fill=CARD, outline=blend(tone, CARD, 0.25), width=1, tags=(ct,))
            c.create_text(cx + pw / 2, y0 + 26, text=cnt, font=self.fonts["box_count"], fill=INK2, tags=(ct,))
        # 三点与箭头
        cy = y0 + 25
        for dx in (-7, 0, 7):
            c.create_oval(edit_cx + dx - 1.6, cy - 1.6, edit_cx + dx + 1.6, cy + 1.6, fill=INK3, outline="", tags=(et,))
        if p["collapsed"]:
            pts = [chev_cx - 3, cy - 5, chev_cx + 3, cy, chev_cx - 3, cy + 5]
        else:
            pts = [chev_cx - 5, cy - 3, chev_cx, cy + 3, chev_cx + 5, cy - 3]
        c.create_line(*pts, fill=INK3, width=1.9, capstyle="round", joinstyle="round", tags=(ct,))
        if p["collapsed"]:
            return
        if p["items"]:
            tile_w = p["tile_w"]
            for idx, item in enumerate(p["items"]):
                row, col = divmod(idx, p["ncols"])
                top = y0 + 45 + row * TILE_H
                if top + TILE_H < -4 or top > h_board + 4:
                    continue
                self._draw_tile(c, item, x0 + 12 + col * tile_w, top, tile_w - 2, TILE_H, fill)
        else:
            # 空盒子提示
            py0 = y0 + 52
            py1 = y0 + bh - 12
            self._rr(c, x0 + 14, py0, x0 + w - 14, py1, 14, fill=blend(CARD, fill, 0.6), outline=blend(tone, CARD, 0.3), width=1)
            my = (py0 + py1) / 2
            c.create_text(x0 + w / 2, my - 10, text="空盒子", font=self.fonts["placeholder_title"], fill=INK2)
            c.create_text(x0 + w / 2, my + 11, text="把左侧的卡片拖到这里", font=self.fonts["placeholder_body"], fill=MUTED)

    def _draw_onboarding(self, w: int, h: int) -> None:
        c = self.board
        x0, y0 = 2, 2
        bw, bh = w - 10, 342
        self._rr(c, x0, y0, x0 + bw, y0 + bh, 24, fill=CARD, outline=LINE, width=1)
        ax, ay = x0 + 24, y0 + 68
        if self._onboard_photo is not None:
            c.create_image(ax, ay, image=self._onboard_photo, anchor="nw")
        aw = 220
        tx = ax + aw + 28
        tw = max(200, x0 + bw - 28 - tx)
        c.create_text(tx, y0 + 62, text="FIRST STEP", font=self.fonts["kicker"], fill=ACCENT, anchor="nw")
        c.create_text(tx, y0 + 82, text="给桌面，先安一个家。", font=self.fonts["onboard_title"], fill=INK, anchor="nw")
        c.create_text(tx, y0 + 134, text="还没有收纳盒。可以让归位按类型替您分好，也可以亲手建一个，再把左侧的卡片拖进来。",
                      font=self.fonts["onboard_body"], fill=INK2, anchor="nw", width=tw)
        total = len(self.core.items)
        by = y0 + 232
        bw1, bh1 = 118, 38
        enabled = total > 0
        self._rr(c, tx, by, tx + bw1, by + bh1, 19, fill=(ACCENT if enabled else "#d8b3a3"), tags=("btn_onboard_org",))
        c.create_text(tx + bw1 / 2, by + bh1 / 2, text="按类型归位", font=self.fonts["btn_normal"], fill="#fffaf0", tags=("btn_onboard_org",))
        bx = tx + bw1 + 10
        bw2 = 118
        self._rr(c, bx, by, bx + bw2, by + bh1, 19, fill=CARD, outline=LINE2, width=1, tags=("btn_onboard_create",))
        c.create_text(bx + bw2 / 2, by + bh1 / 2, text="＋ 亲手建一个", font=self.fonts["btn_normal"], fill=INK, tags=("btn_onboard_create",))
        c.create_text(tx, by + 56, text="只记录归盒位置。文件不搬家，随时可以反悔。", font=self.fonts["small"], fill=MUTED, anchor="nw")

    def _draw_board_message(self, w: int, h: int, title: str, body: str) -> None:
        c = self.board
        cy = max(140, h // 2 - 60)
        c.create_text(w / 2, cy, text=title, font=self.fonts["empty_title"], fill=INK)
        c.create_text(w / 2, cy + 36, text=body, font=self.fonts["onboard_body"], fill=MUTED)

    def _draw_no_results(self, w: int) -> None:
        c = self.board
        cy = 150
        c.create_oval(w / 2 - 28, cy - 28, w / 2 + 28, cy + 28, fill="#ece5d8", outline="")
        c.create_oval(w / 2 - 10, cy - 10, w / 2 + 4, cy + 4, outline=INK3, width=2)
        c.create_line(w / 2 + 2, cy + 2, w / 2 + 12, cy + 12, fill=INK3, width=2, capstyle="round")
        c.create_text(w / 2, cy + 58, text="没有找到这样东西", font=self.fonts["empty_title"], fill=INK)
        c.create_text(w / 2, cy + 92, text="换个关键词试试，或者清空搜索回到全部卡片。", font=self.fonts["onboard_body"], fill=MUTED)
        bw, bh = 108, 36
        bx, by = w / 2 - bw / 2, cy + 122
        self._rr(c, bx, by, bx + bw, by + bh, 18, fill=CARD, outline=LINE2, width=1, tags=("btn_clear_search",))
        c.create_text(w / 2, by + bh / 2, text="清空搜索", font=self.fonts["btn_small"], fill=INK, tags=("btn_clear_search",))

    # ---------- 搜索 ----------

    def _search_changed(self, *args) -> None:
        self.query = self.search_var.get()
        self.inbox_scroll = 0
        self.right_scroll = 0
        if self.root.winfo_exists():
            self.render_all()
            self._update_placeholder()

    def _focus_search(self, event=None):
        if self._modal is not None and self._modal.winfo_exists():
            return "break"
        self.search_entry.focus_set()
        self.search_entry.select_range(0, "end")
        self.search_entry.icursor("end")
        return "break"

    def _search_enter(self, event=None):
        q = self.query.strip().casefold()
        if q:
            for item in self.core.items:
                if self._matches(item):
                    self.open_item(item.id)
                    break
        return "break"

    def clear_search(self) -> None:
        if self.search_var.get():
            self.search_var.set("")
        self.search_entry.focus_set()
        return "break"

    # ---------- 轮询与图标 ----------

    def _poll(self) -> None:
        if self._closing:
            return
        try:
            changed = self.core.scan()
            if changed:
                self._pending_render = True
            self._ensure_icons()
            if self._pending_render and self.drag_item is None and self._modal is None:
                self._pending_render = False
                self.render_all()
        except Exception as exc:
            self.core.log_error(f"轮询失败：{exc}")
        if not self._closing:
            self.root.after(1800, self._poll)

    def _ensure_icons(self) -> None:
        if self.options.get("no_icons") or self._icon_thread is not None:
            return
        now = time.time()
        if self._icon_failed:
            # 新出现的项目可以重试；老的失败项不再反复轰炸 PowerShell。
            self._icon_failed = {k for k in self._icon_failed}
        missing = [item for item in self.core.items if not self.core.icon_path_for(item).is_file()
                   and item.icon_key not in self._icon_failed and item.icon_key not in self._icon_inflight]
        if not missing:
            return
        self._icon_inflight.update(item.icon_key for item in missing)
        thread = threading.Thread(target=self._icon_worker, args=(missing,), daemon=True)
        self._icon_thread = thread
        thread.start()

    def _icon_worker(self, missing) -> None:
        success = False
        manifest_path = None
        try:
            manifest = {"items": [{"key": it.icon_key, "path": it.full_path, "kind": it.kind,
                                    "out": str(self.core.icon_path_for(it))} for it in missing]}
            manifest_path = self.core.cache_dir / f"manifest-{os.getpid()}-{int(time.time()*1000)}.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell",
                              "v1.0", "powershell.exe")
            subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                 str(APP_DIR / "tools" / "extract_icons.ps1"), "-Manifest", str(manifest_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=120, check=False,
            )
            success = True
        except Exception as exc:
            self.core.log_error(f"图标提取失败：{exc}")
        finally:
            if manifest_path is not None:
                try:
                    manifest_path.unlink(missing_ok=True)
                except Exception:
                    pass
        for it in missing:
            self._icon_inflight.discard(it.icon_key)
            if not self.core.icon_path_for(it).is_file() and not success:
                self._icon_failed.add(it.icon_key)
            elif not self.core.icon_path_for(it).is_file():
                self._icon_failed.add(it.icon_key)
        self._icon_thread = None
        try:
            self.root.after(0, self._icons_ready)
        except Exception:
            pass

    def _icons_ready(self) -> None:
        if self._closing:
            return
        self.render_all()
        self._ensure_icons()

    # ---------- 交互：按下 / 拖动 / 右键 ----------

    def _bind_static_tags(self) -> None:
        self.main.tag_bind("btn_new", "<Button-1>", lambda e: self.open_box_dialog(None))
        self.main.tag_bind("btn_help", "<Button-1>", lambda e: self.open_help())
        self.main.tag_bind("search_clear", "<Button-1>", lambda e: self.clear_search())
        self.inbox_panel.tag_bind("btn_organize", "<Button-1>", lambda e: self.open_organize_dialog())
        self.right_panel.tag_bind("btn_foldall", "<Button-1>", lambda e: self.toggle_fold_all())

    def _bind_canvas_events(self) -> None:
        for c in (self.board, self.inbox_list):
            c.bind("<ButtonPress-1>", self._on_press)
            c.bind("<B1-Motion>", self._on_motion)
            c.bind("<ButtonRelease-1>", self._on_release)
            c.bind("<Button-3>", self._on_context)
            c.bind("<MouseWheel>", self._on_wheel)
        for c in (self.main, self.inbox_panel, self.right_panel, self.board, self.inbox_list, self.toast):
            c.bind("<Motion>", self._on_move_cursor, add="+")
        self.toast.bind("<Button-1>", self._on_toast_click)

    def _on_move_cursor(self, event) -> None:
        if self.drag_item is not None:
            return
        c = event.widget
        tags = self._tags_at(c, event.x, event.y)
        clickable = False
        for t in tags:
            if t == "tile" or t.startswith(("it_", "collapse:", "edit:", "btn_", "search_clear", "ogr:", "og_", "swatch:", "dlg_", "help_")):
                clickable = True
                break
        want = "hand2" if clickable else ""
        try:
            if c.cget("cursor") != want:
                c.configure(cursor=want)
        except Exception:
            pass

    def _on_press(self, event) -> None:
        c = event.widget
        tags = self._tags_at(c, event.x, event.y)
        if not tags:
            return
        item_id = None
        for t in tags:
            if t in self.tag_to_item:
                item_id = self.tag_to_item[t]
                break
        if item_id is not None:
            now = time.monotonic()
            last_id, last_t, lx, ly = self._last_click
            if last_id == item_id and (now - last_t) < 0.45 and abs(event.x_root - lx) < 7 and abs(event.y_root - ly) < 7:
                self._last_click = (None, 0.0, 0, 0)
                self.drag_candidate = None
                self.open_item(item_id)
                return
            self._last_click = (item_id, now, event.x_root, event.y_root)
            self.drag_candidate = (item_id, event.x_root, event.y_root)
            return
        for t in tags:
            if t.startswith("collapse:"):
                self.toggle_box(t.split(":", 1)[1])
                return
            if t.startswith("edit:"):
                box_id = t.split(":", 1)[1]
                box = next((b for b in self.core.state["boxes"] if b["id"] == box_id), None)
                if box is not None:
                    self.open_box_dialog(box)
                return
        if "btn_onboard_org" in tags:
            self.open_organize_dialog()
        elif "btn_onboard_create" in tags:
            self.open_box_dialog(None)
        elif "btn_clear_search" in tags:
            self.clear_search()

    def _on_motion(self, event) -> None:
        if self.drag_candidate and self.drag_item is None:
            item_id, sx, sy = self.drag_candidate
            if (event.x_root - sx) ** 2 + (event.y_root - sy) ** 2 > 36:
                self._start_drag(item_id, event)
        if self.drag_item is not None:
            self._move_ghost(event.x_root, event.y_root)
            self._update_drop_target(event.x_root, event.y_root)

    def _start_drag(self, item_id: str, event) -> None:
        self.drag_candidate = None
        self._last_click = (None, 0.0, 0, 0)
        item = self.core.by_id.get(item_id)
        if item is None:
            return
        self.drag_item = item_id
        label = ellipsize(item.title, self.fonts["btn_small"], 210)
        tw = self.fonts["btn_small"].measure(label)
        gw, gh = int(tw + 34), 34
        ghost = tk.Toplevel(self.root)
        ghost.overrideredirect(True)
        try:
            ghost.attributes("-topmost", True)
            ghost.attributes("-alpha", 0.94)
        except Exception:
            pass
        ghost.configure(bg=DARK)
        cv = tk.Canvas(ghost, width=gw, height=gh, bg=DARK, highlightthickness=0, bd=0)
        cv.pack()
        self._rr(cv, 0, 0, gw - 1, gh - 1, 12, fill=DARK)
        cv.create_text(gw / 2, gh / 2, text=label, font=self.fonts["btn_small"], fill="#fff7ea")
        ghost.geometry(f"{gw}x{gh}+{event.x_root + 18}+{event.y_root + 16}")
        self.drag_ghost = ghost
        for cc in (self.board, self.inbox_list):
            try:
                cc.configure(cursor="fleur")
            except Exception:
                pass

    def _move_ghost(self, x_root: int, y_root: int) -> None:
        if self.drag_ghost is not None:
            try:
                self.drag_ghost.geometry(f"+{x_root + 18}+{y_root + 16}")
            except Exception:
                pass

    def _hit_test_drop(self, x_root: int, y_root: int):
        px = x_root - self.root.winfo_rootx()
        py = y_root - self.root.winfo_rooty()
        L = self.layout
        if L["inbox_x"] <= px <= L["inbox_x"] + L["inbox_w"] and L["inbox_y"] <= py <= L["inbox_y"] + L["inbox_h"]:
            return "inbox"
        for box_id, (x1, y1, x2, y2) in self._box_hit_root.items():
            if x1 <= px <= x2 and y1 <= py <= y2:
                return box_id
        return None

    def _update_drop_target(self, x_root: int, y_root: int) -> None:
        new_target = self._hit_test_drop(x_root, y_root)
        if new_target == self.drop_target:
            return
        self.drop_target = new_target
        # 只重绘出现/消失高亮的区域
        self._draw_inbox_panel()
        self._draw_board()

    def _end_drag_visuals(self) -> None:
        if self.drag_ghost is not None:
            try:
                self.drag_ghost.destroy()
            except Exception:
                pass
            self.drag_ghost = None
        self.drag_item = None
        self.drag_candidate = None
        self.drop_target = None
        for cc in (self.board, self.inbox_list):
            try:
                cc.configure(cursor="")
            except Exception:
                pass

    def _on_release(self, event) -> None:
        if self.drag_item is None:
            self.drag_candidate = None
            return
        self._update_drop_target(event.x_root, event.y_root)
        item_id = self.drag_item
        target = self.drop_target
        self._end_drag_visuals()
        if target == "inbox":
            self.perform_move(item_id, None)
        elif target is not None:
            self.perform_move(item_id, target)
        else:
            self.render_all()

    def _on_wheel(self, event) -> None:
        if not event.delta:
            return
        steps = int(event.delta / 120) or (1 if event.delta > 0 else -1)
        delta = -steps * 56
        if event.widget is self.inbox_list:
            self.inbox_scroll = max(0, min(self.inbox_scroll_max, self.inbox_scroll + delta))
            self._draw_inbox_list()
        elif event.widget is self.board:
            self.right_scroll = max(0, min(self.right_scroll_max, self.right_scroll + delta))
            self._draw_board()

    def _on_context(self, event) -> None:
        c = event.widget
        tags = self._tags_at(c, event.x, event.y)
        item_id = None
        for t in tags:
            if t in self.tag_to_item:
                item_id = self.tag_to_item[t]
                break
        if item_id is None:
            return
        try:
            item = self.core.item_of(item_id)
        except OrganizerError:
            return
        owner = self.core.owner_of(item_id)
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="打开", command=lambda: self.open_item(item_id))
        menu.add_command(label="打开所在位置", command=lambda: self.reveal_item(item_id))
        menu.add_separator()
        sub = tk.Menu(menu, tearoff=0)
        boxes = self.core.state["boxes"]
        if not boxes:
            sub.add_command(label="还没有收纳盒", state="disabled")
        for b in boxes:
            label = b["name"] + ("（已在此）" if b["id"] == owner else "")
            sub.add_command(label=label, command=lambda bid=b["id"]: self.perform_move(item_id, bid))
        menu.add_cascade(label="移至收纳盒", menu=sub)
        if owner is not None:
            menu.add_command(label="移回待归位", command=lambda: self.perform_move(item_id, None))
        self._context_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ---------- 行动 ----------

    def open_item(self, item_id: str) -> None:
        try:
            item = self.core.item_of(item_id)
            os.startfile(item.full_path)
        except Exception as exc:
            self.show_toast(f"打不开这个项目：{exc}", error=True)

    def reveal_item(self, item_id: str) -> None:
        try:
            item = self.core.item_of(item_id)
            subprocess.Popen(["explorer.exe", f"/select,{item.full_path}"])
        except Exception as exc:
            self.show_toast(f"打不开所在位置：{exc}", error=True)

    def perform_move(self, item_id: str, box_id: str | None) -> None:
        try:
            item = self.core.item_of(item_id)
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
            return
        try:
            token = self.core.move_item(item_id, box_id)
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
            return
        if token is None:
            self.render_all()
            return
        if box_id is None:
            label = f"把「{item.title}」移回待归位"
        else:
            box = next((b for b in self.core.state["boxes"] if b["id"] == box_id), None)
            label = f"把「{item.title}」放进「{box['name'] if box else '收纳盒'}」"
        self.render_all()
        self.show_toast(label, undo_token=token)

    def toggle_box(self, box_id: str) -> None:
        box = next((b for b in self.core.state["boxes"] if b["id"] == box_id), None)
        if box is None:
            return
        try:
            self.core.update_box(box_id, collapsed=not box["collapsed"])
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
        self.render_all()

    def toggle_fold_all(self) -> None:
        boxes = self.core.state["boxes"]
        if not boxes:
            return
        collapse = not all(b["collapsed"] for b in boxes)
        for b in boxes:
            if b["collapsed"] != collapse:
                self.core.update_box(b["id"], collapsed=collapse)
        self.render_all()

    def undo_current(self, token: str) -> None:
        try:
            self.core.undo(token)
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
            return
        self.hide_toast()
        self.render_all()
        self.show_toast("已撤销上一步。")

    def _clear_modal(self, dialog) -> None:
        if self._modal is dialog:
            self._modal = None

    def _begin_modal(self, dialog) -> None:
        self._modal = dialog

    def open_box_dialog(self, box=None) -> None:
        if self._modal is not None and self._modal.winfo_exists():
            self._modal.lift()
            self._modal.focus_set()
            return
        BoxDialog(self, box)

    def open_organize_dialog(self) -> None:
        if self._modal is not None and self._modal.winfo_exists():
            self._modal.lift()
            return
        preview = self.core.organize_preview()
        if preview["total"] == 0:
            if not self.core.items:
                self.show_toast("桌面上还没有可以整理的项目。")
            else:
                self.show_toast("待归位里已经清空了，没有需要按类型整理的东西。")
            return
        OrganizeDialog(self, preview)

    def open_help(self) -> None:
        if self._modal is not None and self._modal.winfo_exists():
            self._modal.lift()
            return
        HelpDialog(self)

    # ---------- Toast ----------

    def show_toast(self, text: str, undo_token: str | None = None, error: bool = False, duration: int = 6800) -> None:
        self._toast_token = undo_token
        c = self.toast
        c.delete("all")
        font = self.fonts["toast"]
        tw = font.measure(text)
        pad_l, pad_r, gap, btn_w = 18, 18, 12, 54
        total = pad_l + tw + (gap + btn_w if undo_token else 0) + pad_r
        h = 42
        bg = "#8f3523" if error else DARK
        self._rr(c, 0, 0, total, h, 21, fill=bg)
        c.create_text(pad_l, h / 2, text=text, font=font, fill="#fbf6ea", anchor="w")
        if undo_token:
            bx = pad_l + tw + gap
            self._rr(c, bx, 7, bx + btn_w, h - 7, 14, fill="#413e35")
            c.create_text(bx + btn_w / 2, h / 2, text="撤销", font=self.fonts["btn_small"], fill="#ffd9b3")
            self._toast_undo_rect = (bx, 7, bx + btn_w, h - 7)
        else:
            self._toast_undo_rect = None
        self._toast_w, self._toast_h = int(total), h
        c.place(x=max(10, (self.W - int(total)) // 2), y=self.H - 72, width=int(total), height=h)
        try:
            c.tk.call("raise", c._w)
        except Exception:
            pass
        if self._toast_after is not None:
            try:
                self.root.after_cancel(self._toast_after)
            except Exception:
                pass
        self._toast_after = self.root.after(duration, self.hide_toast)

    def _position_toast(self) -> None:
        if self._toast_w > 0 and self.toast.winfo_ismapped():
            self.toast.place(x=max(10, (self.W - self._toast_w) // 2), y=self.H - 72, width=self._toast_w, height=self._toast_h)

    def hide_toast(self) -> None:
        if self._toast_after is not None:
            try:
                self.root.after_cancel(self._toast_after)
            except Exception:
                pass
            self._toast_after = None
        self._toast_token = None
        self._toast_undo_rect = None
        self.toast.place_forget()
        self.toast.delete("all")

    def _on_toast_click(self, event) -> None:
        if self._toast_token and self._toast_undo_rect:
            x1, y1, x2, y2 = self._toast_undo_rect
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                token = self._toast_token
                self.undo_current(token)


class _BaseDialog(tk.Toplevel):
    def __init__(self, app: GuiweiApp, title: str, width: int, height: int):
        super().__init__(app.root)
        self.app = app
        self.dialog_w, self.dialog_h = width, height
        self.withdraw()
        self.title(title)
        self.configure(bg=CARD)
        self.resizable(False, False)
        self.transient(app.root)
        try:
            self.iconbitmap(default=str(APP_DIR / "assets" / "app.ico"))
        except Exception:
            pass
        self.canvas = tk.Canvas(self, width=width, height=height, bg=CARD, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        self.update_idletasks()
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        rw, rh = app.root.winfo_width(), app.root.winfo_height()
        x = max(20, rx + (rw - width) // 2)
        y = max(20, ry + (rh - height) // 2 - 18)
        self.geometry(f"{width}x{height}+{x}+{y}")
        app._begin_modal(self)

    def _rr(self, canvas, x1, y1, x2, y2, r, *, fill, outline="", width=1, tags=()):
        pts = rounded_points(x1, y1, x2, y2, r)
        return canvas.create_polygon(pts, fill=fill, outline=outline or "", width=width if outline else 0, tags=tags)

    def reveal(self) -> None:
        self.deiconify()
        try:
            self.wait_visibility()
        except Exception:
            pass
        self.lift()
        try:
            self.grab_set()
            self.focus_set()
        except Exception:
            pass

    def close(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self.app._clear_modal(self)
        try:
            self.destroy()
        except Exception:
            pass


class BoxDialog(_BaseDialog):
    def __init__(self, app: GuiweiApp, box=None):
        self.box = box
        editing = box is not None
        super().__init__(app, "编辑收纳盒" if editing else "新建收纳盒", 480, 462)
        self.selected_color = box["color"] if editing else COLOR_KEYS[len(app.core.state["boxes"]) % len(COLOR_KEYS)]
        self.error = ""
        self.name_var = tk.StringVar(value=box["name"] if editing else "")
        self.name_var.trace_add("write", lambda *a: self._clear_error())
        self.entry = tk.Entry(self, textvariable=self.name_var, font=app.fonts["input"], relief="flat", bd=0,
                              highlightthickness=0, bg="#fffefa", fg=INK, insertbackground=INK,
                              exportselection=False)
        self.entry.place(x=44, y=130, width=392, height=32)
        self.entry.bind("<Return>", lambda e: (self.submit(), "break"))
        self.canvas.bind("<Button-1>", self._click)
        self._draw()
        self.reveal()
        self.after(40, self._focus_name)
        self.bind("<Control-k>", lambda e: "break")

    def _focus_name(self) -> None:
        try:
            self.entry.focus_set()
            self.entry.select_range(0, "end")
            self.entry.icursor("end")
        except Exception:
            pass

    def _clear_error(self) -> None:
        if self.error:
            self.error = ""
            self._draw()

    def _click(self, event) -> None:
        x, y = event.x, event.y
        if x >= self.dialog_w - 46 and y <= 46:
            self.close()
            return
        if self._submit_rect and self._inside(x, y, self._submit_rect):
            self.submit()
            return
        if self._cancel_rect and self._inside(x, y, self._cancel_rect):
            self.close()
            return
        if self.box is not None and self._delete_rect and self._inside(x, y, self._delete_rect):
            self.ask_delete()
            return
        for key, rect in self._swatch_rects.items():
            if self._inside(x, y, rect):
                self.selected_color = key
                self._draw()
                return

    @staticmethod
    def _inside(x, y, rect) -> bool:
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    def _draw(self) -> None:
        c = self.canvas
        w, h = self.dialog_w, self.dialog_h
        c.delete("all")
        editing = self.box is not None
        c.create_text(28, 25, text=("EDIT BOX" if editing else "NEW BOX"), font=self.app.fonts["dialog_kicker"], fill=ACCENT, anchor="nw")
        c.create_text(28, 45, text=("编辑收纳盒" if editing else "新建收纳盒"), font=self.app.fonts["dialog_title"], fill=INK, anchor="nw")
        # 关闭 ×
        c.create_oval(w - 46, 16, w - 16, 46, fill="", outline="")
        c.create_line(w - 37, 25, w - 25, 37, fill=INK3, width=1.8, capstyle="round", tags=("dlg_close",))
        c.create_line(w - 25, 25, w - 37, 37, fill=INK3, width=1.8, capstyle="round", tags=("dlg_close",))
        c.create_text(29, 96, text="名字", font=self.app.fonts["field_label"], fill=INK2, anchor="nw")
        self._rr(c, 28, 118, w - 28, 166, 13, fill="#fffefa", outline=LINE2, width=1)
        if self.error:
            c.create_text(29, 173, text=self.error, font=self.app.fonts["field_error"], fill="#a53c27", anchor="nw")
        c.create_text(29, 198, text="给盒子挑个颜色", font=self.app.fonts["field_label"], fill=INK2, anchor="nw")
        # 色板
        self._swatch_rects = {}
        x = 28
        y = 222
        for key in COLOR_KEYS:
            info = COLORS[key]
            tw = self.app.fonts["swatch"].measure(info["label"])
            chip_w = 8 + 15 + 6 + tw + 11
            if x + chip_w > w - 28:
                x = 28
                y += 38
            rect = (x, y, x + chip_w, y + 32)
            self._swatch_rects[key] = rect
            sel = key == self.selected_color
            self._rr(c, x, y, x + chip_w, y + 32, 16, fill=(info["tint"] if sel else "#fffefa"),
                     outline=(info["tone"] if sel else LINE), width=(2 if sel else 1))
            c.create_oval(x + 8, y + 8, x + 23, y + 23, fill=info["tone"], outline="")
            c.create_text(x + 29, y + 16, text=info["label"], font=self.app.fonts["swatch"], fill=INK2, anchor="w")
            x += chip_w + 7
        # 底部按钮
        by1, by2 = h - 58, h - 19
        submit_w = 96
        sx2 = w - 28
        sx1 = sx2 - submit_w
        self._submit_rect = (sx1, by1, sx2, by2)
        self._rr(c, sx1, by1, sx2, by2, 19, fill=INK)
        c.create_text((sx1 + sx2) / 2, (by1 + by2) / 2, text=("保存" if editing else "创建"), font=self.app.fonts["btn_normal"], fill="#fbf6ee")
        cancel_w = 60
        cx2 = sx1 - 8
        cx1 = cx2 - cancel_w
        self._cancel_rect = (cx1, by1, cx2, by2)
        c.create_text((cx1 + cx2) / 2, (by1 + by2) / 2, text="取消", font=self.app.fonts["btn_normal"], fill=INK2)
        self._delete_rect = None
        if editing:
            dx1, dx2 = 28, 122
            self._delete_rect = (dx1, by1, dx2, by2)
            c.create_text(dx1 + 2, (by1 + by2) / 2, text="删除收纳盒", font=self.app.fonts["btn_small"], fill="#a03a25", anchor="w")
        self.entry.configure(bg="#fffefa")

    def submit(self) -> None:
        name = self.name_var.get().strip()
        try:
            if self.box is None:
                self.app.core.add_box(name, self.selected_color)
            else:
                self.app.core.update_box(self.box["id"], name=name, color=self.selected_color)
        except OrganizerError as exc:
            self.error = str(exc)
            self._draw()
            self.entry.focus_set()
            return
        was_new = self.box is None
        self.close()
        self.app.render_all()
        self.app.show_toast("已新建收纳盒。" if was_new else "已保存收纳盒。")

    def ask_delete(self) -> None:
        if self.box is None:
            return
        box = self.box
        n = len(box["items"])
        if n > 0:
            message = f"删除「{box['name']}」？\n\n盒子里的 {n} 项卡片会回到「待归位」。\n桌面上的文件不会被删除；在提示消失前还可以撤销。"
        else:
            message = f"删除「{box['name']}」？\n\n这个盒子是空的，删除它不会影响任何卡片。\n桌面上的文件不会被删除；在提示消失前还可以撤销。"
        if not messagebox.askokcancel("删除收纳盒", message, parent=self):
            return
        try:
            token = self.app.core.delete_box(box["id"])
        except OrganizerError as exc:
            self.error = str(exc)
            self._draw()
            return
        self.close()
        self.app.render_all()
        self.app.show_toast(f"已删除收纳盒「{box['name']}」，卡片已回到待归位。", undo_token=token)


class OrganizeDialog(_BaseDialog):
    def __init__(self, app: GuiweiApp, preview: dict):
        self.preview = preview
        self.groups = preview["groups"]
        self.selected = {g["key"] for g in self.groups}
        rows_top = 150
        height = rows_top + len(self.groups) * 52 + 78
        super().__init__(app, "按类型归位", 560, height)
        self.rows_top = rows_top
        self.canvas.bind("<Button-1>", self._click)
        self._draw()
        self.reveal()

    def _click(self, event) -> None:
        c = self.canvas
        items = c.find_overlapping(event.x - 1, event.y - 1, event.x + 1, event.y + 1)
        tags = c.gettags(items[-1]) if items else ()
        for t in tags:
            if t.startswith("ogr:"):
                key = t.split(":", 1)[1]
                if key in self.selected:
                    self.selected.discard(key)
                else:
                    self.selected.add(key)
                self._draw()
                return
        if event.x >= self.dialog_w - 46 and event.y <= 46:
            self.close()
            return
        if hasattr(self, "_confirm_rect") and self._inside(event.x, event.y, self._confirm_rect):
            self.confirm()
        elif hasattr(self, "_cancel_rect") and self._inside(event.x, event.y, self._cancel_rect):
            self.close()

    @staticmethod
    def _inside(x, y, rect) -> bool:
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    def _draw(self) -> None:
        c = self.canvas
        w, h = self.dialog_w, self.dialog_h
        c.delete("all")
        c.create_text(28, 25, text="SMART SORT", font=self.app.fonts["dialog_kicker"], fill=ACCENT, anchor="nw")
        c.create_text(28, 45, text="按类型，各归其位。", font=self.app.fonts["dialog_title"], fill=INK, anchor="nw")
        c.create_line(w - 37, 25, w - 25, 37, fill=INK3, width=1.8, capstyle="round")
        c.create_line(w - 25, 25, w - 37, 37, fill=INK3, width=1.8, capstyle="round")
        total = self.preview["total"]
        desc = f"还有 {total} 项在「待归位」里。勾选想整理的分类，归位会建好盒子并放进去；之后还可以随手拖到别的盒子。"
        c.create_text(29, 92, text=desc, font=self.app.fonts["onboard_body"], fill=INK2, anchor="nw", width=w - 58)
        y = self.rows_top
        for g in self.groups:
            sel = g["key"] in self.selected
            rect = (28, y, w - 28, y + 44)
            tags = ("ogr:" + g["key"],)
            self._rr(c, rect[0], rect[1], rect[2], rect[3], 13, fill=("#fffaf1" if sel else "#fffefa"),
                     outline=("#e2b8a7" if sel else LINE), width=1, tags=tags)
            # 复选框
            bx, by = 42, y + 14
            if sel:
                self._rr(c, bx, by, bx + 16, by + 16, 4, fill=ACCENT, outline=ACCENT, width=1, tags=tags)
                c.create_line(bx + 4, by + 8, bx + 7, by + 11, bx + 12, by + 5, fill="#fffaf0", width=1.8, capstyle="round", joinstyle="round", tags=tags)
            else:
                self._rr(c, bx, by, bx + 16, by + 16, 4, fill="#fffefa", outline=LINE2, width=1.3, tags=tags)
            info = COLORS.get(g["color"], COLORS["slate"])
            c.create_oval(72, y + 17, 82, y + 27, fill=info["tone"], outline="", tags=tags)
            c.create_text(92, y + 22, text=g["name"], font=self.app.fonts["row"], fill=INK, anchor="w", tags=tags)
            nw = self.app.fonts["row"].measure(g["name"])
            state = "并入已有盒子" if g["existing_box_id"] else "新建盒子"
            c.create_text(92 + nw + 9, y + 22, text=state, font=self.app.fonts["row_small"], fill=MUTED, anchor="w", tags=tags)
            c.create_text(w - 42, y + 22, text=f"{g['count']} 项", font=self.app.fonts["count"], fill=INK2, anchor="e", tags=tags)
            y += 52
        selected_total = sum(g["count"] for g in self.groups if g["key"] in self.selected)
        by1, by2 = h - 58, h - 19
        c.create_text(30, (by1 + by2) / 2, text=f"已选 {selected_total} 项", font=self.app.fonts["small"], fill=INK2, anchor="w")
        cw = 100
        cx2 = w - 28
        cx1 = cx2 - cw
        self._confirm_rect = (cx1, by1, cx2, by2)
        enabled = selected_total > 0
        self._rr(c, cx1, by1, cx2, by2, 19, fill=(ACCENT if enabled else "#d8b3a3"))
        c.create_text((cx1 + cx2) / 2, (by1 + by2) / 2, text="开始归位", font=self.app.fonts["btn_normal"], fill="#fffaf0")
        gx2 = cx1 - 10
        gx1 = gx2 - 68
        self._cancel_rect = (gx1, by1, gx2, by2)
        c.create_text((gx1 + gx2) / 2, (by1 + by2) / 2, text="再想想", font=self.app.fonts["btn_normal"], fill=INK2)

    def confirm(self) -> None:
        if not self.selected:
            return
        summary = self.app.core.organize(list(self.selected))
        if summary is None:
            self.close()
            return
        token = self.app.core.last_undo["token"] if self.app.core.last_undo else None
        self.close()
        self.app.render_all()
        msg = f"已按类型归位 {summary['total']} 项"
        if summary["created"]:
            msg += f"，新建了 {summary['created']} 个盒子"
        self.app.show_toast(msg + "。", undo_token=token)


class HelpDialog(_BaseDialog):
    def __init__(self, app: GuiweiApp):
        super().__init__(app, "使用说明", 566, 640)
        self.canvas.bind("<Button-1>", self._click)
        self._draw()
        self.reveal()

    def _click(self, event) -> None:
        if event.x >= self.dialog_w - 46 and event.y <= 46:
            self.close()
        elif hasattr(self, "_ok_rect") and self._ok_rect[0] <= event.x <= self._ok_rect[2] and self._ok_rect[1] <= event.y <= self._ok_rect[3]:
            self.close()

    def _draw(self) -> None:
        c = self.canvas
        w, h = self.dialog_w, self.dialog_h
        c.delete("all")
        c.create_text(28, 25, text="HOW IT WORKS", font=self.app.fonts["dialog_kicker"], fill=ACCENT, anchor="nw")
        c.create_text(28, 45, text="桌面收纳盒，这样用。", font=self.app.fonts["dialog_title"], fill=INK, anchor="nw")
        c.create_line(w - 37, 25, w - 25, 37, fill=INK3, width=1.8, capstyle="round")
        c.create_line(w - 25, 25, w - 37, 37, fill=INK3, width=1.8, capstyle="round")
        steps = [
            ("拖一拖，就归位。", "按住左侧的卡片，拖进右侧任意一个收纳盒；拖回「待归位」就是取出来。"),
            ("右键，也能移动。", "在卡片上点右键，可以打开它或定位到所在文件夹，也可以从「移至收纳盒」里选一个盒子。"),
            ("双击，打开原文件。", "打开的还是桌面上那个文件或快捷方式。归位没有副本，也不会动它。"),
            ("盒子能折叠，也能重来。", "点盒子标题折叠；点「···」改名、换色或删除。每次移动与删除都能在提示消失前撤销。"),
        ]
        y = 101
        for i, (title, body) in enumerate(steps, 1):
            c.create_oval(28, y + 1, 51, y + 24, fill="#f4e3da", outline="")
            c.create_text(39.5, y + 12.5, text=str(i), font=self.app.fonts["count"], fill=ACCENT_DARK)
            c.create_text(62, y + 12, text=title, font=self.app.fonts["row"], fill=INK, anchor="w")
            c.create_text(62, y + 32, text=body, font=self.app.fonts["onboard_body"], fill=INK2, anchor="nw", width=w - 92)
            y += 76
        c.create_line(28, y + 2, w - 28, y + 2, fill=LINE)
        c.create_text(28, y + 15, text="Ctrl + K 搜索　·　Enter 打开第一项　·　Esc 清空搜索", font=self.app.fonts["small"], fill=MUTED, anchor="nw")
        note_y = y + 44
        self._rr(c, 28, note_y, w - 28, note_y + 72, 13, fill="#f7f1e3")
        c.create_text(42, note_y + 12, text="归位只在本机运行：只读取桌面项目的名字、图标与位置，把「谁放在哪个盒子里」记在 data\\state.json。", font=self.app.fonts["row_small"], fill=INK2, anchor="nw", width=w - 84)
        c.create_text(42, note_y + 42, text="不会上传、不会移动、重命名或删除桌面文件。删除桌面上的原文件后，对应卡片会自动消失。", font=self.app.fonts["row_small"], fill=INK2, anchor="nw", width=w - 84)
        bw, bh = 96, 40
        bx2 = w - 28
        bx1 = bx2 - bw
        by2 = h - 18
        by1 = by2 - bh
        self._ok_rect = (bx1, by1, bx2, by2)
        self._rr(c, bx1, by1, bx2, by2, 20, fill=INK)
        c.create_text((bx1 + bx2) / 2, (by1 + by2) / 2, text="知道了", font=self.app.fonts["btn_normal"], fill="#fbf6ee")


def _already_running_notice() -> None:
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if hwnd:
            user32.ShowWindow(ctypes.c_void_p(hwnd), 9)
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:
        pass


def main() -> int:
    options = parse_args(sys.argv[1:])
    data_dir = Path(options["data_dir"])
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        return 1

    mutex = None
    if not options.get("allow_multiple"):
        try:
            kernel32 = ctypes.windll.kernel32
            mutex = kernel32.CreateMutexW(None, False, "Local\\GuiweiDesktopOrganizerNative")
            if kernel32.GetLastError() == 183:
                _already_running_notice()
                return 0
        except Exception:
            mutex = None

    root = tk.Tk()
    try:
        root.title(APP_TITLE)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        ww = min(1420, max(1150, sw - 90))
        hh = min(900, max(740, sh - 110))
        x = max(8, (sw - ww) // 2)
        y = max(8, (sh - hh) // 2 - 12)
        root.geometry(f"{ww}x{hh}+{x}+{y}")
        app = GuiweiApp(root, options)
        root.mainloop()
        return 0
    except Exception:
        try:
            (data_dir / "error.log").open("a", encoding="utf-8").write(
                f"[{datetime.now():%Y-%m-%d %H:%M:%S}] 启动失败：\n{traceback.format_exc()}\n")
        except Exception:
            pass
        try:
            messagebox.showerror("归位", "启动失败，详情已写入 data\\error.log。")
        except Exception:
            pass
        return 1
    finally:
        try:
            root.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
