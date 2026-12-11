"""启动本地双棋种陪练桌面。"""
import json
import os
import queue
import sys
import threading
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import torch

from az import best, load_net, searches
from coach import lessons, practice_commentary, practice_reply
from engines import CHECKPOINTS, LEGACY_OPPONENTS, Engines, LEVELS, go_point
from evaluation import qualifies
from game_library import RecordLibrary, normalize_record_title, read_record, summarize_record
from recycle_bin import recycle_file
from rules import GTP_COLUMNS, PASS, RESUME, Position, area_score, forbidden_mode, group, label, normalize_forbidden, replay, rules_for
from setup_katago import ASSETS, NETWORK, ROOT, VERSION

if __name__ == "__main__":
    # WebDesk 按模块名导入 Desk 时复用当前主模块，避免脚本执行产生第二份模块。
    sys.modules.setdefault("desk", sys.modules[__name__])

GAMES = {"围棋": ("go", 19), "围棋（9路）": ("go", 9),
         "五子棋": ("gomoku", 15), "五子棋（9路）": ("gomoku", 9)}
GAME_LABELS = {mode: name for name, mode in GAMES.items()}
TRIAL = "实验权重（未定档）"
HUMAN = "本地双人"
COLORS = {1: "黑", -1: "白", 0: "和"}
SAVES = ROOT / "games"
RECENT_LIMIT = 6
RECORD_GAMES = {"go": "围棋", "gomoku": "五子棋"}
RECORD_STATES = {"playing": "进行中", "scoring": "待数子", "finished": "已结束"}
SWITCH_SAVE_ERROR = "当前对局无法保存。请检查棋谱目录后重试。"


@dataclass
class Practice:
    start: Position
    reference: tuple[int, ...]
    move: int | None = None
    line: str = "trial"
    reference_steps: int = 0
    replies: dict[str, int | None] = field(default_factory=dict)
    saved: bool = False


def new_record_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]


class Desk:
    def __init__(self, root, game="围棋"):
        self.root = root
        root.title("棋习 · 对局室")
        root.geometry("1080x705")
        root.minsize(850, 570)
        self.engines = Engines()
        self.trial_path = ROOT / "runs/local-smoke/round-00003.pt"
        self.trial_net = None
        self.ticket = 0
        self.active = False
        self.jobs, self.results = queue.Queue(), queue.Queue()
        self.thread = threading.Thread(target=self.worker, daemon=True)
        self.thread.start()
        self.game_var = tk.StringVar(value=game)
        self.opponent = tk.StringVar(value="KataGo")
        self.side = tk.StringVar(value="执黑")
        self.forbidden_var = tk.StringVar(value="off")
        self.undo_limit_var = tk.IntVar(value=3)
        self.status = tk.StringVar()
        self.title = tk.StringVar()
        self.notes = tk.StringVar()
        self.branch_name = tk.StringVar()
        self.opponent_options = []
        self.record = None
        self.record_source = None
        self.branch_revision = 0
        self.fit_job = None
        self.record_library = RecordLibrary(SAVES)
        self.library_records = []
        self.recent_records = []
        self.continue_record_id = None
        self.recent_records_warning = self.recent_record_error = ""
        self.recent_continue_button = None
        self.review_curve = []
        self.review_candidates = {}
        self._policy_cache = (None, [])
        self.layout()
        self.new_game()
        self.refresh_recent_records()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_id = root.after(50, self.poll)

    def layout(self):
        root = self.root
        paper, white, ink, muted = "#f2f3ed", "#fffef9", "#18352f", "#50675d"
        green, dark = "#21664f", "#173c34"
        body_font = ("Microsoft YaHei UI", -15)
        small_font = ("Microsoft YaHei UI", -13)
        root.configure(bg=paper)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=body_font, background=white, foreground=ink)
        style.configure("TButton", padding=(10, 6), relief="raised", borderwidth=1,
                        background="#eef2eb", bordercolor="#c6d1c8", lightcolor="#fffef9",
                        darkcolor="#c6d1c8", focuscolor=green)
        style.map("TButton", background=[("pressed", "#cbdad0"), ("active", "#dfeae1")],
                  foreground=[("disabled", "#78867e")])
        style.configure("Accent.TButton", background=green, foreground="white", bordercolor=green,
                        lightcolor="#4c8a72", darkcolor="#1b5b45", focuscolor="white")
        style.map("Accent.TButton", background=[("pressed", "#164a38"), ("active", "#27795d")])
        style.configure("Header.TButton", background=dark, foreground="white", bordercolor="#53746a",
                        lightcolor="#31594d", darkcolor="#29483f", focuscolor="white")
        style.map("Header.TButton", background=[("active", "#315a4d")])
        style.configure("TCombobox", padding=5, arrowsize=14, bordercolor="#bac8be")
        style.map("TCombobox", fieldbackground=[("readonly", white)], foreground=[("readonly", ink)])
        style.configure("TNotebook", background=white, borderwidth=0, tabmargins=0)
        style.configure("TNotebook.Tab", padding=(15, 7), font=("Microsoft YaHei UI", -15, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#dceadf"), ("!selected", white)],
                  foreground=[("selected", "#154f3d"), ("!selected", muted)],
                  expand=[("selected", (0, 0, 0, 0))])
        root.option_add("*TCombobox*Listbox.font", body_font)

        header = tk.Frame(root, bg=dark, padx=20, pady=10)
        header.pack(fill="x")
        mark = tk.Canvas(header, width=34, height=34, bg=dark, highlightthickness=0)
        mark.pack(side="left", padx=(0, 10))
        for n in (7, 17, 27):
            mark.create_line(n, 5, n, 29, fill="#99b6a3")
            mark.create_line(5, n, 29, n, fill="#99b6a3")
        mark.create_oval(11, 11, 23, 23, fill="#faf3d7", outline="")
        tk.Label(header, text="棋习", font=("Microsoft YaHei UI", -24, "bold"), bg=dark, fg=white).pack(side="left")
        tk.Label(header, text="对局室", font=small_font, bg=dark, fg="#ccded3").pack(side="left", padx=12)
        ttk.Button(header, text="新开一局", command=self.new_game, style="Accent.TButton").pack(side="right")
        report = ROOT / "runs/gomoku-v2-50-125-200/training-summary.html"
        if report.is_file():
            ttk.Button(header, text="训练报告", command=lambda: os.startfile(report), style="Header.TButton").pack(side="right", padx=6)
        self.library_button = ttk.Button(header, text="打开棋谱", command=self.show_record_library,
                                         style="Header.TButton")
        self.library_button.pack(side="right")
        self.recent_continue_button = ttk.Button(
            header, text="继续上局", command=lambda: self.open_recent_record(self.continue_record_id),
            style="Header.TButton")

        table = tk.Frame(root, bg=paper, padx=16, pady=14)
        table.pack(fill="both", expand=True)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        board = tk.Frame(table, bg=white, padx=12, pady=10, highlightthickness=1, highlightbackground="#ced5ca")
        board.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        caption = tk.Frame(board, bg=white)
        caption.pack(fill="x", pady=(0, 8))
        tk.Label(caption, textvariable=self.title, bg=white, fg=ink,
                 font=("Microsoft YaHei UI", -21, "bold")).pack(side="left")
        self.summary = tk.Label(caption, bg=white, fg=muted, font=small_font)
        self.summary.pack(side="right")
        # 先为状态文字保留底部空间，让棋盘使用剩余高度。
        footer = tk.Frame(board, bg="#e9f0e7", padx=10, pady=6)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.turn_stone = tk.Canvas(footer, width=22, height=22, bg="#e9f0e7", highlightthickness=0)
        self.turn_stone.pack(side="left", padx=(0, 6))
        self.location = tk.Label(footer, width=3, bg="#e9f0e7", fg=green, font=("Segoe UI", -14, "bold"))
        self.location.pack(side="right")
        self.status_label = tk.Label(footer, textvariable=self.status, bg="#e9f0e7", fg=ink, anchor="w",
                                     font=body_font, justify="left")
        self.status_label.pack(side="left", expand=True, fill="x")
        footer.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(180, e.width-94)))
        self.canvas = tk.Canvas(board, bg="#f6f1e5", highlightthickness=2, highlightbackground="#e3ddcc",
                                highlightcolor=green, takefocus=True)
        self.canvas.pack(fill="both", expand=True)
        self.target = None
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _: self.set_target(None))
        self.canvas.bind("<FocusOut>", lambda _: self.set_target(None))
        for key, direction in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
            self.canvas.bind("<"+key+">", lambda e, d=direction: self.move_target(*d))
        for key in ("space", "Return"):
            self.canvas.bind("<"+key+">", self.play_target)

        panel = tk.Frame(table, bg=white, width=310, padx=14, pady=12,
                         highlightthickness=1, highlightbackground="#ced5ca")
        panel.grid(row=0, column=1, sticky="nsew")
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        self.tabs = ttk.Notebook(panel)
        self.tabs.grid(row=0, column=0, sticky="ew")
        self.setup_tab = ttk.Frame(self.tabs, padding=(2, 9))
        self.review_tab = ttk.Frame(self.tabs, padding=(2, 9))
        self.tabs.add(self.setup_tab, text="对局设置")
        self.tabs.add(self.review_tab, text="棋谱复盘")
        for page in (self.setup_tab, self.review_tab):
            for col in (0, 1):
                page.columnconfigure(col, weight=1, uniform="controls")
        for i, (name, var, values, span) in enumerate([
            ("棋种", self.game_var, tuple(GAMES), 1), ("执子", self.side, ("执黑", "执白"), 1),
            ("陪练对手", self.opponent, (), 2)]):
            row, col = (0, i) if i < 2 else (2, 0)
            ttk.Label(self.setup_tab, text=name, foreground=muted, font=small_font).grid(row=row, column=col, sticky="w")
            combo = ttk.Combobox(self.setup_tab, textvariable=var, values=values, width=5,
                                 state="readonly", font=body_font)
            combo.grid(row=row+1, column=col, columnspan=span, sticky="ew", padx=(0, 4), pady=(3, 8))
            combo.bind("<<ComboboxSelected>>", lambda _: self.new_game())
            if var is self.opponent:
                self.opp_box = combo
        self.forbidden_chk = ttk.Checkbutton(self.setup_tab, text="启用禁手规则（仅五子棋）", variable=self.forbidden_var, onvalue="black", offvalue="off", command=self.new_game)
        self.forbidden_chk.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Button(self.setup_tab, text="导入三档权重", command=self.import_models).grid(row=5, column=0, columnspan=2, sticky="ew", pady=2)
        self.pass_btn = ttk.Button(self.setup_tab, text="停着", command=lambda: self.place(PASS))
        self.pass_btn.grid(row=6, column=0, columnspan=2, sticky="ew", pady=2)
        self.score_btn = ttk.Button(self.setup_tab, text="确认数子", command=self.confirm_score)
        self.resume_btn = ttk.Button(self.setup_tab, text="恢复对弈", command=self.resume_go)
        for col, btn in enumerate((self.score_btn, self.resume_btn)):
            btn.grid(row=7, column=col, sticky="ew", padx=2, pady=2)
        ttk.Separator(self.setup_tab).grid(row=8, column=0, columnspan=2, sticky="ew", pady=(10, 6))
        ttk.Label(self.setup_tab, text="最近落子", font=small_font, foreground=muted).grid(row=9, column=0, sticky="w")
        self.recent = ttk.Label(self.setup_tab, font=body_font, foreground=ink)
        self.recent.grid(row=10, column=0, columnspan=2, sticky="w", pady=(3, 0))
        self.review_btn = ttk.Button(self.review_tab, text="分析关键手", command=self.review, style="Accent.TButton")
        self.review_btn.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.quiz = tk.Listbox(self.review_tab, height=3, exportselection=False, font=small_font, bg="#f5f6f0",
                               fg=ink, selectbackground=green, selectforeground="white", relief="flat",
                               highlightthickness=1, highlightbackground="#dae1d7", highlightcolor=green)
        self.quiz.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.quiz.bind("<<ListboxSelect>>", self.pick_lesson)
        self.review_buttons = []
        for i, (name, action) in enumerate([("上一手", lambda: self.navigate(-1)), ("下一手", lambda: self.navigate(1)),
                                            ("从此处重下", self.retry), ("对照实战", self.compare)]):
            button = ttk.Button(self.review_tab, text=name, command=action)
            button.grid(row=2+i//2, column=i%2, sticky="ew", padx=1, pady=2)
            self.review_buttons.append(button)
        self.branch_box = ttk.Combobox(self.review_tab, state="readonly", textvariable=self.branch_name, width=10, font=small_font)
        self.branch_box.grid(row=4, column=0, columnspan=2, sticky="ew", pady=3)
        self.branch_box.bind("<<ComboboxSelected>>", lambda _: self.open_branch())
        self.delete_branch_button = ttk.Button(self.review_tab, text="删除分支…", command=self.confirm_branch_deletion)
        self.delete_branch_button.grid(row=5, column=0, sticky="ew")
        ttk.Button(self.review_tab, text="回到原局", command=self.original).grid(row=5, column=1, sticky="ew")
        self.practice_panel = ttk.Frame(self.review_tab)
        self.practice_panel.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        self.practice_panel.grid_remove()
        self.practice_buttons = {}
        for i, (key, name, action) in enumerate((
            ("step", "看对手应手", self.practice_step), ("pass", "停着", lambda: self.place(PASS)),
            ("trial", "我的走法", lambda: self.show_practice_line("trial")),
            ("reference", "参考变化", lambda: self.show_practice_line("reference")),
            ("reset", "再试一次", self.practice_reset), ("save", "保存为分支", self.practice_save),
            ("exit", "退出练习", self.practice_exit),
        )):
            self.practice_panel.columnconfigure(i % 2, weight=1, uniform="practice")
            button = ttk.Button(self.practice_panel, text=name, command=action)
            button.grid(row=i//2, column=i%2, sticky="ew", padx=1, pady=1)
            self.practice_buttons[key] = button

        coach_head = tk.Frame(panel, bg=white)
        coach_head.grid(row=1, column=0, sticky="ew", pady=(10, 6))
        tk.Label(coach_head, text="教练提示", bg=white, fg=ink,
                 font=("Microsoft YaHei UI", -18, "bold")).pack(side="left")
        self.hint_btn = ttk.Button(coach_head, text="获取提示", command=self.hint, style="Accent.TButton")
        self.hint_btn.pack(side="right")
        notes_frame = tk.Frame(panel, bg="#edf3e9")
        notes_frame.grid(row=2, column=0, sticky="nsew")
        notes_frame.rowconfigure(0, weight=1)
        notes_frame.columnconfigure(0, weight=1)
        self.note_box = tk.Text(notes_frame, height=3, width=12, wrap="char", font=body_font, bg="#edf3e9",
                                fg=ink, relief="flat", padx=10, pady=8, spacing3=2, state="disabled")
        self.note_box.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(notes_frame, orient="vertical", command=self.note_box.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        def show_scroll(first, last):
            scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scroll.grid_remove()
            else:
                scroll.grid()
        self.note_box.configure(yscrollcommand=show_scroll)
        self.notes.trace_add("write", self.display_notes)
        self.display_notes()
        self.tabs.bind("<<NotebookTabChanged>>", self.fit_tab)

    def fit_tab(self, event=None):
        if event is None:
            self.fit_job = None
        page = self.tabs.nametowidget(self.tabs.select())
        self.tabs.configure(height=page.winfo_reqheight())

    def display_notes(self, *_):
        if not hasattr(self, "note_box"):
            self.update_hint_button()
            return
        self.note_box.configure(state="normal")
        self.note_box.delete("1.0", "end")
        self.note_box.insert("1.0", self.notes.get() or "落子前可向教练获取提示。")
        self.note_box.configure(state="disabled")
        self.update_hint_button()

    def update_hint_button(self):
        step = self.stage if getattr(self, "card", None) else 0
        self.hint_btn.configure(text=("获取提示", "标出区域", "查看变化", "已显示变化")[step])
        done = step == 3 or (step == 0 and hasattr(self, "state") and self.state.ended)
        practice = self.practice_controls()
        self.hint_btn.state(["disabled" if done or self.active or practice else "!disabled"])
        if not practice:
            self.practice_panel.grid_remove()
            for button in self.review_buttons:
                button.state(["!disabled"])
            return
        self.practice_panel.grid()
        for button in self.review_buttons[:3]:
            button.state(["disabled"])
        self.review_buttons[3].state(["!disabled" if practice["canCompare"] else "disabled"])
        self.practice_buttons["step"].configure(
            text="下一步" if practice["line"] == "reference" else "看对手应手")
        if self.state.game == "go":
            self.practice_buttons["pass"].grid()
        else:
            self.practice_buttons["pass"].grid_remove()
        for key, enabled in (
            ("step", practice["canStep"]), ("pass", self.can_pass()),
            ("trial", practice["canCompare"] and practice["line"] != "trial"),
            ("reference", practice["canCompare"] and practice["line"] != "reference"),
            ("save", practice["canSave"]),
        ):
            self.practice_buttons[key].state(["!disabled" if enabled else "disabled"])

    def worker(self):
        while True:
            task = self.jobs.get()
            if task is None:
                self.engines.go.close()
                return
            ticket, fn, done = task
            if ticket != self.ticket:
                continue
            try:
                value = fn()
            except (ValueError, KeyError, IndexError, RuntimeError, OSError) as exc:
                self.results.put((ticket, None, str(exc), done))
            else:
                self.results.put((ticket, value, None, done))

    def poll(self):
        while not self.results.empty():
            ticket, value, error, done = self.results.get()
            if ticket == self.ticket:
                self.active = False
                if error:
                    self.status.set(error)
                else:
                    done(value)
                self.update_hint_button()
        self.poll_id = self.root.after(50, self.poll)

    def cancel(self):
        self.ticket += 1
        self.active = False

    def submit(self, fn, done, status):
        self.cancel()
        self.active = True
        self.status.set(status)
        self.update_hint_button()
        self.jobs.put((self.ticket, fn, done))

    def save(self, record=None):
        if record is None:
            record = self.record
        source = self.record_source if record is self.record else None
        if not record or not (source or record["moves"] or record["branches"]):
            return None
        path, previous = source or (self.record_library.directory / (record["id"] + ".json"), None)
        if previous == record:
            return source
        try:
            self.record_library.write_local(path, record, previous=previous)
        except ValueError as exc:
            raise OSError("原棋谱路径或内容已更改，无法写回。") from exc
        saved = (path, deepcopy(record))
        if record is self.record:
            self.record_source = saved
        self.refresh_recent_records(clear_error=False)
        return saved

    def saved_model_version(self, game, opponent):
        try:
            if game == "go" and opponent == "KataGo":
                if all(path.is_file() for path in (ASSETS / "katago.exe", ASSETS / NETWORK, ROOT / "go_analysis.cfg")):
                    return f"{VERSION}/{NETWORK}"
            elif game == "gomoku" and opponent == TRIAL and self.trial_path.is_file():
                return self.trial_path.name
            elif game == "gomoku" and (opponent in CHECKPOINTS or opponent in LEVELS):
                path, meta = self.engines.gomoku_metadata(opponent)
                if path.is_file() and isinstance(meta["sha256"], str):
                    return meta["sha256"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
            pass  # The record still opens for review when its saved model is unavailable.
        return None

    @staticmethod
    def record_availability(record, version):
        if record["opponent"] == HUMAN:
            return "ready"
        if record["game"] == "gomoku" and record["opponent"] in LEGACY_OPPONENTS:
            return "legacy"
        return "ready" if version and record["model"] in (None, version) else "missing"

    @staticmethod
    def can_continue_record(status, availability):
        return status == "scoring" or (status == "playing" and availability == "ready")

    def refresh_recent_records(self, *, clear_error=True):
        summaries, skipped = self.record_library.refresh()
        duplicates = self.record_library.duplicate_count
        warnings = []
        if skipped:
            warnings.append(f"有 {skipped} 份棋谱无法读取，已跳过。")
        if duplicates:
            warnings.append(f"有 {duplicates} 份棋谱编号重复，列表中每个编号仅显示一份。")
        self.recent_records_warning = "".join(warnings)
        if clear_error:
            self.recent_record_error = ""
        self.library_records = []
        self.continue_record_id = None
        versions = {}
        for summary in summaries:
            game, opponent = summary["game"], summary["opponent"]
            key = (game, opponent)
            if key not in versions:
                versions[key] = self.saved_model_version(game, opponent)
            availability = self.record_availability(summary, versions[key])
            if self.continue_record_id is None and self.can_continue_record(summary["status"], availability):
                self.continue_record_id = summary["id"]
            row = {field: summary[field] for field in
                   ("id", "game", "size", "moves", "status", "opponent", "savedAt", "title", "revision")}
            self.library_records.append(dict(row, availability=availability))
        fields = ("id", "game", "size", "moves", "status", "availability", "title", "revision")
        self.recent_records = [{field: row[field] for field in fields} for row in self.library_records[:RECENT_LIMIT]]
        if self.recent_continue_button is not None:
            if self.continue_record_id:
                self.recent_continue_button.pack(side="right", padx=6, before=self.library_button)
            else:
                self.recent_continue_button.pack_forget()

    def list_records(self):
        self.refresh_recent_records()
        return {"records": self.library_records, "warning": self.recent_records_warning}

    def rename_saved_record(self, record_id, revision, title):
        try:
            title = normalize_record_title(title)
        except ValueError:
            return "棋谱标题请使用 80 个以内的字符，不能含有换行或控制字符。"
        try:
            disk_record, path = self.record_library.read_managed(record_id, revision)
        except (OSError, ValueError):
            return "这份棋谱已移动或更改。请从刷新后的列表重新选择。"
        active = self.record_source is not None and self.record_source[0] == path
        updated = dict(self.record if active else disk_record)
        if title:
            updated["title"] = title
        else:
            updated.pop("title", None)
        try:
            if active and self.record_source[1] != disk_record:
                return "这份棋谱正在使用且已被外部修改。请重新打开后再编辑标题。"
            if updated != disk_record:
                self.record_library.write_local(path, updated, previous=disk_record)
        except (OSError, ValueError):
            return "无法保存棋谱标题，请检查棋谱文件后重试。"
        if active:
            if title:
                self.record["title"] = title
            else:
                self.record.pop("title", None)
            self.record_source = (path, deepcopy(updated))
        return ""

    def delete_saved_record(self, record_id, revision):
        try:
            disk_record, path = self.record_library.read_managed(record_id, revision)
        except (OSError, ValueError):
            return "这份棋谱已移动或更改。请从刷新后的列表重新选择。"
        active = self.record_source is not None and self.record_source[0] == path
        if active and self.record_source[1] != disk_record:
            return "这份棋谱正在使用且已被外部修改。请重新打开后再删除。"
        try:
            if active:
                self.save()
            recycle_file(path)
        except OSError:
            return "无法将棋谱移到 Windows 回收站，请检查棋谱文件后重试。"
        if active:
            self.cancel()
            self.record = self.record_source = None
            self.side.set("执黑")
            self.new_game()
            self.status.set("棋谱已移到回收站。")
        return ""

    def show_record_library(self):
        window = tk.Toplevel(self.root)
        window.title("棋谱库")
        window.transient(self.root)
        window.geometry("900x420")
        window.minsize(720, 320)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill="both", expand=True)

        filters = ttk.Frame(panel)
        filters.pack(fill="x", pady=(0, 10))
        game_filter = ttk.Combobox(filters, values=("全部", *RECORD_GAMES.values()), state="readonly", width=9)
        state_filter = ttk.Combobox(filters, values=("全部", *RECORD_STATES.values()), state="readonly", width=9)
        for title, control in (("棋种", game_filter), ("状态", state_filter)):
            ttk.Label(filters, text=title).pack(side="left", padx=(0, 6))
            control.current(0)
            control.pack(side="left", padx=(0, 16))

        entries = ttk.Frame(panel)
        entries.pack(fill="both", expand=True)
        headings = ("棋谱标题", "棋种与路数", "手数", "状态", "对手", "保存时间")
        table = ttk.Treeview(entries, columns=headings, show="headings", selectmode="browse")
        for heading, width in zip(headings, (156, 112, 60, 74, 150, 140)):
            table.heading(heading, text=heading, anchor="w")
            table.column(heading, width=width, minwidth=54, stretch=True)
        scrollbar = ttk.Scrollbar(entries, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)

        feedback = ttk.Label(panel, wraplength=610)
        feedback.pack(fill="x", pady=(6, 0))
        footer = ttk.Frame(panel)
        footer.pack(fill="x", pady=(10, 0))
        rows = {}

        def close(focus):
            window.destroy()
            focus.focus_set()

        def selected_row():
            selection = table.selection()
            return rows.get(selection[0]) if selection else None

        def select(_event=None):
            row = selected_row()
            for button in (action, more):
                button.state(["!disabled" if row else "disabled"])
            label = "打开选中棋谱"
            if row:
                label = "打开复盘"
                if self.can_continue_record(row["status"], row["availability"]):
                    label = "继续数子" if row["status"] == "scoring" else "续下"
            action.configure(text=label)

        def render(_event=None, error=""):
            previous = table.selection()
            rows.clear()
            table.delete(*table.get_children())
            for row in self.library_records:
                game, status = RECORD_GAMES[row["game"]], RECORD_STATES[row["status"]]
                if game_filter.current() and game_filter.get() != game:
                    continue
                if state_filter.current() and state_filter.get() != status:
                    continue
                saved = datetime.fromtimestamp(row["savedAt"] / 1000).strftime("%Y-%m-%d %H:%M")
                model = {"legacy": "（旧版权重）", "missing": "（权重不可用）"}.get(row["availability"], "")
                rows[row["id"]] = row
                table.insert("", "end", iid=row["id"], values=(
                    row["title"] or f"{game} · {row['size']} 路",
                    f"{game} · {row['size']} 路", row["moves"], status, row["opponent"] + model, saved))
            if previous and previous[0] in rows:
                table.selection_set(previous)
            messages = [error, self.recent_records_warning]
            if not rows:
                messages.append("没有符合条件的棋谱。" if self.library_records else "暂无保存的棋谱。")
            feedback.configure(text="\n".join(filter(None, messages)))
            select()

        def open_selected(_event=None):
            selection = table.selection()
            if selection:
                if self.open_recent_record(selection[0], notify=False):
                    close(self.canvas)
                else:
                    render(error=self.recent_record_error)
            return "break"

        def open_external():
            opened, error = self.open_game(parent=window, notify=False)
            if opened:
                close(self.canvas)
            elif error:
                render(error=error)

        def refresh():
            self.list_records()
            render()

        def rename():
            row = selected_row()
            if not row:
                return
            title = simpledialog.askstring("重命名棋谱", "棋谱标题（留空恢复默认）", parent=window, initialvalue=row["title"])
            if title is not None:
                error = self.rename_saved_record(row["id"], row["revision"], title)
                self.list_records()
                render(error=error)

        def delete():
            row = selected_row()
            if not row:
                return
            name = row["title"] or f"{RECORD_GAMES[row['game']]} · {row['size']} 路"
            if messagebox.askyesno("删除对局", f"将「{name}」及其重下分支移到 Windows 回收站？",
                                   parent=window, icon=messagebox.WARNING, default=messagebox.NO):
                error = self.delete_saved_record(row["id"], row["revision"])
                self.list_records()
                render(error=error)

        ttk.Button(filters, text="刷新", command=refresh).pack(side="right")
        ttk.Button(footer, text="打开外部 JSON…", command=open_external).pack(side="left")
        ttk.Button(footer, text="关闭", command=lambda: close(self.library_button)).pack(side="right")
        action = ttk.Button(footer, command=open_selected, style="Accent.TButton")
        action.pack(side="right", padx=6)
        more = ttk.Menubutton(footer, text="更多")
        menu = tk.Menu(more, tearoff=False)
        menu.add_command(label="重命名…", command=rename)
        menu.add_command(label="删除对局…", command=delete)
        more.configure(menu=menu)
        more.pack(side="right")
        game_filter.bind("<<ComboboxSelected>>", render)
        state_filter.bind("<<ComboboxSelected>>", render)
        table.bind("<<TreeviewSelect>>", select)
        table.bind("<Double-1>", open_selected)
        table.bind("<Return>", open_selected)
        window.bind("<Escape>", lambda _event: close(self.library_button))
        window.protocol("WM_DELETE_WINDOW", lambda: close(self.library_button))
        refresh()
        window.wait_visibility()
        window.grab_set()
        table.focus_set()

    def opponent_choices(self, game):
        options = ["KataGo"] if game == "go" else []
        if game == "gomoku":
            if (self.engines.checkpoints / "manifest.json").is_file():
                options.extend(CHECKPOINTS)
            if (self.engines.folder / "manifest.json").is_file():
                options.extend(LEVELS)
        options.append(HUMAN)
        if game == "gomoku" and self.trial_path.is_file():
            options.append(TRIAL)
        return options

    def choices(self, game, saved_opponent=None):
        options = self.opponent_choices(game)
        self.opponent_options = options
        self.set_opponent_choices(options)
        if self.opponent.get() not in options and self.opponent.get() != saved_opponent:
            self.opponent.set(options[0])

    def set_opponent_choices(self, options):
        self.opp_box["values"] = options

    def show_setup(self):
        self.tabs.select(self.setup_tab)

    def show_review(self):
        self.tabs.select(self.review_tab)

    def clear_lessons(self):
        self.quiz.delete(0, "end")
        self.review_curve = []
        self.review_candidates = {}
        self._policy_cache = (None, [])

    def present_lessons(self):
        self.quiz.delete(0, "end")
        for card in self.cards:
            self.quiz.insert("end", f"第 {self.move_number(card.ply)} 手")

    def present_selected_lesson(self, index):
        self.quiz.selection_clear(0, "end")
        self.quiz.selection_set(index)

    def show_error(self, title, message):
        messagebox.showerror(title, message)

    def show_info(self, title, message):
        messagebox.showinfo(title, message)

    def confirm_model_upgrade(self, opponent):
        return messagebox.askyesno("用新版权重续下", f"是否用「{opponent}」续下？\n程序会另存一份棋谱。",
                                   parent=self.root)

    def present_branch(self):
        self.branch_box["values"] = [f"分支 {i+1} · 第 {self.move_number(b['ply'])} 手"
                                     for i, b in enumerate(self.record["branches"])]
        self.delete_branch_button.state(["!disabled" if self.mode == "branch" else "disabled"])
        if self.mode == "branch":
            self.branch_box.current(self.branch)
        else:
            self.branch_name.set("已保存的重下分支")

    def new_game(self):
        self.save()
        game, size = GAMES[self.game_var.get()]
        self.choices(game)
        forbidden = normalize_forbidden(self.forbidden_var.get()) if hasattr(self, "forbidden_var") and game == "gomoku" else "off"
        undo_limit = int(self.undo_limit_var.get()) if hasattr(self, "undo_limit_var") else 3
        rules = rules_for(game, size, forbidden)
        self.record = dict(id=new_record_id(),
                           game=game, size=size, rules=rules, opponent=self.opponent.get(),
                           player=1 if self.side.get() == "执黑" else -1, moves=[], branches=[], dead=[],
                           scored=False, model=None, undo_limit=undo_limit, undo_used=0)
        self.record_source = None
        self.reset_view()

    def reset_view(self, *, review_only=False):
        self.cancel()
        self.branch_revision += 1
        legacy = self.record["game"] == "gomoku" and self.record["opponent"] in LEGACY_OPPONENTS
        reviewing = legacy or review_only
        self.mode, self.cursor, self.branch = ("review" if reviewing else "play"), len(self.record["moves"]), None
        self.practice, self.lesson_index = None, None
        self.cards, self.card, self.stage = [], None, 0
        self.review_curve = []
        self.review_candidates = {}
        self._policy_cache = (None, [])
        self.clear_lessons()
        self.notes.set("")
        if reviewing:
            self.show_review()
        else:
            self.show_setup()
        self.update_board()
        if legacy and not self.state.ended:
            self.status.set("此棋谱使用旧版权重。选择「回到原局」可另存并用新版权重续下。")
        elif self.record["opponent"] in LEVELS and not (self.engines.folder / "manifest.json").exists():
            self.status.set("这盘棋使用导入权重。可导入原权重，或用内置三档新开一局。")
        self.maybe_ai()

    def select_models_folder(self, *, parent=None):
        return filedialog.askdirectory(title="选择含 manifest.json 的正式权重目录",
                                       parent=self.root if parent is None else parent)

    def import_models(self):
        folder = self.select_models_folder()
        if not folder:
            return
        candidate = Engines(folder)
        try:
            package = Path(folder)
            manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
            report = json.loads((package / "evaluation.json").read_text(encoding="utf-8"))
            rounds = [manifest["levels"][level]["round"] for level in LEVELS]
            if (not report["passed"] or rounds != report["rounds"] or manifest["run_id"] != report["run_id"]
                    or not qualifies(report["adjacent"], report["tactics"][str(rounds[-1])])):
                raise ValueError("此权重包缺少对应的三档通过记录")
            for level in LEVELS:
                _, record = candidate.gomoku(level)
                if report["hashes"][str(record["round"])] != record["sha256"]:
                    raise ValueError("权重与所附验收报告不匹配")
        except (OSError, KeyError, RuntimeError, ValueError) as error:
            self.show_error("权重导入失败", str(error))
            return
        # 复制已校验的完整包，下一次启动仍可离线使用。
        import shutil
        import tempfile
        target = ROOT / "models/gomoku"
        if Path(folder).resolve() != target.resolve():
            if target.exists():
                self.show_info("已有三档", "当前已有正式权重包，请先保留原包并将新包放到 models/gomoku。")
                return
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                bundle = Path(tmp) / "gomoku"
                bundle.mkdir()
                for filename in ["manifest.json", "evaluation.json", *(manifest["levels"][k]["file"] for k in LEVELS)]:
                    shutil.copy2(Path(folder) / filename, bundle / filename)
                bundle.rename(target)
        self.choices(self.record["game"])
        self.refresh_recent_records()
        self.status.set("三档权重已导入，可以开始五子棋陪练。")

    def select_record_file(self, *, parent=None):
        return filedialog.askopenfilename(title="打开棋谱", initialdir=SAVES,
                                          filetypes=[("棋习棋谱", "*.json")],
                                          parent=self.root if parent is None else parent)

    def select_sgf_open_file(self, *, parent=None):
        return filedialog.askopenfilename(title="导入围棋 SGF 棋谱", initialdir=SAVES,
                                          filetypes=[("SGF 围棋棋谱", "*.sgf"), ("所有文件", "*.*")],
                                          parent=self.root if parent is None else parent)

    def select_sgf_save_file(self, *, parent=None):
        default_name = (self.record.get("title") or self.record.get("id") or "qixi-go") + ".sgf"
        return filedialog.asksaveasfilename(title="导出围棋 SGF 棋谱", initialdir=SAVES,
                                            initialfile=default_name, defaultextension=".sgf",
                                            filetypes=[("SGF 围棋棋谱", "*.sgf")],
                                            parent=self.root if parent is None else parent)

    def import_sgf_file(self, path):
        from sgf import parse_sgf
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        parsed = parse_sgf(text)
        replay("go", parsed["moves"], parsed["size"])
        record = {
            "id": new_record_id(),
            "game": "go",
            "size": parsed["size"],
            "rules": rules_for("go", parsed["size"]),
            "player": 1,
            "opponent": self.opponent_choices("go")[0],
            "model_version": self.saved_model_version("go", self.opponent_choices("go")[0]),
            "moves": list(parsed["moves"]),
            "dead": [],
            "scored": False,
            "branches": [],
        }
        if parsed.get("title"):
            record["title"] = parsed["title"]
        opened = self.load_record(record, path=None, notify=False)
        if not opened:
            raise OSError(SWITCH_SAVE_ERROR)
        self.save()
        if hasattr(self, "enter_review"):
            self.enter_review()
        else:
            self.mode = "review"
            self.cursor = len(self.record["moves"])
            self.show_review()
            self.update_board()
        self.refresh_recent_records()
        return True

    def import_sgf(self, *, parent=None, notify=True):
        def fail(message):
            if notify:
                self.show_error("无法导入 SGF", message)
            return False, message

        try:
            name = self.select_sgf_open_file() if parent is None else self.select_sgf_open_file(parent=parent)
            if not name:
                return False, ""
            self.import_sgf_file(name)
            return True, ""
        except (OSError, ValueError, KeyError, TypeError, tk.TclError) as exc:
            return fail(str(exc) or "无法读取所选 SGF 文件。")

    def export_sgf_file(self, path):
        from sgf import export_sgf
        if self.record.get("game") != "go":
            raise ValueError("仅围棋对局支持导出 SGF。")
        content = export_sgf(self.record)
        Path(path).write_text(content, encoding="utf-8")
        return True

    def export_sgf(self, *, parent=None, notify=True):
        def fail(message):
            if notify:
                self.show_error("无法导出 SGF", message)
            return False, message

        if self.record.get("game") != "go":
            return fail("仅围棋对局支持导出 SGF。")
        try:
            name = self.select_sgf_save_file() if parent is None else self.select_sgf_save_file(parent=parent)
            if not name:
                return False, ""
            self.export_sgf_file(name)
            self.status.set(f"已导出 SGF：{Path(name).name}")
            return True, ""
        except (OSError, ValueError, tk.TclError) as exc:
            return fail(str(exc) or "导出 SGF 失败。")

    def open_game(self, *, parent=None, notify=True):
        def fail(message):
            if notify:
                self.show_error("无法打开棋谱", message)
            return False, message

        try:
            name = self.select_record_file() if parent is None else self.select_record_file(parent=parent)
            if not name:
                return False, ""
            path = Path(name).absolute()
            local = path.parent == self.record_library.directory.absolute()
            record = self.record_library.read_local(path) if local else read_record(path)
        except (OSError, ValueError, KeyError, TypeError, tk.TclError):
            return fail("无法读取所选文件，请选择有效的棋习 JSON 棋谱。")
        if not local:
            self.refresh_recent_records(clear_error=False)
            if (any(row["id"] == record["id"] for row in self.library_records)
                    or os.path.lexists(SAVES / (record["id"] + ".json"))):
                record["id"] = new_record_id()
        opened = self.load_record(record, path=path if local else None, notify=False)
        return (True, "") if opened else fail(SWITCH_SAVE_ERROR)

    def open_recent_record(self, record_id, *, notify=True):
        self.recent_record_error = ""
        try:
            record, path = self.record_library.read_saved_entry(record_id)
        except FileNotFoundError:
            message = "找不到这份棋谱，已刷新棋谱库。"
        except (OSError, ValueError, KeyError, TypeError):
            message = "这份棋谱已变更或无法读取，已刷新棋谱库。"
        else:
            return self.load_record(record, path=path, from_library=True, notify=notify)
        self.refresh_recent_records()
        self.recent_record_error = message
        if notify:
            self.show_error("无法打开棋谱", message)
        return False

    def load_record(self, record, *, path=None, from_library=False, notify=True):
        same_source = self.record_source == (path, record)
        try:
            self.save()
        except OSError:
            if from_library:
                self.recent_record_error = SWITCH_SAVE_ERROR
            if notify:
                self.show_error("无法切换棋谱", SWITCH_SAVE_ERROR)
            return False
        if same_source:
            record = self.record  # Saving above may have advanced this particular file.
        review_only = False
        availability = "ready"
        if from_library:
            availability = self.record_availability(record, self.saved_model_version(record["game"], record["opponent"]))
            status = summarize_record(record)["status"]
            review_only = not self.can_continue_record(status, availability)
        self.record = record
        if hasattr(self, "forbidden_var"):
            self.forbidden_var.set(forbidden_mode(record.get("rules", "")) if record["game"] == "gomoku" else "off")
        self.record_source = (path, deepcopy(record)) if path is not None else None
        self.game_var.set(GAME_LABELS[record["game"], record["size"]])
        self.opponent.set(record["opponent"])
        self.choices(record["game"], saved_opponent=record["opponent"])
        self.side.set("执黑" if record["player"] == 1 else "执白")
        self.reset_view(review_only=review_only)
        if record["game"] == "gomoku" and record["moves"]:
            self._update_gomoku_curve(full=True)
        if from_library and availability == "missing" and status == "playing":
            self.status.set("原陪练引擎或权重不可用，已打开棋谱复盘。")
        return True

    def at_final_score(self):
        return (self.mode == "review" and self.cursor == len(self.record["moves"])
                and self.state.game == "go" and self.state.passes == 2 and self.record["scored"])

    def history(self):
        if self.mode == "branch":
            b = self.record["branches"][self.branch]
            return self.record["moves"][:b["ply"]] + b["moves"]
        if self.mode == "practice":
            return self.record["moves"][:self.cursor] + self.practice_moves()
        return self.record["moves"][:self.cursor]

    def move_number(self, ply):
        return sum(move != RESUME for move in self.record["moves"][:ply]) + 1

    def can_pass(self):
        if self.state.game != "go" or self.state.ended or self.mode == "review":
            return False
        if self.ai_turn():
            return False
        return self.mode != "practice" or self.practice.move is None

    def update_board(self):
        moves = self.history()
        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        self.state = replay(self.record["game"], moves, self.record["size"], forbidden=forbidden)[-1]
        s = self.state
        self.title.set(f"{self.game_var.get()}  /  {sum(p != RESUME for p in moves)} 手")
        desc = (f"{s.size} 路 · 面积计分 · 白贴 7.5 点" if s.game == "go"
                else f"{s.size} × {s.size} · {'连珠禁手规则' if getattr(s, 'forbidden', False) else '自由规则'} · 五连及以上获胜")
        fmt = {"play": "对局", "review": "回放", "branch": "重下分支", "practice": "关键手练习"}[self.mode]
        self.summary.config(text=fmt + "   ·   " + desc)
        turns = [p for p in moves if p != RESUME]
        self.recent.configure(text="   ".join(("黑" if i % 2 == 0 else "白") + " " + label(p, s.size)
                                            for i, p in list(enumerate(turns))[-3:]) or "等待首手")
        scoring = s.game == "go" and s.passes == 2 and self.mode == "play"
        self.review_btn.state(["!disabled" if self.record["moves"] and self.mode != "practice" else "disabled"])
        for btn, show in ((self.pass_btn, s.game == "go" and not s.ended and self.mode != "practice"),
                          (self.score_btn, scoring), (self.resume_btn, scoring)):
            if show:
                btn.grid()
            else:
                btn.grid_remove()
        for button, enabled in [(self.pass_btn, self.can_pass()),
                                (self.score_btn, scoring and not self.record["scored"]), (self.resume_btn, scoring)]:
            button.state(["!disabled" if enabled else "disabled"])
        self.present_branch()
        if s.result is not None:
            self.status.set("和棋" if s.result == 0 else COLORS[s.result] + "方连五获胜")
        elif self.mode == "branch" and s.game == "go" and s.passes == 2:
            self.status.set("双方停着，分支对局结束。")
        elif scoring or self.at_final_score():
            self.show_score()
        else:
            self.status.set("轮到" + COLORS[s.turn] + "方落子")
        self.turn_stone.delete("all")
        if not s.ended:
            self.turn_stone.create_oval(3, 3, 19, 19, fill="#252923" if s.turn == 1 else "#fffefa", outline="#67796d")
        else:
            self.turn_stone.create_text(11, 11, text="终", fill="#27573e", font=("Microsoft YaHei UI", -13, "bold"))
        self.target = None
        self.update_hint_button()
        if self.fit_job is None:
            self.fit_job = self.root.after_idle(self.fit_tab)
        self.draw()

    def draw(self):
        if not hasattr(self, "state"):
            return
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        size = max(1, min(w, h) - 16)
        self.step = step = size / (self.state.size + 0.55)
        self.x0, self.y0 = (w-(self.state.size-1)*step)/2, (h-(self.state.size-1)*step)/2
        x0, y0 = self.x0, self.y0
        left, top = (w-size)/2, (h-size)/2
        right, bottom = left+size, top+size
        c.delete("all")
        c.create_rectangle(left+2, top+3, right+2, bottom+3, fill="#c7b79a", outline="")
        c.create_rectangle(left, top, right, bottom, fill="#e7bd82", outline="#b89362")
        c.create_rectangle(left+3, top+3, right-3, bottom-3, outline="#f5d7a5")
        end_x, end_y = x0+(self.state.size-1)*step, y0+(self.state.size-1)*step
        axis_font = ("Segoe UI", -max(10, min(13, int(step*.25))), "bold")
        for i in range(self.state.size):
            x, y = x0+i*step, y0+i*step
            c.create_line(x, y0, x, end_y, fill="#775b39")
            c.create_line(x0, y, end_x, y, fill="#775b39")
            c.create_text(x, y0-step*.54, text=GTP_COLUMNS[i], fill="#61472f", font=axis_font)
            c.create_text(x0-step*.53, y, text=str(self.state.size-i), fill="#61472f", font=axis_font)
        if self.state.size == 19:
            stars = [(x, y) for x in (3, 9, 15) for y in (3, 9, 15)]
        else:
            edge = 3 if self.state.size == 15 else 2
            far = self.state.size - 1 - edge
            center = self.state.size // 2
            stars = [(x, y) for x in (edge, far) for y in (edge, far)]
            stars.append((center, center))
        for col, row in stars:
            x, y = x0+col*step, y0+row*step
            r = max(2, step*.052)
            c.create_oval(x-r, y-r, x+r, y+r, fill="#634831", outline="")
        marked = set(self.state.winning)
        if self.card and self.stage >= 2:
            marked.update(self.card.region)
        dead = self.record["dead"] if self.mode == "play" and self.state.passes == 2 else ()
        moves = self.history()
        last = moves[-1] if moves else None
        for p, color in enumerate(self.state.board):
            x, y = x0+p%self.state.size*step, y0+p//self.state.size*step
            if color:
                r = step*.425
                c.create_oval(x-r+1, y-r+2, x+r+1, y+r+2, fill="#ac895d", outline="")
                fill, edge = ("#292e2a", "#171d19") if color == 1 else ("#fffdf6", "#b4a991")
                c.create_oval(x-r, y-r, x+r, y+r, fill=fill, outline=edge)
                c.create_arc(x-r+2, y-r+2, x+r-2, y+r-2, start=55, extent=68,
                             style="arc", outline="#505751" if color == 1 else "white", width=2)
            if p in marked:
                r = step*.25
                c.create_rectangle(x-r, y-r, x+r, y+r, outline="#bf5824", width=3)
            if p == last and color:
                r = max(3, step*.105)
                c.create_oval(x-r, y-r, x+r, y+r, outline="#fff0ab" if color == 1 else "#885024", width=2)
            if p in dead:
                c.create_text(x, y, text="×", fill="#c53e25", font=("Segoe UI", -20, "bold"))
        self.draw_target()

    def draw_target(self):
        c = self.canvas
        c.delete("target")
        self.location.configure(text="" if self.target is None else label(self.target, self.state.size))
        if self.target is None:
            return
        x = self.x0 + (self.target % self.state.size)*self.step
        y = self.y0 + (self.target // self.state.size)*self.step
        r = self.step*.43
        for dx, dy in ((-1,-1), (1,-1), (-1,1), (1,1)):
            c.create_line(x+dx*r*.48, y+dy*r, x+dx*r, y+dy*r, x+dx*r, y+dy*r*.48,
                          width=2, fill="#265a46", tags="target")

    def set_target(self, p):
        if p != self.target:
            self.target = p
            self.draw_target()

    def point_at(self, event):
        x = round((event.x-self.x0)/self.step)
        y = round((event.y-self.y0)/self.step)
        return y*self.state.size+x if 0 <= x < self.state.size and 0 <= y < self.state.size else None

    def hover(self, event):
        self.set_target(self.point_at(event))

    def move_target(self, dx, dy):
        p = self.target if self.target is not None else (self.state.size*self.state.size)//2
        x = max(0, min(self.state.size-1, p%self.state.size + dx))
        y = max(0, min(self.state.size-1, p//self.state.size + dy))
        self.set_target(y*self.state.size+x)
        return "break"

    def play_target(self, event):
        self.place(self.target if self.target is not None else (self.state.size*self.state.size)//2)
        return "break"

    def click(self, event):
        self.canvas.focus_set()
        point = self.point_at(event)
        if point is not None:
            self.place(point)

    def place(self, point):
        s = self.state
        if self.mode == "practice":
            self.practice_place(point)
            return
        if self.mode == "review":
            self.status.set("点击「从此处重下」可以尝试自己的走法。")
            return
        if self.mode == "play" and s.passes == 2 and point >= 0 and s.board[point] and not self.record["scored"]:
            dead = set(self.record["dead"])
            dead.symmetric_difference_update(group(s.board, point)[0])
            self.record["dead"] = sorted(dead)
            self.update_board()
            self.save()
            return
        if self.ai_turn():
            if self.mode == "play" and not self.active:
                self.status.set("当前轮到 AI。如权重尚未就绪，可选择本地双人。")
            return
        self.append_move(point)

    def undo_steps_available(self):
        if not getattr(self, "record", None) or self.mode != "play" or self.active or self.state.ended:
            return 0
        limit = int(self.record.get("undo_limit", 0))
        used = int(self.record.get("undo_used", 0))
        if limit <= 0 or used >= limit:
            return 0
        moves = self.record["moves"]
        if not moves:
            return 0
        if self.record["opponent"] == HUMAN:
            return 1
        # 人机对弈：若当前轮到玩家，撤回 AI 应手 + 玩家上一手（2 手）；若轮到 AI，撤回玩家刚落的一手（1 手）
        if self.state.turn == self.record["player"]:
            return 2 if len(moves) >= 2 else 0
        return 1

    def can_undo(self):
        return self.undo_steps_available() > 0

    def undo_move(self):
        steps = self.undo_steps_available()
        if steps <= 0:
            limit = int(self.record.get("undo_limit", 0))
            if limit <= 0:
                raise ValueError("本局不允许悔棋")
            if int(self.record.get("undo_used", 0)) >= limit:
                raise ValueError("本局悔棋次数已用完")
            raise ValueError("当前局面无法悔棋")
        self.cancel()
        del self.record["moves"][-steps:]
        self.record["undo_used"] = int(self.record.get("undo_used", 0)) + 1
        self.record["dead"] = []
        self.cursor = len(self.record["moves"])
        self.stage, self.card = 0, None
        self.notes.set("")
        self.save()
        self.update_board()
        remaining = max(0, int(self.record.get("undo_limit", 0)) - int(self.record.get("undo_used", 0)))
        self.status.set(f"已悔棋，本局剩余 {remaining} 次。")

    def append_move(self, point):
        try:
            self.state.play(point)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.cancel()
        if self.mode == "branch":
            branch = self.record["branches"][self.branch]
            branch["moves"].append(point)
            try:
                self.save()
            except OSError:
                branch["moves"].pop()
                self.update_board()
                self.status.set("分支未能保存，重新选择分支后可重试。" if self.ai_turn()
                                else "分支未能保存，请重试。")
                return
        else:
            self.record["moves"].append(point)
            self.cursor += 1
        self.stage, self.card = 0, None
        self.notes.set("")
        if self.mode != "branch":
            self.save()
        self.update_board()
        if self.mode == "play" and self.record["game"] == "gomoku":
            self._update_gomoku_curve(full=False)
        self.maybe_ai()

    def _gomoku_eval_net(self):
        opponent = self.record["opponent"]
        if opponent == TRIAL:
            return self.trial()
        if opponent in CHECKPOINTS or opponent in LEGACY_OPPONENTS or opponent == HUMAN:
            net, _ = self.engines.gomoku(next(reversed(CHECKPOINTS)))
            return net
        return None

    def _record_winrate(self, ply, winrate):
        if ply <= 0 or not isinstance(winrate, (int, float)):
            return
        wr = round(max(0.0, min(1.0, float(winrate))), 3)
        self.review_curve = [pt for pt in self.review_curve if pt["ply"] != ply]
        self.review_curve.append({"ply": ply, "winrate": wr})
        self.review_curve.sort(key=lambda pt: pt["ply"])

    def _update_gomoku_curve(self, full=False):
        try:
            from coach import eval_gomoku_winrate, gomoku_curve
            net = self._gomoku_eval_net()
            if net is None:
                return
            moves = self.record["moves"] if full else self.history()
            total_ply = sum(p != RESUME for p in moves)
            if total_ply == 0:
                self.review_curve = []
                self._policy_cache = (None, [])
                return
            if full or len(self.review_curve) < total_ply - 1:
                forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
                self.review_curve = gomoku_curve(net, moves, self.record["size"], forbidden=forbidden)
            else:
                wr = eval_gomoku_winrate(net, self.state)
                self.review_curve = [pt for pt in self.review_curve if pt["ply"] != total_ply]
                self.review_curve.append({"ply": total_ply, "winrate": round(wr, 3)})
                self.review_curve.sort(key=lambda pt: pt["ply"])
        except Exception:
            pass

    def gomoku_live_candidates(self):
        if not getattr(self, "record", None) or not isinstance(self.record, dict) or "game" not in self.record:
            return []
        key = (self.record["game"], self.record["size"], self.record["opponent"], tuple(self.state.board), self.state.turn)
        if self._policy_cache[0] == key:
            return list(self._policy_cache[1])
        try:
            net = self._gomoku_eval_net()
            if net is None:
                return []
            from coach import eval_gomoku_policy
            cands = eval_gomoku_policy(net, self.state)
            self._policy_cache = (key, tuple(cands))
            return list(cands)
        except Exception:
            return []

    def show_score(self):
        b,w = area_score(self.state.board, self.record["dead"])
        result = f"黑 {b} · 白 {w:g}（含贴点），{'黑' if b>w else '白'}胜 {abs(b-w):g} 点"
        self.status.set(result if self.record["scored"] else "待确认 · "+result+"。点击棋块标记死子，或恢复对弈。")

    def confirm_score(self):
        self.cancel()
        self.record["scored"] = True
        self.save()
        self.update_board()

    def resume_go(self):
        self.record["dead"], self.record["scored"] = [], False
        self.append_move(RESUME)

    def trial(self):
        if self.trial_net is None:
            self.trial_net = load_net(self.trial_path)[0]
        return self.trial_net

    def maybe_ai(self):
        record, s = self.record, self.state
        if not self.ai_turn() or self.active:
            return
        if self.mode == "branch":
            availability = self.record_availability(record, self.saved_model_version(record["game"], record["opponent"]))
            if availability != "ready":
                self.status.set("原陪练引擎或权重不可用，或权重版本不匹配。")
                return
        moves = self.history()
        mode, branch = self.mode, self.branch
        def think():
            if s.game == "go":
                r = self.engines.go.analyze(moves, 48, size=s.size)
                choice = min(r["moveInfos"], key=lambda m: m["order"])
                before_wr = (r.get("rootInfo") or {}).get("winrate")
                after_wr = choice.get("winrate")
                from coach import _extract_go_candidates
                cands = _extract_go_candidates(r, s.size)
                return go_point(choice["move"], s.size), f"{VERSION}/{NETWORK}", (before_wr, after_wr, cands)
            if record["opponent"] == TRIAL:
                net, version = self.trial(), self.trial_path.name
            else:
                net, meta = self.engines.gomoku(record["opponent"])
                version = meta["sha256"]
            return best(searches(net, [s], 64)[0]), version, None
        def done(pair):
            if (self.record is not record or self.mode != mode or self.branch != branch
                    or self.history() != moves):
                return
            move, version, extra = pair if len(pair) == 3 else (pair[0], pair[1], None)
            if record["model"] and record["model"] != version:
                self.status.set("原陪练权重版本不匹配。" if mode == "branch"
                                else "当前模型版本与保存的对局不同，请新开一局。")
                return
            if mode == "play":
                record["model"] = version
                if s.game == "go" and extra is not None:
                    before_wr, after_wr, cands = extra
                    before_ply = sum(p != RESUME for p in moves)
                    if before_ply > 0:
                        self._record_winrate(before_ply, before_wr)
                    self._record_winrate(before_ply + 1, after_wr)
                    if cands:
                        self.review_candidates[len(moves)] = cands
            self.append_move(move)
        self.submit(think, done, "AI 思考中…")

    def ai_turn(self):
        return (self.mode in ("play", "branch") and not self.state.ended
                and self.record["opponent"] != HUMAN
                and self.state.turn != self.record["player"])

    def original(self):
        record = self.record
        forbidden = normalize_forbidden(record.get("forbidden", forbidden_mode(record.get("rules", ""))))
        opponent = LEGACY_OPPONENTS.get(record["opponent"]) if record["game"] == "gomoku" else None
        if opponent and not replay(record["game"], record["moves"], record["size"], forbidden=forbidden)[-1].ended:
            if opponent not in self.opponent_choices("gomoku"):
                self.status.set("新版五子棋权重未就绪。")
                return
            if not self.confirm_model_upgrade(opponent):
                return
            continued = deepcopy(record)
            continued.update(id=new_record_id(), opponent=opponent, model=None)
            try:
                source = self.save(continued)
            except OSError as exc:
                self.show_error("无法另存棋谱", str(exc))
                return
            self.record = continued
            self.record_source = source
            self.branch_revision += 1
            self.opponent.set(opponent)
            self.choices("gomoku")
            self.show_setup()
        self.cancel()
        self.mode, self.cursor = "play", len(self.record["moves"])
        self.practice, self.lesson_index = None, None
        self.card, self.stage = None, 0
        self.notes.set("")
        self.update_board()
        self.maybe_ai()

    def navigate(self, delta):
        if self.mode == "practice":
            return
        self.cancel()
        if self.mode == "branch":
            self.cursor = self.record["branches"][self.branch]["ply"]
        self.cursor = max(0, min(len(self.record["moves"]), self.cursor+delta))
        self.mode, self.card, self.stage = "review", None, 0
        self.lesson_index = None
        self.notes.set("")
        self.update_board()

    def jump(self, ply):
        if self.mode == "practice":
            return
        moves = self.record["moves"]
        cursor = 0
        counted = 0
        for i, m in enumerate(moves):
            if m != RESUME:
                if counted == ply:
                    break
                counted += 1
            cursor = i + 1
        if counted < ply and ply == len([p for p in moves if p != RESUME]):
            cursor = len(moves)

        for i, card in enumerate(self.cards):
            if card.ply == cursor:
                self.select_lesson(i)
                return

        self.cancel()
        self.cursor = max(0, min(len(moves), cursor))
        self.mode = "review"
        self.card = None
        self.stage = 0
        self.lesson_index = None
        self.notes.set("")
        self.update_board()

    def retry(self):
        if self.state.ended or self.mode in ("branch", "practice"):
            self.status.set("请先回到原局中想重试的那一手。")
            return
        if self.mode == "review" and self.lesson_index is not None and self.cursor == self.card.ply:
            self.practice_reset()
            return
        branches = self.record["branches"]
        branches.append({"ply": self.cursor, "moves": []})
        try:
            self.save()
        except OSError:
            branches.pop()
            self.status.set("未能保存新分支，请重试。")
            return
        self.branch_revision += 1
        self.open_saved_branch(len(branches) - 1)

    def open_branch(self):
        index = self.branch_box.current()
        if index >= 0:
            self.open_saved_branch(index)

    def open_saved_branch(self, index):
        self.cancel()
        self.mode, self.branch = "branch", index
        self.practice, self.lesson_index = None, None
        self.card, self.stage = None, 0
        self.notes.set("")
        self.update_board()
        self.maybe_ai()

    def confirm_branch_deletion(self):
        if self.mode != "branch":
            return
        index, revision = self.branch, self.branch_revision
        move = self.move_number(self.record["branches"][index]["ply"])
        if messagebox.askyesno("删除重下分支", f"删除「分支 {index + 1} · 第 {move} 手」？",
                               parent=self.root, icon=messagebox.WARNING, default=messagebox.NO):
            error = self.delete_saved_branch(index, revision)
            if error:
                self.show_error("无法删除分支", error)

    def delete_saved_branch(self, index, revision):
        branches = self.record["branches"]
        if (self.mode not in ("review", "branch") or revision != self.branch_revision
                or not 0 <= index < len(branches)):
            return "分支列表已变更，请重新选择要删除的分支。"
        removed = branches.pop(index)
        try:
            self.save()
        except OSError:
            branches.insert(index, removed)
            return "无法保存分支变更，请检查棋谱文件后重试。"
        self.branch_revision += 1
        if self.mode == "branch" and self.branch == index:
            self.cancel()
            self.mode, self.cursor, self.branch = "review", removed["ply"], None
            self.card, self.lesson_index, self.stage = None, None, 0
            self.notes.set("")
            self.show_review()
            self.update_board()
        elif self.mode == "branch" and self.branch > index:
            self.cancel()
            self.branch -= 1
            self.update_board()
            self.maybe_ai()
        else:
            self.present_branch()
        return ""

    def compare(self):
        if self.mode == "practice":
            self.show_practice_line("actual")
            return
        if self.mode != "branch":
            self.status.set("先选择一个重下分支，即可对照原局相同手数的局面。")
            return
        self.cancel()
        branch = self.record["branches"][self.branch]
        self.cursor = min(len(self.record["moves"]), branch["ply"] + max(1, len(branch["moves"])))
        self.mode, self.card, self.stage = "review", None, 0
        self.lesson_index = None
        self.notes.set("当前为原局实战。可从分支下拉框切回自己的走法。")
        self.update_board()

    def practice_controls(self):
        if getattr(self, "mode", None) != "practice":
            return None
        practice = self.practice
        compare = "trial" in practice.replies and not self.active
        if practice.line == "reference":
            can_step = practice.reference_steps < len(practice.reference)
        else:
            can_step = practice.move is not None and practice.line not in practice.replies and not self.state.ended
        return {
            "line": practice.line, "awaitingMove": practice.move is None,
            "canStep": can_step and not self.active, "canCompare": compare,
            "canSave": compare and not practice.saved,
        }

    def practice_moves(self, line=None):
        practice = self.practice
        line = practice.line if line is None else line
        if line == "reference":
            return list(practice.reference[:practice.reference_steps])
        first = practice.move if line == "trial" else self.record["moves"][self.cursor]
        if first is None:
            return []
        reply = practice.replies.get(line)
        return [first] if reply is None else [first, reply]

    def practice_reset(self):
        self.cancel()
        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        start = replay(self.record["game"], self.record["moves"][:self.cursor], self.record["size"], forbidden=forbidden)[-1]
        reference, position = [], start
        for point in self.card.pv:
            if point == RESUME or position.ended:
                break
            try:
                position = position.play(point)
            except ValueError:
                break
            reference.append(point)
        self.mode, self.stage = "practice", 0
        self.practice = Practice(start, tuple(reference))
        self.present_practice()

    def practice_exit(self):
        self.select_lesson(self.lesson_index)

    def practice_place(self, point):
        if self.practice.move is not None:
            return
        try:
            after = self.state.play(point)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.practice.move = point
        if after.ended:
            self.practice.replies["trial"] = None
        self.present_practice()

    def show_practice_line(self, line):
        controls = self.practice_controls()
        if not controls or not controls["canCompare"]:
            return
        self.practice.line = line
        self.present_practice()

    def recorded_practice_reply(self):
        moves = self.record["moves"]
        index = self.cursor + 1
        if index < len(moves) and moves[index] != RESUME:
            return moves[index]
        return None

    def practice_step(self):
        controls = self.practice_controls()
        if not controls or not controls["canStep"]:
            return
        practice = self.practice
        line = practice.line
        if line == "reference":
            practice.reference_steps += 1
            self.present_practice()
            return
        if line == "actual":
            recorded = self.recorded_practice_reply()
            if recorded is not None:
                practice.replies[line] = recorded
                self.present_practice()
                return
        history, state, opponent = self.history(), self.state, self.record["opponent"]

        def load_gomoku():
            model = self.analysis_override(opponent)
            return self.engines.gomoku("高级")[0] if model is None else model

        def analyze():
            try:
                point = practice_reply(self.engines, history, state, load_gomoku)
                if point is not None:
                    state.play(point)
                return point
            except (ValueError, KeyError, IndexError, RuntimeError, OSError):
                return None

        def done(point):
            practice.replies[line] = point
            self.present_practice()

        self.submit(analyze, done, "正在分析对手应手…")

    def present_practice(self):
        self.update_board()
        practice = self.practice
        line = practice.line
        if practice.move is None:
            self.status.set(f"请执{COLORS[self.state.turn]}下一手。")
            self.notes.set("先试一手，再看对手怎么应。")
            return
        if line == "reference":
            if not practice.reference:
                self.status.set("这道题没有可播放的参考变化。")
            else:
                self.status.set(f"参考变化 · {practice.reference_steps} / {len(practice.reference)} 手")
            self.notes.set("从题目起点逐手查看推荐走法。")
            return
        first = self.practice_moves()[0]
        first_label = label(first, self.state.size)
        if line == "actual" and self.state.ended:
            practice.replies.setdefault(line, None)
        if line not in practice.replies:
            self.status.set("我的走法 · " + first_label if line == "trial" else "实战落点 · " + first_label)
            self.notes.set("点击「看对手应手」，查看这手之后对方可以怎么走。")
            return
        reply = practice.replies[line]
        if reply is not None:
            prefix = "对手应手"
            if line == "actual":
                prefix = "实战应手" if self.recorded_practice_reply() is not None else "可能应手"
            self.status.set(prefix + " · " + label(reply, self.state.size))
        elif self.state.ended:
            if self.state.game == "go":
                self.status.set("双方连续停着，变化结束。")
        else:
            self.status.set("暂时无法给出对手应手。")
        detail = self.card.detail if line == "actual" else ""
        reference = practice.reference[0] if line == "actual" and practice.reference else None
        explanation = practice_commentary(practice.start, first, reply, detail, reference_move=reference)
        prefix = "实战落点" if line == "actual" else "我的走法"
        self.notes.set(f"{prefix} · {first_label}" + (f"\n{explanation}" if explanation else ""))

    def practice_save(self):
        controls = self.practice_controls()
        if not controls or not controls["canSave"]:
            return
        branches = self.record["branches"]
        branches.append({"ply": self.cursor, "moves": self.practice_moves("trial")})
        try:
            self.save()
        except OSError:
            branches.pop()
            self.status.set("保存分支失败，请重试。")
            return
        self.branch_revision += 1
        self.practice.saved = True
        self.present_branch()
        self.update_hint_button()
        self.status.set(f"已保存为分支 {len(branches)}。")

    def analysis_override(self, opponent):
        if opponent == TRIAL:
            return self.trial()
        if opponent in CHECKPOINTS or opponent in LEGACY_OPPONENTS:
            return self.engines.gomoku(next(reversed(CHECKPOINTS)))[0]
        return None

    def get_lessons(self, live, done):
        moves = self.history() if live else self.record["moves"][:]
        game, player, size = self.record["game"], self.record["player"], self.record["size"]
        if self.record["opponent"] == HUMAN:
            player = 0
        opponent = self.record["opponent"]
        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        ticket = self.ticket + 1
        def analyze():
            model = self.analysis_override(opponent)
            cancelled = lambda: self.ticket != ticket
            if not live:
                import coach as _coach
                if lessons is _coach.lessons:
                    return _coach.analyze_review(self.engines, game, moves, player,
                                                 trial=model, cancelled=cancelled, size=size, forbidden=forbidden)
            return lessons(self.engines, game, moves, player, live, model, cancelled, size=size, forbidden=forbidden)
        def finish(result):
            if not live and isinstance(result, tuple) and len(result) == 3:
                cards, curve, candidates_by_ply = result
                self.review_curve = curve
                self.review_candidates = candidates_by_ply
                done(cards)
            elif not live and isinstance(result, tuple) and len(result) == 2:
                cards, curve = result
                self.review_curve = curve
                done(cards)
            else:
                done(result)
        self.submit(analyze, finish, "教练正在分析局面…")

    def review(self):
        if self.mode == "practice" or not self.record["moves"]:
            return
        self.show_review()
        self.mode, self.cursor = "review", len(self.record["moves"])
        self.lesson_index = None
        self.card, self.stage = None, 0
        self.notes.set("")
        self.update_board()
        def done(cards):
            self.cards = cards
            self.present_lessons()
            if cards:
                self.select_lesson(0)
            else:
                self.status.set("本局没有筛出符合当前标准的失误。")
        self.get_lessons(False, done)

    def pick_lesson(self, event=None):
        if not self.quiz.curselection():
            return
        self.select_lesson(self.quiz.curselection()[0])

    def select_lesson(self, index):
        self.cancel()
        self.practice, self.lesson_index = None, index
        self.present_selected_lesson(index)
        self.card = self.cards[index]
        self.stage, self.mode, self.cursor = 1, "review", self.card.ply
        self.notes.set(self.card.hint)
        self.update_board()

    def hint(self):
        if self.mode == "practice":
            return
        if self.card:
            self.stage = min(3, self.stage+1)
            text = self.card.hint
            if self.stage == 2:
                text += "\n观察棋盘上标出的区域。"
            if self.stage == 3:
                text += "\n" + self.card.detail + "\n参考变化：" + " → ".join(label(p, self.state.size) for p in self.card.pv)
            self.notes.set(text)
            self.draw()
        elif not self.state.ended and not self.active:
            def done(cards):
                if cards:
                    self.card, self.stage = cards[0], 1
                    self.notes.set(self.card.hint)
                else:
                    self.notes.set("此处没有可验证的直接战术提示。")
                self.status.set("可继续提示，或尝试自己的走法。")
            self.get_lessons(True, done)

    def close(self):
        self.save()
        self.cancel()
        self.root.after_cancel(self.poll_id)
        if self.fit_job is not None:
            self.root.after_cancel(self.fit_job)
        self.jobs.put(None)
        self.engines.go.stop()
        self.thread.join(timeout=3)
        self.root.destroy()


if __name__ == "__main__":
    torch.set_num_threads(1)
    window = tk.Tk()
    try:
        from web_host import launch
        launched = launch(window)
    except Exception:
        launched = False
    if not launched:
        Desk(window)
    window.mainloop()
