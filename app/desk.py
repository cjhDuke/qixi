"""启动本地双棋种陪练桌面。"""
import json
import math
import os
import queue
import re
import sys
import tempfile
import threading
import time
import webbrowser
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import torch

from az import FCNNetwork, best, load_net, searches
from coach import black_winrate, lessons, practice_commentary, practice_reply
from cloud_training import CloudTraining
from engines import (CHECKPOINTS, DEFAULT_GOMOKU_OPPONENT, GO_CUSTOM_PREFIX, GOMOKU_CUSTOM_PREFIX,
                     LEGACY_OPPONENTS, Engines, LEVELS, go_point, warm_gomoku)
from evaluation import qualifies
from game_library import RecordLibrary, normalize_record_title, read_record, summarize_record
from mistakes import MistakeBook
from model_labels import katago_weight_name
from puzzles import PuzzleBank, puzzle_threat_marks
from recycle_bin import recycle_file
from rules import (GTP_COLUMNS, KOMI, PASS, RESUME, Position, area_score, forbidden_mode, from_stones,
                   group, label, normalize_forbidden, replay, replay_from, rules_for)
from sgf import InvalidKomi, decode_sgf, export_sgf as sgf_export, parse_sgf as sgf_parse, to_record_moves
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
TRAINING = ROOT / "training"
PUZZLES = ROOT / "puzzles"
RECENT_LIMIT = 6
VARIATION_LIMIT = 6
RECORD_GAMES = {"go": "围棋", "gomoku": "五子棋"}
RECORD_STATES = {"playing": "进行中", "scoring": "待数子", "finished": "已结束"}
SWITCH_SAVE_ERROR = "当前对局无法保存。请检查棋谱目录后重试。"
MODEL_DEBUG_DEFAULTS = {
    "go": {"visits": 48, "maxTime": 0.0, "policyTemperature": 0.0},
    "gomoku": {"visits": 64, "maxTime": 0.0, "exploration": 1.5},
}
FOLLOW_OPPONENT = "跟随开局选择"
MODEL_WEIGHT_DEFAULTS = {"go": FOLLOW_OPPONENT, "gomoku": FOLLOW_OPPONENT}
MODEL_ANALYSIS_DEFAULTS = {"go": True, "gomoku": True}


@dataclass
class Practice:
    start: Position
    reference: tuple[int, ...]
    move: int | None = None
    line: str = "trial"
    reference_steps: int = 0
    replies: dict[str, int | None] = field(default_factory=dict)
    saved: bool = False
    mistake_id: str | None = None
    mistake_bad_move: int | None = None
    mistake_passed: bool | None = None
    mistake_recorded: bool = False
    mistake_source_title: str = ""
    mistake_status: str = ""
    mistake_streak: int = 0
    mistake_hint: str = ""
    mistake_detail: str = ""
    puzzle_id: str | None = None
    puzzle_title: str = ""
    puzzle_goal: str = ""
    puzzle_hint: str = ""
    puzzle_category: str = ""
    puzzle_difficulty: str = ""
    puzzle_black: tuple[int, ...] = ()
    puzzle_white: tuple[int, ...] = ()
    puzzle_turn: int = 1
    puzzle_moves: list[int] = field(default_factory=list)
    puzzle_status: str = "playing"
    puzzle_hint_shown: bool = False
    puzzle_solution_mode: bool = False
    puzzle_next_id: str | None = None
    puzzle_had_mistake: bool = False


def new_record_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]


class Desk:
    # 供只构造部分状态的测试对象和早期调用读取的默认值。
    variation_key = None
    variation_options = ()
    variation_selected = None
    variation_pending = None
    variation_count = VARIATION_LIMIT
    variation_hover = None
    _variation_preview_key = None
    _variation_preview_cache = None

    def __init__(self, root, game="围棋"):
        self.root = root
        root.title("棋习 · 对局室")
        root.geometry("1080x705")
        root.minsize(850, 570)
        self.engines = Engines()
        self.model_debug_settings = deepcopy(MODEL_DEBUG_DEFAULTS)
        self.model_debug_weights = dict(MODEL_WEIGHT_DEFAULTS)
        self.model_analysis_enabled = dict(MODEL_ANALYSIS_DEFAULTS)
        self.analysis_start_error = {game: "" for game in MODEL_ANALYSIS_DEFAULTS}
        self.model_debug_import_message = ""
        self.model_debug_last = None
        self.model_debug_dialog = None
        self.cloud_training = CloudTraining()
        self.trial_path = ROOT / "runs/local-smoke/round-00003.pt"
        self.trial_net = None
        self.ticket = 0
        self.active = False
        self.active_kind = self.active_analysis_game = None
        self.jobs, self.results, self.progress = queue.Queue(), queue.Queue(), queue.Queue()
        self.progress_revision = 0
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
        self.mistake_book = MistakeBook(TRAINING)
        self.puzzle_bank = PuzzleBank(PUZZLES, TRAINING,
                                      collections=sorted((PUZZLES / "collections").glob("*.json")))
        self.last_mistake_notice = ""
        self._mistake_return = None
        self._policy_cache = (None, [])
        self.variation_key = None
        self.variation_options = []
        self.variation_selected = None
        self.variation_pending = None
        self.variation_count = VARIATION_LIMIT
        self.variation_hover = None
        self._variation_preview_key = None
        self._variation_preview_cache = {}
        self.variation_cache = {}
        self.review_trial = []
        self.review_trial_curve = []
        self.continuous = False
        self.continuous_scheduled = False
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
        shortcut = tk.Frame(header, bg=dark)
        shortcut.pack(side="left", padx=(0, 8))
        shortcut_row = tk.Frame(shortcut, bg=dark)
        shortcut_row.pack(anchor="w")
        self.analysis_light = tk.Canvas(shortcut_row, width=14, height=14, bg=dark, highlightthickness=0)
        self.analysis_light.pack(side="left", padx=(0, 4))
        self.analysis_dot = self.analysis_light.create_oval(2, 2, 12, 12, fill="#f44336", outline="")
        self.analysis_button = ttk.Button(shortcut_row, text="启动分析", command=self.toggle_model_analysis,
                                          style="Header.TButton")
        self.analysis_button.pack(side="left")
        self.analysis_shortcut_text = tk.StringVar(value="断开")
        tk.Label(shortcut, textvariable=self.analysis_shortcut_text, bg=dark, fg="#e7eee8", font=small_font,
                 wraplength=170, justify="left").pack(anchor="w")
        ttk.Button(header, text="新开一局", command=lambda: self.new_game(prefer_debug=True), style="Accent.TButton").pack(side="right")
        ttk.Button(header, text="云端训练", command=self.show_cloud_training, style="Header.TButton").pack(side="right", padx=6)
        report = ROOT / "runs/gomoku-v2-50-125-200/training-summary.html"
        if report.is_file():
            ttk.Button(header, text="训练报告", command=lambda: os.startfile(report), style="Header.TButton").pack(side="right", padx=6)
        self.library_button = ttk.Button(header, text="打开棋谱", command=self.show_record_library,
                                         style="Header.TButton")
        self.library_button.pack(side="right")
        self.mistakes_button = ttk.Button(header, text="错题本", command=self.show_mistake_book,
                                        style="Header.TButton")
        self.mistakes_button.pack(side="right", padx=6)
        self.puzzles_button = ttk.Button(header, text="残局练习", command=self.show_puzzle_bank,
                                         style="Header.TButton")
        self.puzzles_button.pack(side="right", padx=(0, 6))
        self.recent_continue_button = ttk.Button(
            header, text="继续上局", command=lambda: self.open_recent_record(self.continue_record_id),
            style="Header.TButton")

        table = self.table = tk.Frame(root, bg=paper, padx=16, pady=14)
        table.pack(fill="both", expand=True)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        board = self.board_frame = tk.Frame(table, bg=white, padx=12, pady=10, highlightthickness=1, highlightbackground="#ced5ca")
        board.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        caption = tk.Frame(board, bg=white)
        caption.pack(fill="x", pady=(0, 8))
        tk.Label(caption, textvariable=self.title, bg=white, fg=ink,
                 font=("Microsoft YaHei UI", -21, "bold")).pack(side="left")
        self.summary = tk.Label(caption, bg=white, fg=muted, font=small_font)
        self.summary.pack(side="right")
        self.immersive = False
        self.immersive_button = ttk.Button(caption, text="沉浸模式", command=self.toggle_immersive)
        self.immersive_button.pack(side="right", padx=(0, 8))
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
        self.canvas.bind("<Leave>", self.leave_board)
        self.canvas.bind("<FocusOut>", self.leave_board)
        for key, direction in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
            self.canvas.bind("<"+key+">", lambda e, d=direction: self.move_target(*d))
        for key in ("space", "Return"):
            self.canvas.bind("<"+key+">", self.play_target)

        panel = self.side_panel = tk.Frame(table, bg=white, width=310, padx=14, pady=12,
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
            combo.bind("<<ComboboxSelected>>", lambda _, selected=var: self.new_game(prefer_debug=selected is self.game_var))
            if var is self.opponent:
                self.opp_box = combo
        self.forbidden_chk = ttk.Checkbutton(self.setup_tab, text="启用禁手规则（仅五子棋）", variable=self.forbidden_var, onvalue="black", offvalue="off", command=self.new_game)
        self.forbidden_chk.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Button(self.setup_tab, text="导入三档权重", command=self.import_models).grid(row=5, column=0, columnspan=2, sticky="ew", pady=2)
        ttk.Button(header, text="模型调试", command=self.show_model_debug, style="Header.TButton").pack(side="right", padx=6)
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
            ("puzzle_hint", "提示", self.puzzle_hint),
            ("puzzle_solution", "查看正解", self.puzzle_solution),
            ("puzzle_next", "下一题", self.puzzle_next),
            ("exit", "退出练习", self.practice_exit),
        )):
            self.practice_panel.columnconfigure(i % 2, weight=1, uniform="practice")
            button = ttk.Button(self.practice_panel, text=name, command=action)
            button.grid(row=i//2, column=i%2, sticky="ew", padx=1, pady=1)
            self.practice_buttons[key] = button
        for key in ("puzzle_hint", "puzzle_solution", "puzzle_next"):
            self.practice_buttons[key].grid_remove()

        self.variation_button = ttk.Button(self.review_tab, text="分析当前局面", command=self.analyze_variations)
        self.variation_button.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(6, 3))
        self.variation_count_var = tk.StringVar(value=str(self.variation_count))
        count_row = ttk.Frame(self.review_tab)
        count_row.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(0, 3))
        ttk.Label(count_row, text="显示推荐点数", font=small_font).pack(side="left")
        count_box = ttk.Combobox(count_row, textvariable=self.variation_count_var,
                                 values=tuple(str(n) for n in range(1, VARIATION_LIMIT + 1)),
                                 width=3, state="readonly", font=small_font)
        count_box.pack(side="right")
        count_box.bind("<<ComboboxSelected>>", lambda _: self.set_variation_count(int(self.variation_count_var.get())))
        self.variation_list = tk.Listbox(self.review_tab, height=3, exportselection=False, font=small_font,
                                         bg="#f5f6f0", fg=ink, selectbackground=green,
                                         selectforeground="white", relief="flat")
        self.variation_list.grid(row=9, column=0, columnspan=2, sticky="ew")
        self.variation_list.bind("<<ListboxSelect>>", self.pick_variation)
        ttk.Button(self.review_tab, text="返回当前局面", command=lambda: self.select_variation(None)).grid(
            row=10, column=0, columnspan=2, sticky="ew", pady=(3, 0))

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
        step = min(2, self.stage) if getattr(self, "card", None) else 0
        self.hint_btn.configure(text=("获取提示", "查看变化", "已显示变化")[step])
        done = step >= 2 or (step == 0 and hasattr(self, "state") and self.state.ended)
        practice = self.practice_controls()
        self.hint_btn.state(["disabled" if done or self.active or practice else "!disabled"])
        self.present_variations()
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
        is_puzzle = practice.get("kind") == "puzzle"
        if is_puzzle:
            for key in ("pass", "trial", "reference", "save"):
                self.practice_buttons[key].grid_remove()
            for key in ("puzzle_hint", "puzzle_solution", "puzzle_next"):
                self.practice_buttons[key].grid()
            for key, enabled in (
                ("step", practice["canStep"]),
                ("puzzle_hint", not practice["puzzleHintShown"]),
                ("puzzle_solution", not practice["puzzleSolutionMode"]),
                ("puzzle_next", bool(practice["puzzleNextId"])),
            ):
                self.practice_buttons[key].state(["!disabled" if enabled else "disabled"])
            return
        for key in ("puzzle_hint", "puzzle_solution", "puzzle_next"):
            self.practice_buttons[key].grid_remove()
        for key in ("trial", "reference", "save"):
            self.practice_buttons[key].grid()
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

    def model_weight_options(self, game):
        return [FOLLOW_OPPONENT] + [value for value in self.opponent_choices(game) if value != HUMAN]

    def model_weight_label(self, game, value):
        if game == "go":
            return f"KataGo · {katago_weight_name(NETWORK)}" if value == "KataGo" else value
        if game != "gomoku":
            return value
        return self._gomoku_opponent_label(value)

    def _gomoku_opponent_label(self, value):
        if value == FOLLOW_OPPONENT:
            return value
        if value in CHECKPOINTS:
            return self._builtin_opponent_labels().get(value, value)
        if value in LEVELS:
            return f"内置 · {value}"
        if isinstance(value, str) and value.startswith(GOMOKU_CUSTOM_PREFIX):
            engines = getattr(self, "engines", None)
            if engines is None:
                return value
            label = engines.custom_model_label(value)
            if not label.startswith("导入 "):
                return label
            try:
                from training import builtin_models
                path = engines.custom_model_path("gomoku", value)
                digest = engines.file_hash(path)
                for model in builtin_models():
                    candidate = engines.checkpoints / model["file"]
                    if candidate.is_file() and engines.file_hash(candidate) == digest:
                        return model["name"]
            except (OSError, ValueError, KeyError):
                pass
            return label
        return value

    def _builtin_opponent_labels(self):
        try:
            engines = getattr(self, "engines", None)
            checkpoints = getattr(engines, "checkpoints", ROOT / "models" / "gomoku-checkpoints")
            manifest = checkpoints / "manifest.json"
            stat = manifest.stat()
            key = (str(manifest), stat.st_mtime_ns, stat.st_size)
            cached = getattr(self, "_builtin_label_cache", None)
            if cached and cached[0] == key:
                return cached[1]
            from training import builtin_models
            labels = {model["opponent"]: model["name"] for model in builtin_models()
                      if model.get("opponent") and model.get("name")}
            self._builtin_label_cache = (key, labels)
            return labels
        except (OSError, ValueError, ImportError, AttributeError):
            return {}

    def opponent_label(self, game, opponent):
        if game == "gomoku":
            return self._gomoku_opponent_label(opponent)
        if game == "go" and opponent == "KataGo":
            return self.model_weight_label(game, opponent)
        return opponent

    def model_label(self, game, opponent=None):
        if opponent is None:
            opponent = (getattr(self, "record", None) or {}).get("opponent", HUMAN)
        return self.opponent_label(game, self.selected_model(game, opponent))

    def set_model_debug_settings(self, settings, weights=None, analysis=None):
        """Validate both engines together before publishing an immutable job snapshot."""
        if type(settings) is not dict or set(settings) != set(MODEL_DEBUG_DEFAULTS):
            raise ValueError("模型调试参数不完整")
        checked = {}
        for game, defaults in MODEL_DEBUG_DEFAULTS.items():
            values = settings[game]
            if type(values) is not dict or set(values) != set(defaults):
                raise ValueError("模型调试参数字段无效")
            visits = values["visits"]
            minimum = 2 if game == "go" else 1
            if type(visits) is not int or not minimum <= visits <= 100000:
                raise ValueError(f"{'围棋' if game == 'go' else '五子棋'}访问次数须为 {minimum} 至 100000 的整数")
            for name in set(defaults) - {"visits"}:
                value = values[name]
                try:
                    finite = type(value) in (int, float) and math.isfinite(value)
                except OverflowError:
                    finite = False
                if not finite:
                    raise ValueError("模型调试参数须为有限数字")
            seconds = values["maxTime"]
            if not 0 <= seconds <= 600:
                raise ValueError("思考时间上限须为 0 至 600 秒")
            if game == "go":
                temperature = values["policyTemperature"]
                if temperature != 0 and not 0.01 <= temperature <= 5:
                    raise ValueError("围棋搜索宽度须为 0（默认）或 0.01 至 5")
            elif not 0.1 <= values["exploration"] <= 5:
                raise ValueError("五子棋探索系数须为 0.1 至 5")
            checked[game] = dict(values)
        selected = None
        if weights is not None:
            if type(weights) is not dict or set(weights) != set(MODEL_WEIGHT_DEFAULTS):
                raise ValueError("模型权重选择不完整")
            selected = {}
            for game, weight in weights.items():
                if type(weight) is not str or weight not in self.model_weight_options(game):
                    raise ValueError("所选模型权重不可用，请重新选择")
                selected[game] = weight
        enabled = None
        if analysis is not None:
            if type(analysis) is not dict or set(analysis) != set(MODEL_ANALYSIS_DEFAULTS):
                raise ValueError("模型分析开关不完整")
            if any(type(value) is not bool for value in analysis.values()):
                raise ValueError("模型分析开关须为开启或关闭")
            enabled = dict(analysis)
        changed = {game for game in MODEL_ANALYSIS_DEFAULTS if
                   (enabled is not None and enabled[game] != self.model_analysis_enabled[game])
                   or (selected is not None and selected[game] != self.model_debug_weights[game])}
        record = getattr(self, "record", None)
        game = record["game"] if record else None
        if game in changed:
            if self.active_kind in ("ai", "analysis", "analysis_start"):
                self.cancel()
            if game == "go" and not self.active:
                self.engines.go.interrupt()
        self.model_debug_settings = checked
        if selected is not None:
            self.model_debug_weights = selected
        if enabled is not None:
            self.model_analysis_enabled = enabled
        if game in changed:
            self.analysis_start_error[game] = ""
            self.clear_lessons()
            self.review_curve = []
            self.review_candidates = {}
            self._policy_cache = (None, [])
            self.variation_key, self.variation_options, self.variation_selected = None, [], None
            self.variation_hover = None
            self.variation_cache.clear()
            if self.record and self.record.get("game") == game:
                self.continuous = False
                self.continuous_scheduled = False
            if self.mode != "practice":
                self.cards, self.card, self.stage, self.lesson_index = [], None, 0, None
            else:
                # Previously shown rules-only/recorded moves remain usable; recompute any
                # generated trial reply with the new model on the next explicit request.
                self.practice.replies.pop("trial", None)
                if self.recorded_practice_reply() is None:
                    self.practice.replies.pop("actual", None)
                self.update_board()
            on = self.model_analysis_enabled[game]
            self.notes.set("" if on else "AI 已关闭，分析和自动应手已暂停。")
            self.status.set("已选择 " + self.selected_model(game) if on else "AI 已关闭，当前棋局保留。")
            self.update_hint_button()
            self.draw()
            if on:
                self.maybe_ai()
        self.update_analysis_shortcut()

    def gomoku_analysis_level(self, opponent):
        if opponent == TRIAL:
            return None
        if (opponent in CHECKPOINTS or opponent in LEGACY_OPPONENTS
                or opponent.startswith(GOMOKU_CUSTOM_PREFIX)
                or (opponent == HUMAN and (not hasattr(self, "engines")
                    or not (self.engines.folder / "manifest.json").is_file()))):
            return next(reversed(CHECKPOINTS))
        return "高级"

    def selected_model(self, game, opponent=None):
        """One weight choice for AI moves, hints, review, and model warm-up."""
        if opponent is None:
            opponent = (getattr(self, "record", None) or {}).get("opponent", HUMAN)
        selected = getattr(self, "model_debug_weights", MODEL_WEIGHT_DEFAULTS)[game]
        if selected != FOLLOW_OPPONENT:
            return selected
        if game == "go":
            return "KataGo" if opponent == HUMAN else opponent
        if opponent == HUMAN or opponent in LEGACY_OPPONENTS:
            return self.gomoku_analysis_level(opponent)
        return opponent

    def analysis_model_ready(self, game, opponent=None):
        if not hasattr(self, "engines"):
            return False
        try:
            chosen = self.selected_model(game, opponent)
            if game == "go":
                if chosen == "KataGo":
                    return self.engines.go.is_ready()
                return self.engines.go.is_ready(self.engines.go_model(chosen)[0])
            if game != "gomoku":
                return False
            if chosen == TRIAL:
                return self.trial_net is not None
            path, meta = self.engines.gomoku_metadata(chosen)
            if getattr(self.engines, "remote", None) is not None:
                net = self.engines.remote_cache.get((path, meta["sha256"]))
                return net is not None and net.is_ready()
            return (path, meta["sha256"]) in self.engines.cache
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return False

    def analysis_shortcut_status(self):
        state = getattr(self, "state", None)
        game = getattr(state, "game", "go")
        enabled = getattr(self, "model_analysis_enabled", MODEL_ANALYSIS_DEFAULTS).get(game, False)
        ready = self.analysis_model_ready(game) if enabled else False
        active = getattr(self, "active", False)
        kind = getattr(self, "active_kind", None)
        active_game = getattr(self, "active_analysis_game", None)
        busy_model = active and kind in ("ai", "analysis", "analysis_start") and active_game == game
        error = getattr(self, "analysis_start_error", {}).get(game, "")
        if not enabled:
            status, message = "off", "AI 已关闭 · 对弈和分析均暂停"
        elif busy_model:
            status = "busy" if ready and kind != "analysis_start" else "loading"
            message = "AI 正在计算，可随时停止。" if status == "busy" else "正在加载模型，首次加载可能较慢，可能需要几分钟；可随时停止。"
        elif error:
            status, message = "error", "启动失败：" + error
        elif ready:
            status, message = "ready", "模型已就绪"
        else:
            status, message = "unloaded", "模型已开启，尚未加载"
        label = {"ready": "已连接", "busy": "AI 思考中", "loading": "启动中"}.get(status, "断开")
        return {"game": game, "state": status, "label": label, "message": message,
                "canToggle": not active or busy_model,
                "enabled": enabled, "weight": self.selected_model(game)}

    def update_analysis_shortcut(self):
        if not hasattr(self, "analysis_button") or not hasattr(self, "state"):
            return
        info = self.analysis_shortcut_status()
        self.analysis_button.configure(text="关闭 AI" if info["state"] in ("ready", "busy", "loading") else "启动 AI")
        self.analysis_button.state(["!disabled" if info["canToggle"] else "disabled"])
        colors = {"ready": "#28e16d", "busy": "#28e16d", "loading": "#f0af35"}
        self.analysis_light.itemconfigure(self.analysis_dot, fill=colors.get(info["state"], "#f44336"))
        self.analysis_shortcut_text.set(info["label"])

    def toggle_model_analysis(self):
        info = self.analysis_shortcut_status()
        if not info["canToggle"]:
            raise ValueError("当前有其他操作进行中，请稍后再试")
        game = info["game"]
        flags = dict(self.model_analysis_enabled)
        flags[game] = info["state"] not in ("ready", "busy", "loading")
        self.set_model_debug_settings(self.model_debug_settings, analysis=flags)
        if flags[game] and not self.active:
            self.start_selected_model(game, retry=info["state"] == "error")

    def start_selected_model(self, game, *, retry=False):
        if self.active or not self.model_analysis_enabled[game]:
            return
        if self.ai_turn():
            self.maybe_ai()
            return
        if not retry and self.analysis_model_ready(game):
            self.status.set("AI 已就绪。")
            return
        chosen = self.selected_model(game)
        size = self.state.size
        ticket = self.ticket + 1
        cancelled = lambda: self.ticket != ticket

        def load():
            if game == "go":
                options = {"model_path": self.engines.go_model(chosen)[0]} if chosen != "KataGo" else {}
                self.engines.go.analyze([], 2, size=size, cancelled=cancelled, **options)
                if not self.analysis_model_ready(game):
                    raise RuntimeError("围棋引擎未返回有效的模型分析结果")
            else:
                net = self.analysis_override(chosen, effective=True)
                from coach import eval_gomoku_policy
                eval_gomoku_policy(net, replay("gomoku", [], size)[-1])

        def done(_):
            self.analysis_start_error[game] = ""
            self.status.set("AI 已就绪。")

        self.submit(load, done, "正在加载模型…", kind="analysis_start", analysis_game=game)

    def model_debug_summary(self):
        info = self.model_debug_last
        if not info:
            return "本次启动后还没有 AI 对弈的思考记录。"
        game = "围棋" if info["game"] == "go" else "五子棋"
        visits = info["visits"] if info["visits"] is not None else "未知"
        return f"{game} · {info['opponent']} · 落子 {info['move']} · 访问 {visits} 次 · 耗时 {info['elapsed']:.2f} 秒"

    def select_model_weight_file(self, game, *, parent=None):
        types = [("KataGo 权重", "*.bin.gz *.bin")] if game == "go" else [("棋习五子棋权重", "*.pt")]
        owner = parent or self.model_debug_dialog or self.root
        return filedialog.askopenfilename(title="选择模型权重文件", filetypes=types, parent=owner)

    def import_model_weight(self, game):
        if game not in MODEL_WEIGHT_DEFAULTS:
            raise ValueError("棋种无效")
        if self.active:
            raise ValueError("请等待当前任务完成后再导入权重")
        source = self.select_model_weight_file(game)
        if not source:
            return
        if self.active:
            raise ValueError("请等待当前任务完成后再导入权重")
        self.model_debug_import_message = "正在校验并导入权重…"
        if self.model_debug_dialog is not None and self.model_debug_dialog.winfo_exists():
            self.model_debug_import_var.set(self.model_debug_import_message)

        def task():
            try:
                return self.engines.import_weight(game, source), ""
            except Exception as exc:
                return None, str(exc) or "文件格式不兼容"

        def done(result):
            opponent, error = result
            self.model_debug_import_message = (f"导入失败：{error}" if error
                                               else f"导入成功：{opponent}。请在下方选择。")
            self.status.set(self.model_debug_import_message)
            if self.model_debug_dialog is not None and self.model_debug_dialog.winfo_exists():
                self.model_debug_import_var.set(self.model_debug_import_message)
                for name, combo in self.model_debug_weight_combos.items():
                    combo["values"] = [self.model_weight_label(name, value) for value in self.model_weight_options(name)]
        self.submit(task, done, "正在校验并导入模型权重…")

    def show_model_debug(self):
        if self.model_debug_dialog is not None and self.model_debug_dialog.winfo_exists():
            self.model_debug_dialog.lift()
            return
        window = self.model_debug_dialog = tk.Toplevel(self.root)
        window.title("模型调试")
        window.transient(self.root)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="对弈和分析共用该棋种的权重。关闭会停止当前 AI 任务；切换权重保留当前棋局。",
                  wraplength=500).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        fields = (
            ("go", "visits", "围棋访问次数（2–100000）"),
            ("go", "maxTime", "围棋思考上限（秒，0 不限）"),
            ("go", "policyTemperature", "围棋搜索宽度（0 为默认）"),
            ("gomoku", "visits", "五子棋访问次数（1–100000）"),
            ("gomoku", "maxTime", "五子棋思考上限（秒，0 不限）"),
            ("gomoku", "exploration", "五子棋探索系数（0.1–5）"),
        )
        variables = {}
        for row, (game, key, name) in enumerate(fields, 1):
            ttk.Label(frame, text=name).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            var = variables[game, key] = tk.StringVar(value=str(self.model_debug_settings[game][key]))
            ttk.Entry(frame, textvariable=var, width=12).grid(row=row, column=1, sticky="ew", pady=3)
        weight_vars = {}
        self.model_debug_weight_combos = {}
        for row, game, title in ((7, "go", "新围棋对局的权重"), (8, "gomoku", "新五子棋对局的权重")):
            ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            weight_vars[game] = tk.StringVar(value=self.model_weight_label(game, self.model_debug_weights[game]))
            labels = [self.model_weight_label(game, value) for value in self.model_weight_options(game)]
            combo = ttk.Combobox(frame, textvariable=weight_vars[game], values=labels,
                                 state="readonly", width=30)
            combo.grid(row=row, column=1, sticky="ew", pady=3)
            self.model_debug_weight_combos[game] = combo
        analysis_vars = {game: tk.BooleanVar(value=self.model_analysis_enabled[game]) for game in MODEL_ANALYSIS_DEFAULTS}
        analysis_frame = ttk.Frame(frame)
        analysis_frame.grid(row=9, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.model_debug_analysis_controls = {}
        for game, title in (("go", "围棋启用 AI"), ("gomoku", "五子棋启用 AI")):
            control = ttk.Checkbutton(analysis_frame, text=title, variable=analysis_vars[game])
            control.pack(side="left", padx=(0, 8))
            self.model_debug_analysis_controls[game] = control
        self.update_model_analysis_controls()
        imports = ttk.Frame(frame)
        imports.grid(row=10, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.model_debug_import_var = tk.StringVar(value=self.model_debug_import_message)

        def choose_weight(game):
            try:
                self.import_model_weight(game)
            except (ValueError, OSError, tk.TclError) as exc:
                self.model_debug_import_message = str(exc)
                self.model_debug_import_var.set(self.model_debug_import_message)

        ttk.Button(imports, text="添加围棋权重…", command=lambda: choose_weight("go")).pack(side="left", padx=(0, 4))
        ttk.Button(imports, text="添加五子棋权重…", command=lambda: choose_weight("gomoku")).pack(side="left")
        ttk.Label(frame, textvariable=self.model_debug_import_var, wraplength=500).grid(
            row=11, column=0, columnspan=2, sticky="w")
        ttk.Label(frame, text="访问次数和时间达到任一上限即停止；模型加载及单次推理可能额外耗时。设置仅在本次启动期间有效。",
                  wraplength=500).grid(row=12, column=0, columnspan=2, sticky="w", pady=10)
        self.model_debug_summary_var = tk.StringVar(value=self.model_debug_summary())
        ttk.Label(frame, textvariable=self.model_debug_summary_var, wraplength=500).grid(
            row=13, column=0, columnspan=2, sticky="w", pady=(0, 10))

        def restore():
            for (game, key), var in variables.items():
                var.set(str(MODEL_DEBUG_DEFAULTS[game][key]))
            for game, var in weight_vars.items():
                var.set(MODEL_WEIGHT_DEFAULTS[game])
            for game, var in analysis_vars.items():
                if not (self.active and self.active_kind in ("analysis", "analysis_start") and self.active_analysis_game == game):
                    var.set(MODEL_ANALYSIS_DEFAULTS[game])

        def apply():
            try:
                values = {game: {} for game in MODEL_DEBUG_DEFAULTS}
                for (game, key), var in variables.items():
                    values[game][key] = int(var.get()) if key == "visits" else float(var.get())
                weights = {}
                for game, var in weight_vars.items():
                    choices = {self.model_weight_label(game, value): value for value in self.model_weight_options(game)}
                    if var.get() not in choices:
                        raise ValueError("所选模型权重不可用，请重新选择")
                    weights[game] = choices[var.get()]
                self.set_model_debug_settings(values, weights, {game: var.get() for game, var in analysis_vars.items()})
            except (ValueError, OverflowError) as exc:
                messagebox.showerror("参数无效", str(exc), parent=window)
                return
            window.destroy()
            self.model_debug_dialog = None

        buttons = ttk.Frame(frame)
        buttons.grid(row=14, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="恢复默认", command=restore).pack(side="left", padx=3)
        ttk.Button(buttons, text="取消", command=window.destroy).pack(side="left", padx=3)
        ttk.Button(buttons, text="应用", command=apply, style="Accent.TButton").pack(side="left", padx=3)

    def worker(self):
        while True:
            task = self.jobs.get()
            if task is None:
                self.engines.close()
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

    def update_model_analysis_controls(self):
        if self.model_debug_dialog is None or not self.model_debug_dialog.winfo_exists():
            return
        for control in self.model_debug_analysis_controls.values():
            control.state(["!disabled"])

    def poll(self):
        while not self.progress.empty():
            ticket, points = self.progress.get()
            if ticket == self.ticket:
                if isinstance(points, dict) and points.get("type") == "variation":
                    self.apply_variation_progress(points)
                else:
                    self.apply_curve_progress(points)
        while not self.results.empty():
            ticket, value, error, done = self.results.get()
            if ticket == self.ticket:
                completed_kind, completed_game = self.active_kind, self.active_analysis_game
                self.active = False
                self.active_kind = self.active_analysis_game = None
                if error:
                    self.status.set(error)
                    if completed_kind == "analysis" and self.variation_pending is not None:
                        self.variation_pending = None
                        self.continuous = False
                        self.continuous_scheduled = False
                    if completed_kind in ("ai", "analysis", "analysis_start") and completed_game:
                        self.analysis_start_error[completed_game] = error[:180]
                else:
                    done(value)
                    if completed_kind in ("ai", "analysis") and completed_game and self.analysis_model_ready(completed_game):
                        self.analysis_start_error[completed_game] = ""
                self.update_hint_button()
                self.update_model_analysis_controls()
        self.update_analysis_shortcut()
        self.poll_id = self.root.after(50, self.poll)

    def apply_curve_progress(self, points):
        if not isinstance(points, (list, tuple)):
            return
        current = {point["ply"]: point["winrate"] for point in self.review_curve}
        changed = False
        for point in points:
            if not isinstance(point, dict):
                continue
            ply, rate = point.get("ply"), point.get("winrate")
            if type(ply) is not int or not isinstance(rate, (int, float)):
                continue
            rate = round(max(0.0, min(1.0, float(rate))), 3)
            if current.get(ply) == rate:
                continue
            current[ply] = rate
            changed = True
        if not changed:
            return
        self.review_curve = [{"ply": ply, "winrate": current[ply]} for ply in sorted(current)]
        self.progress_revision += 1

    def cancel(self):
        active, active_game = self.active, self.active_analysis_game
        self.ticket += 1
        if active and active_game == "go":
            self.engines.go.cancel_current_search()
        if (active and active_game == "gomoku"
                and getattr(self.engines, "remote", None) is not None
                and self.variation_pending is None):
            self.engines.interrupt_remote_gomoku()
        self.active = False
        self.active_kind = self.active_analysis_game = None
        self.variation_pending = None
        self.variation_selected = None
        self.variation_hover = None
        self.update_model_analysis_controls()
        self.update_analysis_shortcut()

    def submit(self, fn, done, status, *, kind=None, analysis_game=None):
        self.cancel()
        self.active = True
        self.active_kind, self.active_analysis_game = kind, analysis_game
        self.update_model_analysis_controls()
        self.update_analysis_shortcut()
        self.status.set(status)
        self.update_hint_button()
        self.jobs.put((self.ticket, fn, done))

    def save(self, record=None):
        if record is None:
            record = self.record
        source = self.record_source if record is self.record else None
        if not record or record.get("_mistakeTemp") or not (source or record["moves"] or record["branches"]):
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

    def _build_mistake_candidate(self, ply, *, source="manual", lesson=None) -> dict | None:
        if not self.record or not isinstance(self.record, dict):
            return None
        moves = self.record.get("moves", [])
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

        moves_prefix = moves[:cursor]
        move_index = cursor
        bad_move = None
        if move_index < len(moves) and moves[move_index] != RESUME:
            bad_move = moves[move_index]
        elif move_index > 0 and moves[move_index - 1] != RESUME:
            bad_move = moves[move_index - 1]

        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        states = replay(self.record["game"], moves_prefix, self.record["size"], forbidden=forbidden)
        if not states:
            return None
        state_at_ply = states[-1]
        player = state_at_ply.turn

        best_move = None
        pv = []
        priority = 0.0
        hint = ""
        detail = ""

        if lesson is not None:
            pv = [int(p) for p in lesson.pv]
            if pv:
                best_move = pv[0]
            priority = float(lesson.priority)
            hint = lesson.hint
            detail = lesson.detail
        else:
            for c in getattr(self, "cards", []):
                if c.ply == cursor:
                    pv = [int(p) for p in c.pv]
                    if pv:
                        best_move = pv[0]
                    priority = float(c.priority)
                    hint = c.hint
                    detail = c.detail
                    break

        return {
            "source": source,
            "sourceRecordId": str(self.record.get("id", "")),
            "sourceTitle": normalize_record_title(self.record.get("title", "")) if self.record.get("title") else "",
            "ply": int(ply),
            "game": str(self.record["game"]),
            "size": int(self.record["size"]),
            "rules": str(self.record.get("rules", "")),
            "player": int(player),
            "movesPrefix": [int(m) for m in moves_prefix],
            "badMove": bad_move,
            "bestMove": best_move,
            "pv": pv,
            "priority": priority,
            "hint": hint,
            "detail": detail,
        }

    def _auto_collect_mistakes(self) -> int:
        if not self.record or self.record.get("_mistakeTemp") or not self.mistake_book.get_settings().get("autoCollect", True):
            return 0
        candidates = []
        for card in getattr(self, "cards", []):
            if card.priority < 0.15:
                continue
            moves = self.record.get("moves", [])
            cursor = 0
            counted = 0
            for i, m in enumerate(moves):
                if m != RESUME:
                    if counted == card.ply:
                        break
                    counted += 1
                cursor = i + 1
            forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
            states = replay(self.record["game"], moves[:cursor], self.record["size"], forbidden=forbidden)
            if not states:
                continue
            st = states[-1]
            if st.turn != self.record.get("player"):
                continue

            cand = self._build_mistake_candidate(card.ply, source="auto", lesson=card)
            if cand and cand["badMove"] is not None and cand["bestMove"] is not None and cand["badMove"] != cand["bestMove"]:
                candidates.append(cand)

        if not candidates:
            return 0
        added = self.mistake_book.add_auto_mistakes(candidates)
        if added > 0:
            self.last_mistake_notice = f"已自动收录 {added} 道错题"
        return added

    def collect_lesson_mistake(self, index: int) -> tuple[bool, str]:
        cards = getattr(self, "cards", [])
        if not 0 <= index < len(cards):
            return False, "无效的棋局知识点"
        card = cards[index]
        cand = self._build_mistake_candidate(card.ply, source="manual", lesson=card)
        if not cand:
            return False, "无法构造错题候选"
        _, created = self.mistake_book.add_manual_mistake(cand)
        return created, ("已加入错题本" if created else "已更新错题本中的该局面")

    def collect_current_mistake(self) -> tuple[bool, str]:
        if not self.record or self.record.get("_mistakeTemp"):
            return False, "当前棋局暂无可收录的落子"
        moves = self.record.get("moves", [])
        if not moves:
            return False, "当前棋局暂无可收录的落子"

        cursor = self.cursor
        if cursor >= len(moves):
            cursor = max(0, len(moves) - 1)

        counted = 0
        for i in range(min(cursor, len(moves))):
            if moves[i] != RESUME:
                counted += 1

        lesson = None
        target_cursor = cursor
        for card in getattr(self, "cards", []):
            if card.ply == target_cursor:
                lesson = card
                break

        cand = self._build_mistake_candidate(counted, source="manual", lesson=lesson)
        if not cand:
            return False, "当前棋局暂无可收录的落子"
        _, created = self.mistake_book.add_manual_mistake(cand)
        return created, ("已加入错题本" if created else "已更新错题本中的该局面")

    def collect_puzzle_mistake(self) -> tuple[bool, str]:
        if self.mode != "practice" or not getattr(self, "practice", None) or not self.practice.puzzle_id:
            return False, "当前未进入残局练习"
        bank = getattr(self, "puzzle_bank", None)
        puzzle = bank.get_puzzle(self.practice.puzzle_id) if bank is not None else None
        if not puzzle:
            return False, "关联残局不存在或已删除"
        book = getattr(self, "mistake_book", None)
        if book is None:
            return False, "错题本未初始化"
        created, result = book.add_puzzle_mistake(puzzle, source="manual")
        message = "已加入错题本" if created else str(result)
        self.last_mistake_notice = message
        return created, message

    def list_mistakes(self):
        return self.mistake_book.list_mistakes()

    def mistake_summary(self):
        book = getattr(self, "mistake_book", None)
        if book is None:
            return {"total": 0, "unmastered": 0, "reviewing": 0, "mastered": 0, "autoCollect": True}
        return book.summary()

    def set_auto_collect_mistakes(self, enabled: bool):
        return self.mistake_book.set_auto_collect(enabled)

    def delete_mistake(self, mistake_id: str):
        return self.mistake_book.delete_mistake(mistake_id)

    def reset_mistake(self, mistake_id: str):
        return self.mistake_book.reset_mistake(mistake_id)

    def list_puzzles(self):
        bank = getattr(self, "puzzle_bank", None)
        if bank is None:
            return []
        return bank.list_puzzles()

    def puzzle_summary(self):
        bank = getattr(self, "puzzle_bank", None)
        if bank is None:
            return {"total": 0, "solved": 0, "attempted": 0}
        return bank.summary()

    def import_puzzles_from_path(self, path: str | Path) -> dict:
        target = Path(path)
        if target.suffix.lower() == ".sgf":
            text = decode_sgf(target.read_bytes())
            return self.puzzle_bank.import_sgf_text(text, default_title=target.stem or "导入死活题")
        return self.puzzle_bank.import_json_text(target.read_text(encoding="utf-8-sig"))

    def select_puzzles_open_file(self, *, parent=None):
        return filedialog.askopenfilename(
            title="导入残局题包",
            initialdir=SAVES,
            filetypes=[("残局题包", "*.json;*.sgf"), ("JSON 题包", "*.json"), ("SGF 围棋死活题", "*.sgf"), ("所有文件", "*.*")],
            parent=self.root if parent is None else parent,
        )

    def import_puzzles_dialog(self, *, parent=None):
        name = self.select_puzzles_open_file() if parent is None else self.select_puzzles_open_file(parent=parent)
        if not name:
            return None
        return self.import_puzzles_from_path(name)

    def export_puzzles_to_path(self, path: str | Path, *, custom_only: bool = False) -> int:
        text = self.puzzle_bank.export_json_text(custom_only=custom_only)
        data = json.loads(text)
        count = len(data.get("puzzles", []))
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=str(target.parent), text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, target)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise
        return count

    def select_puzzles_save_file(self, *, parent=None):
        return filedialog.asksaveasfilename(
            title="导出残局题包",
            initialdir=SAVES,
            initialfile="qixi-puzzles.json",
            defaultextension=".json",
            filetypes=[("JSON 题包", "*.json")],
            parent=self.root if parent is None else parent,
        )

    def export_puzzles_dialog(self, *, custom_only: bool = False, parent=None):
        name = self.select_puzzles_save_file() if parent is None else self.select_puzzles_save_file(parent=parent)
        if not name:
            return None
        count = self.export_puzzles_to_path(name, custom_only=custom_only)
        return {"count": count, "path": str(name)}

    def delete_custom_puzzle(self, puzzle_id: str) -> bool:
        bank = getattr(self, "puzzle_bank", None)
        if bank is None:
            return False
        return bank.delete_custom_puzzle(puzzle_id)

    def collected_lesson_plies(self) -> list[int]:
        book = getattr(self, "mistake_book", None)
        if not self.record or book is None:
            return []
        record_id = str(self.record.get("id", ""))
        return book.collected_plies_for_record(record_id)
        return saved

    def saved_model_version(self, game, opponent):
        try:
            remote = getattr(self.engines, "remote", None) is not None
            if game == "go" and (opponent == "KataGo" or opponent.startswith(GO_CUSTOM_PREFIX)):
                model_path, version = self.engines.go_model(opponent)
                engine_available = ((ASSETS / "katago.exe").is_file()
                                    or (ASSETS / "katago-cuda.exe").is_file())
                if remote or (engine_available and model_path.is_file()
                              and (ROOT / "go_analysis.cfg").is_file()):
                    return version
            elif game == "gomoku" and opponent == TRIAL and self.trial_path.is_file():
                return self.trial_path.name
            elif game == "gomoku" and (opponent in CHECKPOINTS or opponent in LEVELS
                                       or opponent.startswith(GOMOKU_CUSTOM_PREFIX)):
                path, meta = self.engines.gomoku_metadata(opponent)
                if (remote or path.is_file()) and isinstance(meta["sha256"], str):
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
        if game == "go":
            options.extend(self.engines.custom_models("go"))
        if game == "gomoku":
            if (self.engines.checkpoints / "manifest.json").is_file():
                options.extend(CHECKPOINTS)
            if (self.engines.folder / "manifest.json").is_file():
                options.extend(LEVELS)
            options.extend(self.engines.custom_models("gomoku"))
        options.append(HUMAN)
        if game == "gomoku" and self.trial_path.is_file():
            options.append(TRIAL)
        return options

    def choices(self, game, saved_opponent=None):
        options = self.opponent_choices(game)
        self.opponent_options = options
        self.set_opponent_choices(options)
        if self.opponent.get() not in options and self.opponent.get() != saved_opponent:
            preferred = self.default_opponent_for(game)
            self.opponent.set(preferred if preferred in options else options[0])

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

    def new_game(self, *, prefer_debug=False):
        self.save()
        game, size = GAMES[self.game_var.get()]
        preferred = self.model_debug_weights[game]
        if prefer_debug and preferred != FOLLOW_OPPONENT and preferred in self.model_weight_options(game):
            self.opponent.set(preferred)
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
        self.analysis_start_error[self.record["game"]] = ""
        self.branch_revision += 1
        legacy = self.record["game"] == "gomoku" and self.record["opponent"] in LEGACY_OPPONENTS
        reviewing = legacy or review_only
        self.mode, self.cursor, self.branch = ("review" if reviewing else "play"), len(self.record["moves"]), None
        self.practice, self.lesson_index = None, None
        self.cards, self.card, self.stage = [], None, 0
        self.review_curve = []
        self.review_candidates = {}
        self.mistake_book = MistakeBook(TRAINING)
        self._mistake_return = None
        self._policy_cache = (None, [])
        self.variation_key, self.variation_options, self.variation_selected, self.variation_pending = None, [], None, None
        self.variation_cache.clear()
        self.review_trial = []
        self.review_trial_curve = []
        self.continuous = False
        self.continuous_scheduled = False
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
                                          filetypes=[("棋习棋谱与 SGF", "*.json *.sgf"),
                                                     ("棋习 JSON 棋谱", "*.json"),
                                                     ("SGF 棋谱", "*.sgf"),
                                                     ("所有文件", "*.*")],
                                          parent=self.root if parent is None else parent)

    def select_sgf_open_file(self, *, parent=None):
        return filedialog.askopenfilename(title="导入 SGF 棋谱", initialdir=SAVES,
                                          filetypes=[("SGF 棋谱", "*.sgf"), ("所有文件", "*.*")],
                                          parent=self.root if parent is None else parent)

    def select_sgf_save_file(self, *, parent=None):
        record = self.record or {}
        stem = str(record.get("title") or record.get("id") or "qixi").strip()
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:60] or "qixi"
        return filedialog.asksaveasfilename(title="导出 SGF 棋谱", initialdir=SAVES,
                                            initialfile=stem + ".sgf", defaultextension=".sgf",
                                            filetypes=[("SGF 棋谱", "*.sgf")],
                                            parent=self.root if parent is None else parent)

    def import_sgf_file(self, path):
        """把 SGF 主线导入为棋习棋谱并打开复盘；围棋与五子棋共用。"""
        parsed = sgf_parse(decode_sgf(Path(path).read_bytes()))
        game, size = parsed["game"], parsed["size"]
        moves = to_record_moves(game, size, parsed["moves"])
        record = {
            "id": new_record_id(),
            "game": game,
            "size": size,
            "rules": rules_for(game, size),
            "player": 1,
            "opponent": HUMAN,
            "moves": moves,
            "branches": [],
            "dead": [],
            "scored": False,
            "model": None,
            "undo_limit": 0,
            "undo_used": 0,
        }
        if game == "go" and parsed["komi"] is not None:
            record["komi"] = parsed["komi"]
        title = (parsed["title"] or "").strip()
        if title:
            try:
                record["title"] = normalize_record_title(title[:80])
            except ValueError:
                pass
        meta = {key: parsed[key].strip()[:80] for key in ("black", "white", "result", "date") if parsed[key]}
        if meta:
            record["sgf"] = meta
        if not self.load_record(record, notify=False):
            raise OSError(SWITCH_SAVE_ERROR)
        self.cancel()
        self.mode, self.cursor, self.branch = "review", len(self.record["moves"]), None
        self.practice, self.lesson_index = None, None
        self.cards, self.card, self.stage = [], None, 0
        self.notes.set("")
        self.show_review()
        self.update_board()
        self.save()
        self.refresh_recent_records()
        return True

    def import_sgf(self, *, parent=None, notify=True):
        """从独立入口选择并导入 SGF 棋谱。"""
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
        content = sgf_export(self.record)
        Path(path).write_text(content + "\n", encoding="utf-8")
        return True

    def export_sgf(self, *, parent=None, notify=True):
        """把当前棋谱主线导出为 SGF，围棋与五子棋共用同一入口。"""
        def fail(message):
            if notify:
                self.show_error("无法导出 SGF", message)
            return False, message

        if not self.record or not any(move != RESUME for move in self.record["moves"]):
            return fail("当前棋谱没有可导出的着手。")
        try:
            name = self.select_sgf_save_file() if parent is None else self.select_sgf_save_file(parent=parent)
            if not name:
                return False, ""
            self.export_sgf_file(name)
            self.status.set(f"已导出 SGF：{Path(name).name}")
            return True, ""
        except (OSError, ValueError, tk.TclError) as exc:
            return fail(str(exc) or "导出 SGF 失败。")

    def open_game(self, *, parent=None, notify=True, review_only=False):
        def fail(message):
            if notify:
                self.show_error("无法打开棋谱", message)
            return False, message

        try:
            name = self.select_record_file() if parent is None else self.select_record_file(parent=parent)
            if not name:
                return False, ""
            path = Path(name).absolute()
            if path.suffix.lower() == ".sgf":
                self.import_sgf_file(path)
                if notify:
                    self.status.set(f"已导入 SGF：{path.name}")
                return True, ""
            local = path.parent == self.record_library.directory.absolute()
            record = self.record_library.read_local(path) if local else read_record(path)
        except InvalidKomi as exc:
            return fail(str(exc))
        except (OSError, ValueError, KeyError, TypeError, tk.TclError):
            return fail("无法读取所选文件，请选择有效的棋习 JSON 或 SGF 棋谱。")
        if not local:
            self.refresh_recent_records(clear_error=False)
            if (any(row["id"] == record["id"] for row in self.library_records)
                    or os.path.lexists(SAVES / (record["id"] + ".json"))):
                record["id"] = new_record_id()
        opened = self.load_record(record, path=path if local else None, notify=False, review_only=review_only)
        return (True, "") if opened else fail(SWITCH_SAVE_ERROR)

    def open_recent_record(self, record_id, *, notify=True, review_only=False):
        self.recent_record_error = ""
        try:
            record, path = self.record_library.read_saved_entry(record_id)
        except FileNotFoundError:
            message = "找不到这份棋谱，已刷新棋谱库。"
        except (OSError, ValueError, KeyError, TypeError):
            message = "这份棋谱已变更或无法读取，已刷新棋谱库。"
        else:
            return self.load_record(record, path=path, from_library=True, notify=notify, review_only=review_only)
        self.refresh_recent_records()
        self.recent_record_error = message
        if notify:
            self.show_error("无法打开棋谱", message)
        return False

    def load_record(self, record, *, path=None, from_library=False, notify=True, review_only=False):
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
        availability = "ready"
        if from_library:
            availability = self.record_availability(record, self.saved_model_version(record["game"], record["opponent"]))
            status = summarize_record(record)["status"]
            review_only = review_only or not self.can_continue_record(status, availability)
        self.record = record
        if hasattr(self, "forbidden_var"):
            self.forbidden_var.set(forbidden_mode(record.get("rules", "")) if record["game"] == "gomoku" else "off")
        self.record_source = (path, deepcopy(record)) if path is not None else None
        self.game_var.set(GAME_LABELS[record["game"], record["size"]])
        self.opponent.set(record["opponent"])
        self.choices(record["game"], saved_opponent=record["opponent"])
        self.side.set("执黑" if record["player"] == 1 else "执白")
        self.reset_view(review_only=review_only)
        if self.mode == "play" and record["game"] == "gomoku" and record["moves"]:
            self._update_gomoku_curve(full=True)
        if from_library and availability == "missing" and status == "playing":
            self.status.set("原陪练引擎或权重不可用，已打开棋谱复盘。")
        return True

    def at_final_score(self):
        return (self.mode == "review" and not self.review_trial and self.cursor == len(self.record["moves"])
                and self.state.game == "go" and self.state.passes == 2 and self.record["scored"])

    def history(self):
        if self.mode == "branch":
            b = self.record["branches"][self.branch]
            return self.record["moves"][:b["ply"]] + b["moves"]
        if self.mode == "practice":
            return self.record["moves"][:self.cursor] + self.practice_moves()
        if self.mode == "review":
            prefix = self.record["moves"][:self.cursor]
            if self.review_trial and self.record["game"] == "go" and prefix[-2:] == [PASS, PASS]:
                prefix = prefix + [RESUME]
            return prefix + self.review_trial
        return self.record["moves"][:self.cursor]

    def move_number(self, ply):
        return sum(move != RESUME for move in self.record["moves"][:ply]) + 1

    def can_pass(self):
        if self.state.game != "go" or self.state.ended or self.mode == "review":
            return False
        if self.ai_turn():
            return False
        if self.mode == "practice" and getattr(self.practice, "puzzle_id", None):
            return False
        return self.mode != "practice" or self.practice.move is None

    def update_board(self):
        if self.mode == "practice" and getattr(self, "practice", None) and self.practice.puzzle_id:
            seq = (list(self.practice.reference[:self.practice.reference_steps])
                   if self.practice.puzzle_solution_mode else list(self.practice.puzzle_moves))
            self.state = replay_from(self.practice.start, seq)[-1]
            s = self.state
            self.title.set(f"{self.practice.puzzle_title}  /  {sum(p != RESUME for p in seq)} 手")
            desc = (f"{s.size} 路 · 面积计分 · 白贴 7.5 点" if s.game == "go"
                    else f"{s.size} × {s.size} · {'连珠禁手规则' if normalize_forbidden(getattr(s, 'forbidden', 'off')) != 'off' else '自由规则'} · 五连及以上获胜")
            self.summary.config(text="残局练习   ·   " + desc)
            turns = [p for p in seq if p != RESUME]
            first_turn = self.practice.puzzle_turn
            self.recent.configure(
                text="   ".join(COLORS[first_turn if i % 2 == 0 else -first_turn] + " " + label(p, s.size)
                                for i, p in list(enumerate(turns))[-3:]) or self.practice.puzzle_goal
            )
            self.review_btn.state(["disabled"])
            for btn in (self.pass_btn, self.score_btn, self.resume_btn):
                btn.grid_remove()
            self.present_branch()
            if self.practice.puzzle_solution_mode:
                self.status.set(f"正解演示 · {self.practice.reference_steps} / {len(self.practice.reference)} 手")
            elif self.practice.puzzle_status == "solved":
                self.status.set("解题成功！")
            elif self.practice.puzzle_status == "failed":
                self.status.set("走法有误，可点击「再试一次」或「看对手应手」。")
            elif s.result is not None:
                self.status.set("和棋" if s.result == 0 else COLORS[s.result] + "方连五获胜")
            else:
                self.status.set(f"残局练习 · 轮到{COLORS[s.turn]}方落子")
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
            return
        moves = self.history()
        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        self.state = replay(self.record["game"], moves, self.record["size"], forbidden=forbidden)[-1]
        self.variation_hover = None
        if self.mode != "review":
            self.continuous = False
            self.continuous_scheduled = False
        if self.mode != "play" and self.immersive:
            self.set_immersive(False)
        if self.mode == "play":
            self.immersive_button.pack(side="right", padx=(0, 8))
        else:
            self.immersive_button.pack_forget()
        s = self.state
        self.title.set(f"{self.game_var.get()}  /  {sum(p != RESUME for p in moves)} 手")
        komi = self.record.get("komi", KOMI)
        desc = (f"{s.size} 路 · 面积计分 · 白贴 {komi:g} 点" if s.game == "go"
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
        self.update_analysis_shortcut()
        self.maybe_continuous_variation()

    def set_immersive(self, enabled):
        immersive = bool(enabled and self.mode == "play")
        if immersive == self.immersive and self.side_panel.winfo_manager():
            if not immersive:
                self.immersive_button.configure(text="沉浸模式")
                return
        changed = immersive != self.immersive
        self.immersive = immersive
        if immersive:
            self.side_panel.grid_remove()
            if changed:
                self.board_frame.grid_configure(padx=0)
                self.board_frame.configure(padx=28, pady=24)
                self.table.configure(padx=12, pady=12)
                self._immersive_window = (self.root.state(), self.root.geometry())
                if self._immersive_window[0] != "withdrawn":
                    try:
                        self.root.state("zoomed")
                    except tk.TclError:
                        pass
        else:
            self.side_panel.grid()
            if changed:
                self.board_frame.grid_configure(padx=(0, 12))
                self.board_frame.configure(padx=12, pady=10)
                self.table.configure(padx=16, pady=14)
                window = getattr(self, "_immersive_window", None)
                if window and window[0] != "withdrawn":
                    try:
                        self.root.state(window[0] if window[0] == "zoomed" else "normal")
                        if window[0] != "zoomed":
                            self.root.geometry(window[1])
                    except tk.TclError:
                        pass
                self._immersive_window = None
        self.immersive_button.configure(text="退出沉浸" if immersive else "沉浸模式")

    def toggle_immersive(self):
        self.set_immersive(not self.immersive)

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
        variations = self.variation_snapshot()
        preview = variations["preview"]
        if self.variation_hover is not None and 0 <= self.variation_hover < len(variations["options"]):
            preview = variations["options"][self.variation_hover]["preview"]
        shown_board = preview["board"] if preview else self.state.board
        numbers = {point: i + 1 for i, point in enumerate(preview["movePoints"]) if point is not None} if preview else {}
        marked = set() if preview else set(self.state.winning)
        if self.card and self.stage >= 2:
            if not preview:
                marked.update(point for point in self.card.region
                              if self.mode not in ("play", "branch") or self.state.board[point] != 0
                              or point in self.card.pv[:1])
        if self.card and self.stage >= 2 and self.mode in ("play", "branch") and self.card.pv:
            marked.update(point for point in self.card.pv[:1] if point != PASS)
        if self.mode == "practice" and getattr(self, "practice", None) and getattr(self.practice, "puzzle_id", None):
            if (self.practice.puzzle_hint_shown and not self.practice.puzzle_solution_mode
                    and len(self.practice.puzzle_moves) < len(self.practice.reference)):
                marked.add(self.practice.reference[len(self.practice.puzzle_moves)])
            done_play = not self.practice.puzzle_solution_mode and self.practice.puzzle_status == "solved"
            done_demo = (self.practice.puzzle_solution_mode
                         and self.practice.reference_steps >= len(self.practice.reference))
            if (done_play or done_demo) and self.state.game == "gomoku" and not self.state.winning:
                marked.update(puzzle_threat_marks(self.state, self.practice.puzzle_turn))
        dead = self.record["dead"] if self.mode == "play" and self.state.passes == 2 else ()
        moves = self.history()
        last = moves[-1] if moves else None
        for p, color in enumerate(shown_board):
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
            if preview and p in numbers and color:
                c.create_text(x, y, text=str(numbers[p]), fill="#fff8ef" if color == 1 else "#7c3420",
                              font=("Segoe UI", -max(10, int(step*.38)), "bold"))
            if not preview and p == last and color:
                r = max(3, step*.105)
                c.create_oval(x-r, y-r, x+r, y+r, outline="#fff0ab" if color == 1 else "#885024", width=2)
            if p in dead:
                c.create_text(x, y, text="×", fill="#c53e25", font=("Segoe UI", -20, "bold"))
        # 悬停预览时只保留这一条变化，其他胜率点暂时从棋盘隐藏。
        if self.variation_hover is None:
            for option in variations["options"]:
                p, winrate = option["point"], option["blackWinrate"]
                if p < 0 or p >= len(shown_board):
                    continue
                x, y = x0 + p % self.state.size * step, y0 + p // self.state.size * step
                occupied = bool(shown_board[p])
                r = step * (.20 if occupied else .40)
                if occupied:
                    x, y = x + step*.30, y - step*.30
                c.create_oval(x-r, y-r, x+r, y+r, fill="#d5a080", outline="#a94729", tags="variation-candidate")
                c.create_text(x, y, text="—" if winrate is None else f"{winrate * 100:.0f}%",
                              fill="#662c1b", tags="variation-candidate",
                              font=("Segoe UI", -max(6, int(step*(.16 if occupied else .30))), "bold"))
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
        point = self.point_at(event)
        self.set_target(point)
        data = self.variation_snapshot()
        hovered = next((i for i, option in enumerate(data["options"]) if option["point"] == point), None)
        if hovered is not None:
            x = self.x0 + (point % self.state.size) * self.step
            y = self.y0 + (point // self.state.size) * self.step
            if (event.x - x) ** 2 + (event.y - y) ** 2 > (self.step * .45) ** 2:
                hovered = None
        if hovered != self.variation_hover:
            self.variation_hover = hovered
            self.draw()

    def leave_board(self, event=None):
        self.set_target(None)
        if self.variation_hover is not None:
            self.variation_hover = None
            self.draw()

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
            options = self.variation_snapshot()["options"]
            selected = next((i for i, option in enumerate(options) if option["point"] == point), None)
            if selected is not None:
                try:
                    self.select_variation(selected)
                except ValueError:
                    pass
                return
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
                self.status.set("等待 AI 应手。" if self.model_analysis_enabled[s.game]
                                else "AI 已关闭。开启 AI 后可从当前局面继续。")
            return
        self.append_move(point)

    def place_review_trial(self, point):
        try:
            position = self.state.play(RESUME) if self.state.game == "go" and self.state.passes == 2 else self.state
            position.play(point)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.cancel()
        self.review_trial.append(point)
        base = sum(move != RESUME for move in self.record["moves"][:self.cursor])
        self.review_trial_curve = [item for item in self.review_trial_curve
                                   if item["ply"] < base + len(self.review_trial)]
        self.card, self.stage, self.lesson_index = None, 0, None
        self.notes.set("")
        self.update_board()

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
        if not self.model_analysis_enabled["gomoku"]:
            return None
        return self.analysis_override(self.record["opponent"])

    def _record_winrate(self, ply, winrate):
        if not self.model_analysis_enabled["go"]:
            return
        if ply <= 0 or not isinstance(winrate, (int, float)):
            return
        wr = round(max(0.0, min(1.0, float(winrate))), 3)
        self.review_curve = [pt for pt in self.review_curve if pt["ply"] != ply]
        self.review_curve.append({"ply": ply, "winrate": wr})
        self.review_curve.sort(key=lambda pt: pt["ply"])

    def _update_gomoku_curve(self, full=False):
        if not self.model_analysis_enabled["gomoku"]:
            return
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
        if not self.model_analysis_enabled["gomoku"]:
            return []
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
        b,w = area_score(self.state.board, self.record["dead"], self.record.get("komi", KOMI))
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
            net = load_net(self.trial_path)[0]
            warm_gomoku(net)
            self.trial_net = net
        return self.trial_net

    def maybe_ai(self):
        record, s = self.record, self.state
        if not self.ai_turn() or self.active:
            return
        if not self.model_analysis_enabled[s.game]:
            self.status.set("AI 已关闭。开启 AI 后可从当前局面继续。")
            return
        chosen = self.selected_model(s.game, record["opponent"])
        if self.mode == "branch" and chosen == record["opponent"]:
            availability = self.record_availability(record, self.saved_model_version(record["game"], record["opponent"]))
            if availability != "ready":
                self.status.set("原陪练引擎或权重不可用，或权重版本不匹配。")
                return
        moves = self.history()
        mode, branch = self.mode, self.branch
        settings = dict(self.model_debug_settings[s.game])
        ticket = self.ticket + 1
        cancelled = lambda: self.ticket != ticket

        def think():
            started = time.monotonic()
            if s.game == "go":
                options = {"cancelled": cancelled}
                if settings["maxTime"]:
                    options["max_time"] = settings["maxTime"]
                if settings["policyTemperature"]:
                    options["policy_temperature"] = settings["policyTemperature"]
                model_path, version = self.engines.go_model(chosen)
                if chosen != "KataGo":
                    options["model_path"] = model_path
                r = self.engines.go.analyze(moves, settings["visits"], size=s.size, **options)
                choice = min(r["moveInfos"], key=lambda m: m["order"])
                root_info = r.get("rootInfo") or {}
                # 本机配置报告黑方视角，预装远程按行棋方报告，记录曲线前统一成黑方。
                before_wr = black_winrate(self.engines.go, root_info.get("winrate"), s.turn)
                after_wr = black_winrate(self.engines.go, choice.get("winrate"), s.turn)
                from coach import _extract_go_candidates
                cands = _extract_go_candidates(r, s.size)
                point, extra = go_point(choice["move"], s.size), (before_wr, after_wr, cands)
                visits = (r.get("rootInfo") or {}).get("visits")
            else:
                if chosen == TRIAL:
                    net, version = self.trial(), self.trial_path.name
                else:
                    net, meta = self.engines.gomoku(chosen)
                    version = meta["sha256"]
                visits = settings["visits"]
                if isinstance(net, FCNNetwork) and s.size == 15:
                    tier = str(chosen).split(" · ", 1)[0]
                    visits = {"初级": 48, "中级": 96, "高级": 160}.get(tier, visits)
                options = {"cancelled": cancelled}
                if settings["maxTime"]:
                    options["max_time"] = settings["maxTime"]
                if settings["exploration"] != 1.5:
                    options["exploration"] = settings["exploration"]
                root = searches(net, [s], visits, **options)[0]
                point = best(root)
                count = getattr(root, "count", None)
                visits = max(0, count - 1) if type(count) is int else None
                extra = None
            info = {"game": s.game, "opponent": chosen, "move": label(point, s.size),
                    "visits": visits, "elapsed": round(time.monotonic() - started, 3), "settings": settings}
            return point, version, extra, info
        def done(pair):
            if (self.record is not record or self.mode != mode or self.branch != branch
                    or self.history() != moves or not self.model_analysis_enabled[s.game]):
                return
            move, version = pair[:2]
            extra = pair[2] if len(pair) > 2 else None
            if chosen == record["opponent"] and record["model"] and record["model"] != version:
                self.status.set("原陪练权重版本不匹配。" if mode == "branch"
                                else "当前模型版本与保存的对局不同，请新开一局。")
                return
            if mode == "play":
                if record["opponent"] != chosen:
                    record["opponent"] = chosen
                    self.opponent.set(chosen)
                record["model"] = version
                if s.game == "go" and extra is not None and self.model_analysis_enabled["go"]:
                    before_wr, after_wr, cands = extra
                    before_ply = sum(p != RESUME for p in moves)
                    if before_ply > 0:
                        self._record_winrate(before_ply, before_wr)
                    self._record_winrate(before_ply + 1, after_wr)
                    if cands:
                        self.review_candidates[len(moves)] = cands
            if len(pair) > 3:
                self.model_debug_last = pair[3]
                if self.model_debug_dialog is not None and self.model_debug_dialog.winfo_exists():
                    self.model_debug_summary_var.set(self.model_debug_summary())
            self.append_move(move)
        self.submit(think, done, "AI 思考中…", kind="ai", analysis_game=s.game)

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

    def undo_review_trial(self):
        if self.mode != "review" or not self.review_trial:
            raise ValueError("当前没有可撤回的试下")
        self.cancel()
        self.review_trial.pop()
        base = sum(move != RESUME for move in self.record["moves"][:self.cursor])
        self.review_trial_curve = [item for item in self.review_trial_curve
                                   if item["ply"] <= base + len(self.review_trial)]
        self.update_board()

    def reset_review_trial(self):
        if self.mode != "review" or not self.review_trial:
            raise ValueError("当前没有试下")
        self.cancel()
        self.review_trial = []
        self.review_trial_curve = []
        self.update_board()

    def navigate(self, delta):
        if self.mode == "practice":
            return
        if self.mode == "review" and self.review_trial and delta < 0:
            self.undo_review_trial()
            return
        self.cancel_for_navigation()
        self.review_trial = []
        self.review_trial_curve = []
        if self.mode == "branch":
            self.cursor = self.record["branches"][self.branch]["ply"]
        self.cursor = max(0, min(len(self.record["moves"]), self.cursor+delta))
        self.mode, self.card, self.stage = "review", None, 0
        self.lesson_index = None
        self.notes.set("")
        self.update_board()

    def cancel_for_navigation(self):
        self.cancel()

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

        self.cancel_for_navigation()
        self.review_trial = []
        self.review_trial_curve = []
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
        if getattr(self, "mode", None) != "practice" or not getattr(self, "practice", None):
            return None
        practice = self.practice
        if getattr(practice, "puzzle_id", None):
            can_step = (
                practice.reference_steps < len(practice.reference)
                if practice.puzzle_solution_mode
                else (
                    practice.puzzle_status == "failed"
                    and "trial" not in practice.replies
                    and not self.state.ended
                )
            ) and not self.active
            book = getattr(self, "mistake_book", None)
            in_mistakes = bool(book.has_puzzle_mistake(practice.puzzle_id)) if book is not None else False
            return {
                "kind": "puzzle",
                "line": "reference" if practice.puzzle_solution_mode else "trial",
                "awaitingMove": practice.puzzle_status == "playing" and not practice.puzzle_solution_mode,
                "canStep": can_step,
                "canCompare": False,
                "canSave": False,
                "puzzleId": practice.puzzle_id,
                "puzzleTitle": practice.puzzle_title,
                "puzzleGoal": practice.puzzle_goal,
                "puzzleCategory": practice.puzzle_category,
                "puzzleDifficulty": practice.puzzle_difficulty,
                "puzzleStatus": practice.puzzle_status,
                "puzzleHintShown": practice.puzzle_hint_shown,
                "puzzleSolutionMode": practice.puzzle_solution_mode,
                "puzzleNextId": practice.puzzle_next_id,
                "puzzleInMistakes": in_mistakes,
                "canCollectPuzzle": not in_mistakes,
                "mistakeId": practice.mistake_id,
                "mistakeStatus": practice.mistake_status,
                "mistakePassed": practice.mistake_passed,
                "mistakeStreak": practice.mistake_streak,
            }
        compare = ("trial" in practice.replies or (practice.mistake_id is not None and practice.move is not None)) and not self.active
        if practice.line == "reference":
            can_step = practice.reference_steps < len(practice.reference)
        else:
            can_step = practice.move is not None and practice.line not in practice.replies and not self.state.ended
        can_save = compare and not practice.saved and not practice.mistake_id
        return {
            "line": practice.line, "awaitingMove": practice.move is None,
            "canStep": can_step and not self.active, "canCompare": compare,
            "canSave": can_save,
            "kind": "mistake" if practice.mistake_id else "review",
            "mistakeId": practice.mistake_id,
            "mistakeStatus": practice.mistake_status,
            "mistakePassed": practice.mistake_passed,
            "mistakeStreak": practice.mistake_streak,
            "mistakeTitle": practice.mistake_source_title,
        }

    def practice_moves(self, line=None):
        practice = self.practice
        if getattr(practice, "puzzle_id", None):
            if line == "reference" or practice.puzzle_solution_mode:
                return list(practice.reference[:practice.reference_steps])
            return list(practice.puzzle_moves)
        line = practice.line if line is None else line
        if line == "reference":
            return list(practice.reference[:practice.reference_steps])
        first = practice.move if line == "trial" else (self.record["moves"][self.cursor] if self.cursor < len(self.record["moves"]) else None)
        if first is None:
            return []
        reply = practice.replies.get(line)
        return [first] if reply is None else [first, reply]

    def practice_reset(self):
        self.cancel()
        if getattr(self, "practice", None) and getattr(self.practice, "puzzle_id", None):
            self.mode, self.stage = "practice", 0
            self.practice.puzzle_moves = []
            self.practice.puzzle_status = "playing"
            self.practice.puzzle_hint_shown = False
            self.practice.puzzle_solution_mode = False
            self.practice.puzzle_had_mistake = False
            self.practice.mistake_passed = None
            self.practice.mistake_recorded = False
            self.practice.line = "trial"
            self.practice.move = None
            self.practice.replies = {}
            self.practice.reference_steps = 0
            self.notes.set("")
            self.update_board()
            return
        if getattr(self, "practice", None) and getattr(self.practice, "mistake_id", None):
            self.practice.mistake_passed = None
            self.practice.mistake_recorded = False
            forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
            moves_prefix = self.record["moves"][:-1] if len(self.record["moves"]) > self.cursor else self.record["moves"]
            start = replay(self.record["game"], moves_prefix, self.record["size"], forbidden=forbidden)[-1]
            self.mode, self.stage = "practice", 0
            self.practice.start = start
            self.practice.move = None
            self.practice.replies = {}
            self.update_board()
            self.notes.set(f"错题复习 · 请重新思考本手最佳着法。\n提示：{self.practice.mistake_hint or '无特殊提示'}")
            return
        if self.card is None:
            return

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
        if self.practice and (self.practice.mistake_id or self.practice.puzzle_id):
            is_puzzle = bool(self.practice.puzzle_id)
            self.cancel()
            self.practice = None
            ret = self._mistake_return
            self._mistake_return = None
            if ret:
                self.record = ret["record"]
                self.record_source = ret["record_source"]
                self.mode = ret["mode"]
                self.cursor = ret["cursor"]
                self.cards = ret["cards"]
                self.selected_lesson = ret["selected_lesson"]
                self.review_curve = ret["review_curve"]
                self.review_candidates = ret["review_candidates"]
                self.card = ret.get("card")
                self.stage = ret.get("stage", 0)
                self.lesson_index = ret.get("lesson_index")
                if is_puzzle:
                    self.notes.set("")
                if self.mode == "review":
                    self.show_review()
                elif self.mode == "play":
                    self.show_setup()
                self.update_board()
                self.status.set("已退出残局练习。" if is_puzzle else "已退出错题复习。")
                return
            else:
                self.new_game()
                return
        self.select_lesson(self.lesson_index)

    def practice_place(self, point):
        if getattr(self.practice, "puzzle_id", None):
            if self.practice.puzzle_solution_mode or self.practice.puzzle_status != "playing":
                return
            try:
                self.state.play(point)
            except ValueError as exc:
                self.status.set(str(exc))
                return
            puzzle = self.puzzle_bank.get_puzzle(self.practice.puzzle_id)
            if not puzzle:
                return
            ev = self.puzzle_bank.evaluate_move(puzzle, self.practice.puzzle_moves, point)
            outcome = ev.get("outcome")
            if outcome == "solved":
                self.practice.puzzle_moves.append(point)
                if ev.get("reply") is not None:
                    self.practice.puzzle_moves.append(ev["reply"])
                self.practice.puzzle_status = "solved"
                self.puzzle_bank.record_attempt(self.practice.puzzle_id, True)
                self.practice.puzzle_next_id = self.puzzle_bank.next_puzzle_id(self.practice.puzzle_id)
                book = getattr(self, "mistake_book", None)
                if book is not None and not self.practice.mistake_recorded:
                    mid = self.practice.mistake_id or book.get_puzzle_mistake_id(self.practice.puzzle_id)
                    if mid:
                        passed = not self.practice.puzzle_had_mistake
                        updated = book.record_attempt(mid, passed)
                        if updated:
                            self.practice.mistake_id = mid
                            self.practice.mistake_passed = passed
                            self.practice.mistake_recorded = True
                            self.practice.mistake_status = updated.get("status", self.practice.mistake_status)
                            self.practice.mistake_streak = updated.get("streak", self.practice.mistake_streak)
                self.notes.set(ev.get("comment") or "")
                self.update_board()
            elif outcome == "continue":
                self.practice.puzzle_moves.append(point)
                if ev.get("reply") is not None:
                    self.practice.puzzle_moves.append(ev["reply"])
                self.notes.set("")
                self.update_board()
            elif outcome == "refuted":
                self.practice.puzzle_moves.append(point)
                if ev.get("reply") is not None:
                    self.practice.puzzle_moves.append(ev["reply"])
                self.practice.puzzle_status = "failed"
                self.practice.puzzle_had_mistake = True
                self.puzzle_bank.record_attempt(self.practice.puzzle_id, False)
                book = getattr(self, "mistake_book", None)
                if book is not None:
                    created, _ = book.add_puzzle_mistake(puzzle, source="auto", bad_move=point)
                    if created:
                        self.last_mistake_notice = "已自动收录至错题本"
                self.notes.set(ev.get("comment") or "")
                self.update_board()
            elif outcome == "wrong":
                self.practice.puzzle_moves.append(point)
                self.practice.move = point
                self.practice.puzzle_status = "failed"
                self.practice.puzzle_had_mistake = True
                self.puzzle_bank.record_attempt(self.practice.puzzle_id, False)
                book = getattr(self, "mistake_book", None)
                if book is not None:
                    created, _ = book.add_puzzle_mistake(puzzle, source="auto", bad_move=point)
                    if created:
                        self.last_mistake_notice = "已自动收录至错题本"
                self.notes.set("")
                self.update_board()
            return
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

        if self.practice.mistake_id and not self.practice.mistake_recorded:
            passed = True
            if self.practice.reference:
                passed = (point == self.practice.reference[0])
            elif self.practice.mistake_bad_move is not None:
                passed = (point != self.practice.mistake_bad_move)

            updated = self.mistake_book.record_attempt(self.practice.mistake_id, passed)
            if updated:
                self.practice.mistake_passed = passed
                self.practice.mistake_recorded = True
                self.practice.mistake_status = updated.get("status", self.practice.mistake_status)
                self.practice.mistake_streak = updated.get("streak", self.practice.mistake_streak)

            if passed:
                self.notes.set(f"答对！命中参考正解，连续答对 {self.practice.mistake_streak}/2 次。")
            else:
                self.notes.set(f"走法与参考正解不同，可点击「下一步」查看应手，或切换「对照实战 / 参考变化」。\n详细分析：{self.practice.mistake_detail or '无'}")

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
        if practice.puzzle_id:
            if practice.puzzle_solution_mode:
                if practice.reference_steps < len(practice.reference):
                    practice.reference_steps += 1
                    self.update_board()
                return
            if practice.puzzle_status == "failed" and "trial" not in practice.replies and not self.state.ended:
                history = list(practice.puzzle_moves)
                state = self.state
                opponent = self.record["opponent"]
                initial_stones = [(1, p) for p in practice.puzzle_black] + [(-1, p) for p in practice.puzzle_white]
                initial_player = practice.puzzle_turn

                def load_gomoku():
                    model = self.analysis_override(opponent)
                    return self.engines.gomoku("高级")[0] if model is None else model

                def analyze():
                    try:
                        point = practice_reply(
                            self.engines,
                            history,
                            state,
                            load_gomoku,
                            initial_stones=initial_stones,
                            initial_player=initial_player,
                        )
                        if point is not None:
                            state.play(point)
                        return point
                    except (ValueError, KeyError, IndexError, RuntimeError, OSError):
                        return None

                def done(point):
                    practice.replies["trial"] = point
                    if point is not None:
                        practice.puzzle_moves.append(point)
                    self.update_board()

                self.submit(analyze, done, "正在分析对手应手…")
            return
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
        use_model = self.model_analysis_enabled[state.game]
        selected = self.selected_model(state.game, opponent)
        ticket = self.ticket + 1
        cancelled = lambda: self.ticket != ticket

        def load_gomoku():
            return self.analysis_override(selected, effective=True)

        def analyze():
            try:
                options = {"cancelled": cancelled} if use_model else {"use_model": False}
                if use_model and state.game == "go" and selected != "KataGo":
                    options["go_model_path"] = self.engines.go_model(selected)[0]
                point = practice_reply(self.engines, history, state, load_gomoku, **options)
                if point is not None:
                    state.play(point)
                return point
            except (ValueError, KeyError, IndexError, RuntimeError, OSError):
                return None

        def done(point):
            practice.replies[line] = point
            self.present_practice()

        self.submit(analyze, done, "正在分析对手应手…", kind="analysis", analysis_game=state.game)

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
            self.notes.set("")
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
            self.status.set("模型分析已关闭，暂时无法给出对手应手。" if not self.model_analysis_enabled[self.state.game]
                            else "暂时无法给出对手应手。")
        card_detail = self.card.detail if self.card else ""
        detail = (card_detail or practice.mistake_detail) if line == "actual" else ""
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

    def start_mistake(self, mistake_id: str) -> bool:
        item = self.mistake_book.get_mistake(mistake_id)
        if not item:
            raise ValueError("错题不存在")
        if item.get("kind") == "puzzle" and item.get("puzzleId"):
            bank = getattr(self, "puzzle_bank", None)
            puzzle = bank.get_puzzle(item["puzzleId"]) if bank is not None else None
            if not puzzle:
                self.show_error("无法打开错题", "关联残局不存在或已删除")
                return False
            return self.start_puzzle(item["puzzleId"], mistake_id=mistake_id)
        self.cancel()
        if self.record and not self.record.get("_mistakeTemp") and (self.record["moves"] or self.record["branches"]):
            try:
                self.save()
            except OSError:
                pass

        if not getattr(self.record, "get", lambda *_: False)("_mistakeTemp"):
            self._mistake_return = {
                "record": deepcopy(self.record),
                "record_source": self.record_source,
                "mode": self.mode,
                "cursor": self.cursor,
                "cards": list(getattr(self, "cards", [])),
                "selected_lesson": getattr(self, "selected_lesson", None),
                "review_curve": list(self.review_curve),
                "review_candidates": dict(self.review_candidates),
            }

        temp_record = {
            "id": "mistake-" + item["id"],
            "game": item["game"],
            "size": item["size"],
            "rules": item["rules"],
            "player": item["player"],
            "moves": list(item["movesPrefix"]) + ([item["badMove"]] if item["badMove"] is not None else []),
            "branches": [],
            "dead": [],
            "scored": False,
            "title": item.get("sourceTitle") or "错题复习",
            "opponent": self.default_opponent_for(item["game"]),
            "_mistakeTemp": True,
        }
        self.record = temp_record
        self.record_source = None
        self.mode = "practice"
        self.cursor = len(item["movesPrefix"])
        self.cards = []
        self.selected_lesson = None

        forbidden = normalize_forbidden(temp_record.get("forbidden", forbidden_mode(temp_record.get("rules", ""))))
        states = replay(temp_record["game"], temp_record["moves"][:self.cursor], temp_record["size"], forbidden=forbidden)
        start_state = states[-1] if states else Position(temp_record["size"], game=temp_record["game"], rules=temp_record["rules"])

        self.practice = Practice(
            start=start_state,
            reference=tuple(item["pv"]),
            mistake_id=item["id"],
            mistake_bad_move=item["badMove"],
            mistake_source_title=item.get("sourceTitle", ""),
            mistake_status=item["status"],
            mistake_streak=item["streak"],
            mistake_hint=item.get("hint", ""),
            mistake_detail=item.get("detail", ""),
        )
        self.show_review()
        self.update_board()
        self.notes.set(f"错题复习 · 请思考本手最佳着法。\n提示：{item.get('hint') or '无特殊提示'}")
        return True

    def start_puzzle(self, puzzle_id: str, *, mistake_id: str | None = None) -> bool:
        bank = getattr(self, "puzzle_bank", None)
        item = bank.get_puzzle(puzzle_id) if bank is not None else None
        if not item:
            raise ValueError("残局不存在")
        self.cancel()
        if self.record and not self.record.get("_mistakeTemp"):
            if self.record["moves"] or self.record["branches"]:
                try:
                    self.save()
                except OSError:
                    pass
            self._mistake_return = {
                "record": deepcopy(self.record),
                "record_source": self.record_source,
                "mode": self.mode,
                "cursor": self.cursor,
                "cards": list(getattr(self, "cards", [])),
                "selected_lesson": getattr(self, "selected_lesson", None),
                "review_curve": list(self.review_curve),
                "review_candidates": dict(self.review_candidates),
                "card": getattr(self, "card", None),
                "stage": getattr(self, "stage", 0),
                "lesson_index": getattr(self, "lesson_index", None),
            }

        temp_record = {
            "id": "puzzle-" + item["id"],
            "game": item["game"],
            "size": item["size"],
            "rules": item["rules"],
            "player": item["turn"],
            "moves": [],
            "branches": [],
            "dead": [],
            "scored": False,
            "title": item["title"],
            "opponent": self.default_opponent_for(item["game"]),
            "_mistakeTemp": True,
            "_puzzleTemp": True,
        }
        start_state = from_stones(
            item["game"],
            item["size"],
            item["black"],
            item["white"],
            turn=item["turn"],
            forbidden=forbidden_mode(item["rules"]),
        )
        self.record = temp_record
        self.record_source = None
        self.mode = "practice"
        self.cursor = 0
        self.cards = []
        self.selected_lesson = None
        self.card = None
        self.stage = 0
        self.lesson_index = None

        mistake_status = ""
        mistake_streak = 0
        book = getattr(self, "mistake_book", None)
        if mistake_id and book is not None:
            m_item = book.get_mistake(mistake_id)
            if m_item:
                mistake_status = m_item.get("status", "")
                mistake_streak = m_item.get("streak", 0)

        self.practice = Practice(
            start=start_state,
            reference=tuple(item["solutions"][0]["moves"]),
            mistake_id=mistake_id,
            mistake_status=mistake_status,
            mistake_streak=mistake_streak,
            puzzle_id=item["id"],
            puzzle_title=item["title"],
            puzzle_goal=item["goal"],
            puzzle_hint=item["hint"],
            puzzle_category=item["category"],
            puzzle_difficulty=item["difficulty"],
            puzzle_black=tuple(item["black"]),
            puzzle_white=tuple(item["white"]),
            puzzle_turn=item["turn"],
            puzzle_next_id=bank.next_puzzle_id(item["id"]),
        )
        self.show_review()
        self.update_board()
        self.notes.set("")
        return True

    def puzzle_hint(self):
        if self.mode == "practice" and getattr(self, "practice", None) and self.practice.puzzle_id:
            self.practice.puzzle_hint_shown = True
            self.notes.set(self.practice.puzzle_hint)
            self.update_board()

    def puzzle_solution(self):
        if self.mode == "practice" and getattr(self, "practice", None) and self.practice.puzzle_id:
            self.cancel()
            self.practice.puzzle_solution_mode = True
            self.practice.puzzle_had_mistake = True
            self.practice.line = "reference"
            self.practice.reference_steps = 1 if self.practice.reference else 0
            item = self.puzzle_bank.get_puzzle(self.practice.puzzle_id)
            comment = ""
            if item and item.get("solutions"):
                comment = item["solutions"][0].get("comment") or ""
            self.notes.set(comment)
            self.update_board()

    def puzzle_next(self):
        if self.mode == "practice" and getattr(self, "practice", None) and self.practice.puzzle_id and self.practice.puzzle_next_id:
            self.start_puzzle(self.practice.puzzle_next_id)

    def default_opponent_for(self, game):
        if game == "go":
            return "KataGo"
        options = self.opponent_choices("gomoku")
        for candidate in (DEFAULT_GOMOKU_OPPONENT, *reversed(tuple(CHECKPOINTS)), "高级"):
            if candidate in options:
                return candidate
        return next((option for option in options if option != HUMAN), HUMAN)

    def analysis_override(self, opponent, *, effective=False):
        level = opponent if effective else self.selected_model("gomoku", opponent)
        return self.trial() if level == TRIAL else self.engines.gomoku(level)[0]

    def get_lessons(self, live, done):
        moves = self.history() if live else self.record["moves"][:]
        game, player, size = self.record["game"], self.record["player"], self.record["size"]
        if self.record["opponent"] == HUMAN:
            player = 0
        opponent = self.record["opponent"]
        use_model = self.model_analysis_enabled[game]
        selected = self.selected_model(game, opponent) if use_model else None
        forbidden = normalize_forbidden(self.record.get("forbidden", forbidden_mode(self.record.get("rules", ""))))
        ticket = self.ticket + 1

        def report(points):
            self.progress.put((ticket, list(points)))

        def analyze():
            cancelled = lambda: self.ticket != ticket
            if not use_model:
                import coach as _coach
                if not live:
                    return _coach.analyze_review(self.engines, game, moves, player,
                                                 cancelled=cancelled, size=size, use_model=False,
                                                 progress=report)
                return _coach.lessons(self.engines, game, moves, player, live, None, cancelled,
                                      size=size, use_model=False)
            model = self.analysis_override(selected, effective=True) if game == "gomoku" else None
            options = {"go_model_path": self.engines.go_model(selected)[0]} if game == "go" and selected != "KataGo" else {}
            if not live:
                import coach as _coach
                if lessons is _coach.lessons:
                    return _coach.analyze_review(self.engines, game, moves, player,
                                                 trial=model, cancelled=cancelled, size=size,
                                                 progress=report, forbidden=forbidden, **options)
            return lessons(self.engines, game, moves, player, live, model, cancelled, size=size,
                           **options, forbidden=forbidden)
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
        self.submit(analyze, finish, "教练正在分析局面…", kind="analysis", analysis_game=game)

    def review(self):
        if self.mode == "practice" or not self.record["moves"]:
            return
        self.continuous = False
        self.continuous_scheduled = False
        self.review_trial = []
        self.review_trial_curve = []
        self.show_review()
        self.mode, self.cursor = "review", len(self.record["moves"])
        self.lesson_index = None
        self.card, self.stage = None, 0
        self.notes.set("")
        self.review_curve = []
        self.review_candidates = {}
        self.update_board()
        def done(cards):
            self.cards = cards
            self._auto_collect_mistakes()
            self.present_lessons()
            if cards:
                self.select_lesson(0)
            else:
                if not self.model_analysis_enabled[self.record["game"]]:
                    self.status.set("模型分析已关闭；本局没有筛出可直接判断的关键手。")
                else:
                    self.status.set("本局没有筛出符合当前标准的失误。")
        self.get_lessons(False, done)

    def pick_lesson(self, event=None):
        if not self.quiz.curselection():
            return
        self.select_lesson(self.quiz.curselection()[0])

    def select_lesson(self, index):
        self.cancel_for_navigation()
        self.review_trial = []
        self.review_trial_curve = []
        self.practice, self.lesson_index = None, index
        self.present_selected_lesson(index)
        self.card = self.cards[index]
        self.stage, self.mode, self.cursor = 1, "review", self.card.ply
        self.notes.set(self.card.hint)
        self.update_board()

    def current_variation_key(self):
        if (not getattr(self, "record", None) or getattr(self, "mode", None) != "review"
                or not hasattr(self, "state")
                or (self.state.ended and not (self.state.game == "go" and self.state.passes == 2))
                or not self.model_analysis_enabled[self.state.game]):
            return None
        return (self.record["id"], self.state.game, self.state.size, tuple(self.history()),
                self.selected_model(self.state.game, self.record["opponent"]))

    def variation_snapshot(self):
        key = self.current_variation_key()
        if key is not None and key != self.variation_key and key in self.variation_cache:
            self.variation_key = key
            self.variation_options = list(self.variation_cache[key])
            self.variation_selected = None
            self.variation_hover = None
        options = self.variation_options[:self.variation_count] if key is not None and key == self.variation_key else []
        if key != getattr(self, "_variation_preview_key", None) or self._variation_preview_cache is None:
            self._variation_preview_key, self._variation_preview_cache = key, {}
        from coach import variation_preview
        entries = []
        position = self.state.play(RESUME) if self.state.game == "go" and self.state.passes == 2 else self.state
        black = self.state.turn == 1
        for item in options:
            moves = tuple(item["pv"])
            if moves not in self._variation_preview_cache:
                self._variation_preview_cache[moves] = variation_preview(position, moves, include_steps=True)
            rate = item["winrate"]
            black_rate = None if rate is None else (rate if black else round(1 - rate, 3))
            entries.append({"point": item["point"], "label": label(item["point"], self.state.size),
                            "winrate": rate, "blackWinrate": black_rate,
                            "preview": self._variation_preview_cache[moves]})
        selected = self.variation_selected if self.variation_selected is not None and 0 <= self.variation_selected < len(entries) else None
        preview = entries[selected]["preview"] if selected is not None else None
        return {
            "canAnalyze": key is not None and not self.active,
            "busy": bool(self.active and self.variation_pending == key and key is not None),
            "color": self.state.turn if hasattr(self, "state") else 1,
            "count": self.variation_count, "options": entries,
            "selected": selected, "preview": preview,
        }

    def set_variation_count(self, count):
        if type(count) is not int or not 1 <= count <= VARIATION_LIMIT:
            raise ValueError("推荐点数必须在 1 到 6 之间")
        self.variation_count = count
        if self.variation_selected is not None and self.variation_selected >= count:
            self.variation_selected = None
        if self.variation_hover is not None and self.variation_hover >= count:
            self.variation_hover = None
        if hasattr(self, "variation_count_var"):
            self.variation_count_var.set(str(count))
        self.present_variations()
        self.draw()

    def present_variations(self):
        if not hasattr(self, "variation_list") or not hasattr(self, "state"):
            return
        data = self.variation_snapshot()
        self.variation_button.state(["!disabled" if data["canAnalyze"] else "disabled"])
        self.variation_list.delete(0, "end")
        for item in data["options"]:
            value = "暂无" if item["blackWinrate"] is None else f"{item['blackWinrate'] * 100:.1f}%"
            self.variation_list.insert("end", f"{item['label']}   黑胜率 {value}")
        if data["selected"] is not None:
            self.variation_list.selection_set(data["selected"])

    def apply_variation_progress(self, data):
        key = data.get("key")
        if key is None or key != self.current_variation_key():
            return
        options = list(data.get("options") or [])
        selected_point = None
        if (self.variation_key == key and self.variation_selected is not None
                and self.variation_selected < len(self.variation_options)):
            selected_point = self.variation_options[self.variation_selected]["point"]
        self.variation_cache[key] = options
        while len(self.variation_cache) > 64:
            self.variation_cache.pop(next(iter(self.variation_cache)))
        self.variation_key, self.variation_options = key, options
        self.variation_selected = next((i for i, item in enumerate(options)
                                        if item["point"] == selected_point), None)
        self._variation_preview_key, self._variation_preview_cache = None, {}
        rate = data.get("blackWinrate")
        if type(rate) in (int, float) and 0 <= rate <= 1:
            ply = sum(move != RESUME for move in self.history())
            if self.review_trial:
                self.review_trial_curve = [item for item in self.review_trial_curve if item["ply"] != ply]
                self.review_trial_curve.append({"ply": ply, "winrate": round(float(rate), 3)})
                self.review_trial_curve.sort(key=lambda item: item["ply"])
            else:
                self.apply_curve_progress([{"ply": ply, "winrate": rate}])
        if (self.continuous and (options or type(rate) in (int, float))
                and self.status.get() == "正在分析当前局面的推荐变化…"):
            self.status.set("持续采样中，推荐变化会随搜索更新。")
        self.progress_revision += 1
        self.present_variations()
        self.draw()

    def analyze_variations(self, *, continuous=False):
        key = self.current_variation_key()
        if key is None or self.active:
            raise ValueError("当前局面不能分析推荐变化")
        state, history = self.state, list(self.history())
        if state.game == "go" and state.passes == 2:
            state = state.play(RESUME)
            history.append(RESUME)
        game, selected = state.game, key[-1]
        ticket = self.ticket + 1
        if key != self.variation_key:
            self.variation_key, self.variation_options, self.variation_selected = None, [], None
        self.variation_hover = None

        def report(options, rate):
            self.progress.put((ticket, {"type": "variation", "key": key,
                                       "options": options, "blackWinrate": rate}))

        def analyze():
            from coach import position_variations, stream_position_variations
            cancelled = lambda: self.ticket != ticket
            net = self.analysis_override(selected, effective=True) if game == "gomoku" else None
            model_path = self.engines.go_model(selected)[0] if game == "go" and selected != "KataGo" else None
            if continuous:
                return stream_position_variations(self.engines, state, history, net=net,
                                                  go_model_path=model_path, cancelled=cancelled, report=report)
            return position_variations(self.engines, state, history, net=net,
                                       go_model_path=model_path, cancelled=cancelled, report=report)

        def finish(options):
            self.variation_pending = None
            if self.current_variation_key() != key:
                return
            if options is not None:
                self.apply_variation_progress({"key": key, "options": options})
            if continuous:
                self.continuous = False
            self.status.set("选择一个推荐点查看变化。" if self.variation_options
                            else "当前局面没有可显示的推荐变化。")
            self.present_variations()
            self.draw()

        self.submit(analyze, finish, "正在分析当前局面的推荐变化…", kind="analysis", analysis_game=game)
        self.variation_pending = key

    def set_continuous_analysis(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("持续分析开关无效")
        if enabled and (self.current_variation_key() is None or self.active):
            raise ValueError("当前局面不能开启持续分析")
        if enabled == self.continuous:
            return
        self.continuous = enabled
        if enabled:
            self.maybe_continuous_variation()
        else:
            self.continuous_scheduled = False
            if self.active and self.variation_pending is not None:
                self.cancel()
            self.status.set("已停止持续分析。")
        self.present_variations()
        self.draw()

    def maybe_continuous_variation(self):
        if (not self.continuous or self.mode != "review"
                or not getattr(self, "record", None) or self.active or self.continuous_scheduled):
            return
        if self.current_variation_key() is None:
            return
        self.continuous_scheduled = True
        self.root.after(0, self.run_continuous_variation)

    def run_continuous_variation(self):
        self.continuous_scheduled = False
        if not self.continuous or self.mode != "review" or self.active:
            return
        if self.current_variation_key() is None:
            return
        try:
            self.analyze_variations(continuous=True)
        except ValueError as exc:
            self.continuous = False
            self.status.set(str(exc))

    def select_variation(self, index):
        data = self.variation_snapshot()
        if ((self.active and self.variation_pending != self.current_variation_key())
                or (index is not None and (type(index) is not int or not 0 <= index < len(data["options"])))):
            raise ValueError("推荐变化索引无效")
        if index is not None and self.current_variation_key() != self.variation_key:
            raise ValueError("当前局面的推荐变化已失效")
        self.variation_selected = index
        self.present_variations()
        self.draw()

    def pick_variation(self, event=None):
        selection = self.variation_list.curselection()
        if selection:
            self.select_variation(selection[0])

    def hint(self):
        if self.mode == "practice":
            return
        if self.card:
            self.stage = min(2, self.stage+1)
            text = self.card.hint
            if self.stage >= 2:
                playing = self.mode in ("play", "branch")
                pv = self.card.pv[:1] if playing else self.card.pv
                title = "推荐落点：" if playing else "参考变化："
                text += "\n" + self.card.detail + "\n" + title + " → ".join(label(p, self.state.size) for p in pv)
            self.notes.set(text)
            self.draw()
        elif not self.state.ended and not self.active:
            def done(cards):
                if cards:
                    self.card, self.stage = cards[0], 1
                    self.notes.set(self.card.hint)
                else:
                    self.notes.set("模型分析已关闭；此处没有可直接判断的战术提示。"
                                   if not self.model_analysis_enabled[self.record["game"]]
                                   else "此处没有可验证的直接战术提示。")
                self.status.set("可继续提示，或尝试自己的走法。")
            self.get_lessons(True, done)

    def show_cloud_training(self):
        """备用 Tk 界面与 Web 界面共用同一个训练管理器。"""
        window = tk.Toplevel(self.root)
        window.title("KataGo 云端训练")
        window.geometry("690x610")
        window.transient(self.root)
        body = ttk.Frame(window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="为 KataGo 官方训练提供自我对弈数据", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        ttk.Label(body, text="使用官方账号登录。训练使用本机显卡和网络，模型与任务由官方服务器安排。\n关闭棋习会立即停止训练，未完成的对局不会上传。", wraplength=650).pack(anchor="w", pady=(6, 10))
        links = ttk.Frame(body)
        links.pack(fill="x")
        ttk.Button(links, text="注册账号", command=lambda: webbrowser.open("https://katagotraining.org/accounts/signup/")).pack(side="left")
        ttk.Button(links, text="查看贡献", command=lambda: webbrowser.open("https://katagotraining.org/contributions/")).pack(side="left", padx=6)
        ttk.Button(links, text="下载官方引擎", command=lambda: act(self.cloud_training.install)).pack(side="left", padx=6)

        def choose_engine():
            selected = filedialog.askopenfilename(parent=window, title="选择官方 KataGo 引擎", filetypes=[("KataGo", "*.exe")])
            if selected:
                act(lambda: self.cloud_training.select_engine(selected))

        ttk.Button(links, text="选择其他引擎…", command=choose_engine).pack(side="left")
        engine = tk.StringVar()
        ttk.Label(body, textvariable=engine, wraplength=650).pack(anchor="w", pady=6)
        form = ttk.Frame(body)
        form.pack(fill="x")
        username, password, games = tk.StringVar(), tk.StringVar(), tk.StringVar(value="4")
        backend, device = tk.StringVar(value="opencl"), tk.StringVar()
        for row, (label_text, variable, hidden) in enumerate((("用户名", username, False), ("密码", password, True), ("同时对局数（1–64）", games, False))):
            ttk.Label(form, text=label_text).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(form, textvariable=variable, show="•" if hidden else "").grid(row=row, column=1, sticky="ew", padx=8, pady=4)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="引擎类型 / 显卡编号（可留空）").grid(row=3, column=0, sticky="w", pady=4)
        device_row = ttk.Frame(form)
        device_row.grid(row=3, column=1, sticky="ew", padx=8)
        ttk.Combobox(device_row, textvariable=backend, values=("opencl", "cuda", "rocm", "tensorrt"), state="readonly", width=12).pack(side="left")
        ttk.Entry(device_row, textvariable=device, width=8).pack(side="left", padx=8)
        ttk.Label(body, text="密码不会保存；OpenCL 支持多种显卡，也可选择官方 CUDA 等版本。", wraplength=650).pack(anchor="w", pady=6)
        controls = ttk.Frame(body)
        controls.pack(fill="x")

        def act(operation):
            try:
                operation()
            except (ValueError, OSError) as exc:
                messagebox.showerror("云端训练", str(exc), parent=window)

        def start():
            try:
                count = int(games.get())
                gpu = int(device.get()) if device.get().strip() else None
            except ValueError:
                messagebox.showerror("云端训练", "对局数和显卡编号须为整数。", parent=window)
                return
            act(lambda: self.cloud_training.start(username.get(), password.get(), count, backend.get(), gpu))
            password.set("")

        start_button = ttk.Button(controls, text="开始训练", command=start)
        start_button.pack(side="left")
        stop_button = ttk.Button(controls, text="完成当前对局后停止", command=self.cloud_training.stop)
        stop_button.pack(side="left", padx=6)
        force_button = ttk.Button(controls, text="立即停止", command=lambda: self.cloud_training.stop(force=True))
        force_button.pack(side="left")
        status = tk.StringVar()
        ttk.Label(body, textvariable=status, wraplength=650).pack(anchor="w", pady=8)
        log = tk.Text(body, height=9, wrap="word", state="disabled")
        log.pack(fill="both", expand=True)

        def refresh():
            if not window.winfo_exists():
                return
            snapshot = self.cloud_training.snapshot()
            engine.set("训练引擎：" + (snapshot["engine"] or "尚未安装或选择"))
            status.set(snapshot["message"] + f"  本次已上传：{snapshot['uploaded']} 局")
            active = snapshot["phase"] in ("starting", "running", "stopping")
            start_button.configure(state="disabled" if active or snapshot["phase"] == "installing" else "normal")
            stop_button.configure(state="normal" if active and snapshot["phase"] != "stopping" else "disabled")
            force_button.configure(state="normal" if active else "disabled")
            content = "\n".join(snapshot["logs"])
            if log.get("1.0", "end-1c") != content:
                log.configure(state="normal")
                log.delete("1.0", "end")
                log.insert("1.0", content)
                log.see("end")
                log.configure(state="disabled")
            window.after(600, refresh)

        refresh()

    def close(self):
        self.save()
        self.cancel()
        self.root.after_cancel(self.poll_id)
        if self.fit_job is not None:
            self.root.after_cancel(self.fit_job)
        self.jobs.put(None)
        self.cloud_training.close()
        self.engines.stop()
        self.thread.join(timeout=3)
        self.root.destroy()

    def show_mistake_book(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("个人错题本")
        dialog.geometry("680x520")
        dialog.transient(self.root)
        dialog.grab_set()

        top_frame = tk.Frame(dialog, padx=15, pady=10)
        top_frame.pack(fill="x")
        summary = self.mistake_summary()
        summary_text = f"总错题: {summary['total']} | 未掌握: {summary['unmastered']} | 复习中: {summary['reviewing']} | 已掌握: {summary['mastered']}"
        tk.Label(top_frame, text=summary_text, font=("Microsoft YaHei UI", -14, "bold")).pack(side="left")

        auto_var = tk.BooleanVar(value=summary["autoCollect"])
        def toggle_auto():
            self.set_auto_collect_mistakes(auto_var.get())
        ttk.Checkbutton(top_frame, text="自动收录错题", variable=auto_var, command=toggle_auto).pack(side="right")

        list_frame = tk.Frame(dialog, padx=15, pady=5)
        list_frame.pack(fill="both", expand=True)

        columns = ("id", "title", "game", "status", "streak", "updatedAt")
        tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=14)
        tree.heading("id", text="编号ID")
        tree.heading("title", text="对局/标题")
        tree.heading("game", text="棋种")
        tree.heading("status", text="掌握状态")
        tree.heading("streak", text="连续正确")
        tree.heading("updatedAt", text="更新时间")

        tree.column("id", width=120, anchor="w")
        tree.column("title", width=180, anchor="w")
        tree.column("game", width=70, anchor="center")
        tree.column("status", width=80, anchor="center")
        tree.column("streak", width=70, anchor="center")
        tree.column("updatedAt", width=110, anchor="center")

        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="ns")

        def refresh_tree():
            for row in tree.get_children():
                tree.delete(row)
            items = self.list_mistakes()
            for it in items:
                dt_str = datetime.fromtimestamp(it["updatedAt"]).strftime("%Y-%m-%d %H:%M") if it.get("updatedAt") else ""
                game_label = GAME_LABELS.get(it["game"], it["game"])
                status_map = {"unmastered": "未掌握", "reviewing": "复习中", "mastered": "已掌握"}
                status_str = status_map.get(it["status"], it["status"])
                tree.insert("", "end", values=(it["id"], it.get("sourceTitle") or "无标题", game_label, status_str, f"{it.get('streak', 0)}/2", dt_str), tags=(it["id"],))

        refresh_tree()

        btn_frame = tk.Frame(dialog, padx=15, pady=10)
        btn_frame.pack(fill="x")

        def on_redo():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("提示", "请先选择一道错题", parent=dialog)
                return
            item_values = tree.item(sel[0], "values")
            mistake_id = item_values[0]
            try:
                self.start_mistake(mistake_id)
                dialog.destroy()
            except Exception as exc:
                messagebox.showerror("错误", str(exc), parent=dialog)

        def on_delete():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("提示", "请先选择一道错题", parent=dialog)
                return
            item_values = tree.item(sel[0], "values")
            mistake_id = item_values[0]
            if messagebox.askyesno("确认删除", f"确定删除错题 {mistake_id} 吗？", parent=dialog):
                self.delete_mistake(mistake_id)
                refresh_tree()

        ttk.Button(btn_frame, text="重做错题", command=on_redo, style="Accent.TButton").pack(side="left", padx=5)
        ttk.Button(btn_frame, text="删除错题", command=on_delete).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="关闭", command=dialog.destroy).pack(side="right", padx=5)

    def show_puzzle_bank(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("残局练习题库")
        dialog.geometry("720x520")
        dialog.transient(self.root)
        dialog.grab_set()

        top_frame = tk.Frame(dialog, padx=15, pady=10)
        top_frame.pack(fill="x")
        summary = self.puzzle_summary()
        summary_text = f"题库总数: {summary['total']} | 已解答: {summary['solved']} | 尝试中: {summary['attempted']}"
        tk.Label(top_frame, text=summary_text, font=("Microsoft YaHei UI", -14, "bold")).pack(side="left")

        list_frame = tk.Frame(dialog, padx=15, pady=5)
        list_frame.pack(fill="both", expand=True)

        columns = ("id", "title", "game", "category", "difficulty", "status")
        tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=14)
        tree.heading("id", text="编号")
        tree.heading("title", text="题目")
        tree.heading("game", text="棋种")
        tree.heading("category", text="分类")
        tree.heading("difficulty", text="难度")
        tree.heading("status", text="状态")

        tree.column("id", width=110, anchor="w")
        tree.column("title", width=170, anchor="w")
        tree.column("game", width=95, anchor="center")
        tree.column("category", width=100, anchor="center")
        tree.column("difficulty", width=70, anchor="center")
        tree.column("status", width=80, anchor="center")

        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="ns")

        diff_map = {"beginner": "入门", "intermediate": "进阶", "advanced": "挑战"}
        status_map = {"unsolved": "未做", "attempted": "尝试中", "solved": "已解"}
        for it in self.list_puzzles():
            game_label = f"{RECORD_GAMES.get(it['game'], it['game'])} {it['size']}路"
            diff_str = diff_map.get(it.get("difficulty", ""), it.get("difficulty", ""))
            status_str = status_map.get(it.get("status", "unsolved"), it.get("status", ""))
            tree.insert("", "end", values=(it["id"], it["title"], game_label, it.get("category", ""), diff_str, status_str))

        btn_frame = tk.Frame(dialog, padx=15, pady=10)
        btn_frame.pack(fill="x")

        def on_start(_event=None):
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("提示", "请先选择一道残局", parent=dialog)
                return
            puzzle_id = tree.item(sel[0], "values")[0]
            try:
                self.start_puzzle(puzzle_id)
                dialog.destroy()
            except Exception as exc:
                messagebox.showerror("错误", str(exc), parent=dialog)

        tree.bind("<Double-1>", on_start)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        ttk.Button(btn_frame, text="开始练习", command=on_start, style="Accent.TButton").pack(side="left", padx=5)
        ttk.Button(btn_frame, text="关闭", command=dialog.destroy).pack(side="right", padx=5)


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
