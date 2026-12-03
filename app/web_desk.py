"""无原生控件的 Web 状态适配器；规则、引擎和存档由 Desk 复用。"""
import threading

from desk import Desk, HUMAN, PASS, RESUME, TRIAL, label, replay


_GAME_NAMES = {"go19": "围棋", "go9": "围棋（9路）", "gomoku": "五子棋"}


class WebDesk(Desk):
    def __init__(self, root, on_change=lambda: None):
        self.on_change = on_change
        self.main_thread = threading.get_ident()
        self.view = "play"
        self.lesson_index = None
        self.branch_options = []
        root.withdraw()
        super().__init__(root)

    def layout(self):
        pass

    def set_opponent_choices(self, options):
        self.opponent_options = list(options)

    def show_setup(self):
        self.view = "play"

    def show_review(self):
        self.view = "review"

    def clear_lessons(self):
        self.cards, self.lesson_index = [], None

    def present_lessons(self):
        self.lesson_index = None

    def present_branch(self):
        self.branch_options = list(range(len(self.record["branches"])))

    def update_hint_button(self):
        return

    def display_notes(self, *_):
        return

    def draw(self):
        return

    def show_error(self, title, message):
        self.status.set(message)

    def show_info(self, title, message):
        self.status.set(message)

    def update_board(self):
        moves = self.history()
        self.state = replay(self.record["game"], moves, self.record["size"])[-1]
        s = self.state
        if s.result is not None:
            self.status.set("和棋" if s.result == 0 else ("黑" if s.result == 1 else "白") + "方连五获胜")
        elif s.game == "go" and s.passes == 2 and self.mode == "play":
            self.show_score()
        else:
            self.status.set("轮到" + ("黑" if s.turn == 1 else "白") + "方落子")

    def _sync(self):
        self.on_change()

    def poll(self):
        before = self.active
        had_results = not self.results.empty()
        super().poll()
        if before != self.active or had_results:
            self._sync()

    @staticmethod
    def _args(args, required=(), optional=()):
        if not isinstance(args, dict) or any(type(k) is not str for k in args):
            raise ValueError("args 必须是对象")
        allowed = set(required) | set(optional)
        if set(args) - allowed or set(required) - set(args):
            raise ValueError("动作参数字段无效")

    @staticmethod
    def _index(value, length, field):
        if type(value) is not int or not 0 <= value < length:
            raise ValueError(f"{field} 索引无效")
        return value

    def dispatch(self, action, args):
        if threading.get_ident() != self.main_thread:
            raise RuntimeError("dispatch 必须在 Tk 主线程调用")
        if type(action) is not str:
            raise ValueError("action 必须是字符串")
        if action == "newGame":
            self._args(args, ("game", "side", "opponent"))
            game, side, opponent = args["game"], args["side"], args["opponent"]
            if (type(game) is not str or game not in _GAME_NAMES
                    or type(side) is not str or side not in ("执黑", "执白")
                    or type(opponent) is not str):
                raise ValueError("棋种或执子字段无效")
            canonical = {"go19": "go", "go9": "go", "gomoku": "gomoku"}[game]
            available = self.choices_for(canonical, include_saved=False)
            if opponent not in available:
                raise ValueError("陪练对手无效或模型不可用")
            self.game_var.set(_GAME_NAMES[game])
            self.side.set(side)
            self.opponent.set(opponent)
            self.new_game()
        elif action == "openRecord":
            self._args(args)
            self.open_game()
        elif action == "importModels":
            self._args(args)
            self.import_models()
        elif action == "place":
            self._args(args, ("point",))
            p = args["point"]
            if type(p) is not int or not 0 <= p < self.state.size ** 2:
                raise ValueError("落子坐标无效")
            self.place(p)
        elif action in ("pass", "score", "resume", "previous", "next", "play", "review", "analyze", "hint", "restart", "compare"):
            self._args(args)
            if action == "score" and not (self.state.game == "go" and self.state.passes == 2
                                           and self.mode == "play" and not self.record["scored"]):
                raise ValueError("当前局面不可确认数子")
            if action == "resume" and not (self.state.game == "go" and self.state.passes == 2
                                            and self.mode == "play"):
                raise ValueError("当前局面不可恢复对弈")
            if action == "pass" and not (self.state.game == "go" and not self.state.ended
                                          and self.mode != "review"):
                raise ValueError("当前局面不可停着")
            if action == "restart" and (self.state.ended or self.mode == "branch"):
                raise ValueError("当前局面不可创建重下分支")
            if action == "previous" and self.cursor <= 0 and self.mode != "branch":
                raise ValueError("已在棋谱开头")
            if action == "next" and self.cursor >= len(self.record["moves"]) and self.mode != "branch":
                raise ValueError("已在棋谱末尾")
            {
                "pass": lambda: self.place(PASS), "score": self.confirm_score,
                "resume": self.resume_go, "previous": lambda: self.navigate(-1),
                "next": lambda: self.navigate(1), "play": self.original,
                "review": self.enter_review, "analyze": self.review, "hint": self.hint,
                "restart": self.retry, "compare": self.compare,
            }[action]()
        elif action == "lesson":
            self._args(args, ("index",))
            index = self._index(args["index"], len(self.cards), "lesson")
            self.select_lesson(index)
        elif action == "branch":
            self._args(args, ("index",))
            index = self._index(args["index"], len(self.record["branches"]), "branch")
            self.cancel()
            self.mode, self.branch = "branch", index
            self.card, self.stage = None, 0
            self.notes.set("")
            self.update_board()
        else:
            raise ValueError("未知动作")
        self._sync()

    def choices_for(self, game, include_saved=True):
        # choices() also normalizes the current selection and drives the Tk widget,
        # so derive a candidate list from the same source without fake controls.
        from engines import CHECKPOINTS, LEVELS
        options = ["KataGo"] if game == "go" else []
        if game == "gomoku":
            if (self.engines.folder / "manifest.json").is_file():
                options.extend(LEVELS)
            if (self.engines.checkpoints / "manifest.json").is_file():
                options.extend(CHECKPOINTS)
        options.append(HUMAN)
        if game == "gomoku" and self.trial_path.is_file():
            options.append(TRIAL)
        if (include_saved and self.record and self.record["game"] == game
                and self.record["opponent"] not in options):
            options.append(self.record["opponent"])
        return options

    def enter_review(self):
        self.show_review()
        self.mode, self.cursor = "review", len(self.record["moves"])
        self.card, self.stage, self.lesson_index = None, 0, None
        self.notes.set("")
        self.update_board()

    def select_lesson(self, index):
        self._index(index, len(self.cards), "lesson")
        super().select_lesson(index)
        self.lesson_index = index

    def navigate(self, delta):
        self.lesson_index = None
        super().navigate(delta)

    def original(self):
        self.lesson_index = None
        super().original()

    def retry(self):
        self.lesson_index = None
        super().retry()

    def snapshot(self):
        s = self.state
        moves = self.history()
        counted = [p for p in moves if p != RESUME]
        original = [p for p in self.record["moves"] if p != RESUME]
        last = counted[-1] if counted else None
        scoring = s.game == "go" and s.passes == 2 and self.mode == "play"
        step = self.stage if self.card else 0
        hint_disabled = self.active or step == 3 or (step == 0 and s.ended)
        game = "gomoku" if s.game == "gomoku" else ("go19" if s.size == 19 else "go9")
        marks = set(s.winning)
        if self.card and self.stage >= 2:
            marks.update(self.card.region)
        return {
            "game": game, "size": s.size, "board": list(s.board), "mode": self.mode,
            "turn": s.turn, "ended": s.ended, "moves": len(counted), "total": len(original),
            "last": last, "lastLabel": "" if last is None else label(last, s.size),
            "status": self.status.get(), "notes": self.notes.get(), "marks": sorted(marks),
            "dead": list(self.record["dead"] if scoring else []),
            "opponent": self.record["opponent"], "side": "执黑" if self.record["player"] == 1 else "执白",
            "opponents": {"go19": self.choices_for("go"), "go9": self.choices_for("go"), "gomoku": self.choices_for("gomoku")},
            "canPrevious": (self.cursor > 0 if self.mode != "branch" else self.record["branches"][self.branch]["ply"] > 0),
            "canNext": (self.cursor < len(self.record["moves"]) if self.mode != "branch"
                        else self.record["branches"][self.branch]["ply"] < len(self.record["moves"])),
            "hintLabel": ("获取提示", "标出区域", "查看变化", "已显示变化")[step],
            "hintDisabled": hint_disabled, "canAnalyze": bool(self.record["moves"]) and not self.active,
            "canPass": s.game == "go" and not s.ended and self.mode != "review",
            "canScore": scoring and not self.record["scored"], "canResume": scoring,
            "busy": self.active,
            "lessons": [{"index": i, "ply": card.ply + 1,
                         "position": label(self.record["moves"][card.ply], s.size)}
                        for i, card in enumerate(self.cards)],
            "selectedLesson": (self.lesson_index if self.card and self.mode == "review"
                               and self.cursor == self.card.ply else None),
            "branches": [{"index": i, "ply": b["ply"] + 1} for i, b in enumerate(self.record["branches"])],
            "activeBranch": self.branch if self.mode == "branch" else None,
        }

    web_snapshot = snapshot
