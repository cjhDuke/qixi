"""无原生控件的 Web 状态适配器；规则、引擎和存档由 Desk 复用。"""
import threading
import tkinter as tk
from copy import deepcopy

from desk import (Desk, FOLLOW_OPPONENT, GAMES, MODEL_ANALYSIS_DEFAULTS, MODEL_DEBUG_DEFAULTS,
                  MODEL_WEIGHT_DEFAULTS, PASS, RESUME, label, replay)
from model_labels import katago_weight_name, trained_model_name
from rules import forbidden_mode, normalize_forbidden, replay_from
from engines import GOMOKU_CUSTOM_PREFIX
from game_library import is_record_id, is_record_revision
from mistakes import is_mistake_id
from puzzles import is_puzzle_id, puzzle_threat_marks


_GAME_NAMES = {"go19": "围棋", "go9": "围棋（9路）",
               "gomoku": "五子棋（9路）", "gomoku15": "五子棋"}


class WebDesk(Desk):
    def __init__(self, root, on_change=lambda: None, *, training=None, remote_sessions=None):
        self.training = training
        self.remote_sessions = remote_sessions
        self.remote_compute = dict.fromkeys(("play", "training", "contribution"), None)
        self.on_change = on_change
        self.main_thread = threading.get_ident()
        self.view = "play"
        self.branch_options = []
        self._last_analysis_shortcut = None
        self._cloud_state = None
        root.withdraw()
        super().__init__(root)
        if not hasattr(self, "review_curve"):
            self.review_curve = []

    def layout(self):
        pass

    def _with_temp_owner(self, callback):
        owner = tk.Toplevel(self.root)
        try:
            owner.overrideredirect(True)
            owner.geometry("1x1+0+0")
            owner.attributes("-alpha", 0.0)
            owner.attributes("-topmost", True)
            owner.deiconify()
            owner.update_idletasks()
            owner.update()
            return callback(owner)
        finally:
            try:
                owner.attributes("-topmost", False)
            finally:
                owner.destroy()

    def select_record_file(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_record_file(parent=owner))

    def select_sgf_save_file(self):
        return self._with_dialog_owner(lambda owner: super(WebDesk, self).select_sgf_save_file(parent=owner))

    def select_model_weight_file(self, game, *, parent=None):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_model_weight_file(game, parent=owner))

    def select_sgf_open_file(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_sgf_open_file(parent=owner))

    def select_sgf_save_file(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_sgf_save_file(parent=owner))

    def select_puzzles_open_file(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_puzzles_open_file(parent=owner))

    def select_puzzles_save_file(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_puzzles_save_file(parent=owner))

    def select_models_folder(self):
        return self._with_temp_owner(lambda owner: super(WebDesk, self).select_models_folder(parent=owner))

    def set_opponent_choices(self, options):
        self.opponent_options = list(options)

    def show_setup(self):
        self.view = "play"

    def show_review(self):
        self.view = "review"
        if getattr(self, "mode", None) == "practice":
            self.view = "practice"

    def clear_lessons(self):
        self.review_curve = []
        self.review_candidates = {}
        self._policy_cache = (None, [])

    def present_lessons(self):
        pass

    def present_selected_lesson(self, index):
        pass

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

    def place(self, point):
        if self.mode == "review":
            self.place_review_trial(point)
        else:
            super().place(point)

    def update_board(self):
        if self.mode != "review":
            self.continuous = False
            self.continuous_scheduled = False
        if self.mode == "practice" and getattr(self, "practice", None) and getattr(self.practice, "puzzle_id", None):
            seq = (list(self.practice.reference[:self.practice.reference_steps])
                   if self.practice.puzzle_solution_mode else list(self.practice.puzzle_moves))
            self.state = replay_from(self.practice.start, seq)[-1]
            if self.practice.puzzle_status == "solved":
                self.status.set("本题通过")
            elif self.practice.puzzle_solution_mode:
                self.status.set(f"正解演示 · {self.practice.reference_steps} / {len(self.practice.reference)} 手")
            elif self.practice.puzzle_status == "failed":
                self.status.set("偏离正解")
            else:
                self.status.set("轮到" + ("黑" if self.state.turn == 1 else "白") + "方落子")
            return
        moves = self.history()
        forbidden = forbidden_mode(self.record.get("rules", ""))
        self.state = replay(self.record["game"], moves, self.record["size"], forbidden=forbidden)[-1]
        s = self.state
        if s.result is not None:
            self.status.set("和棋" if s.result == 0 else ("黑" if s.result == 1 else "白") + "方连五获胜")
        elif self.mode == "branch" and s.game == "go" and s.passes == 2:
            self.status.set("双方停着，分支对局结束。")
        elif (s.game == "go" and s.passes == 2 and self.mode == "play") or self.at_final_score():
            self.show_score()
        else:
            self.status.set("轮到" + ("黑" if s.turn == 1 else "白") + "方落子")
        self.maybe_continuous_variation()

    def _sync(self):
        self.on_change()

    def poll(self):
        before = self.active
        revision = getattr(self, "progress_revision", 0)
        had_results = not self.results.empty()
        super().poll()
        last = self._last_analysis_shortcut
        engine_exited = (last and last["game"] in ("go", "gomoku") and last["state"] == "ready"
                         and not self.analysis_model_ready(last["game"]))
        cloud = self.cloud_training.snapshot()
        cloud_changed = cloud != self._cloud_state
        self._cloud_state = cloud
        progress_changed = getattr(self, "progress_revision", 0) != revision
        if before != self.active or had_results or progress_changed or engine_exited or cloud_changed:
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

    def _import_training_weight(self, run_id, index=None):
        from training_evaluation import trained_checkpoint

        def failure(message):
            return {"trainingWeight": None, "trainingWeightError": message}

        if self.training is None:
            return failure("训练报告未就绪，请重新打开棋习。")
        if self.active:
            return failure("请等当前对局或分析结束后再导入。")
        if self.engines.remote is not None and getattr(self.engines.remote, "kind", "") != "password":
            return failure("当前对弈使用不支持上传权重的 SSH 别名远程；请先在「远程算力」中将对局改为本机，再导入本机训练权重。")
        try:
            report, checkpoint = trained_checkpoint(self.training, run_id, index)
        except ValueError as error:
            return failure(str(error))
        except OSError:
            return failure("找不到该训练结果的本机权重文件。")
        try:
            opponent = self.engines.import_weight("gomoku", checkpoint)
        except Exception:
            # Torch and the filesystem can attach internal paths to errors. Do
            # not publish those paths (or any untrusted content) to the UI.
            return failure("训练权重无法加载或复制，请检查文件是否完好、输出目录能否写入。")
        number = index or report.get("checkpointRound", report.get("completedRounds"))
        metrics = report.get("metrics") if isinstance(report.get("metrics"), list) else []
        metric = metrics[number - 1] if type(number) is int and 1 <= number <= len(metrics) else {}
        rating = metric.get("rating", metric.get("elo")) if isinstance(metric, dict) else None
        self.engines.save_custom_model_label(
            "gomoku", opponent, trained_model_name(report.get("finishedAt"), rating, number))
        return {"trainingWeight": opponent}

    def dispatch(self, action, args):
        if threading.get_ident() != self.main_thread:
            raise RuntimeError("dispatch 必须在 Tk 主线程调用")
        if type(action) is not str:
            raise ValueError("action 必须是字符串")
        if action == "newGame":
            self._args(args, ("game", "side", "opponent"),
                       ("forbidden", "undoLimit", "followChosen"))
            game, side, opponent = args["game"], args["side"], args["opponent"]
            forbidden = normalize_forbidden(args.get("forbidden", "off"))
            undo_limit = args.get("undoLimit", 3)
            follow = args.get("followChosen", False)
            if type(undo_limit) is not int or undo_limit not in (0, 3, 5):
                raise ValueError("悔棋次数设置无效")
            if (type(game) is not str or game not in _GAME_NAMES
                    or type(side) is not str or side not in ("执黑", "执白")
                    or type(opponent) is not str or type(follow) is not bool):
                raise ValueError("棋种或执子字段无效")
            canonical = GAMES[_GAME_NAMES[game]][0]
            available = self.opponent_choices(canonical)
            if opponent not in available:
                raise ValueError("陪练对手无效或模型不可用")
            if follow and (canonical != "gomoku" or not opponent.startswith(GOMOKU_CUSTOM_PREFIX)
                           or self.engines.remote is not None):
                raise ValueError("所选训练权重只能用于本机五子棋新对局")
            old_game, old_side, old_opponent = self.game_var.get(), self.side.get(), self.opponent.get()
            old_record, old_weights = self.record, self.model_debug_weights
            self.game_var.set(_GAME_NAMES[game])
            self.side.set(side)
            self.opponent.set(opponent)
            if hasattr(self, "forbidden_var"):
                self.forbidden_var.set(forbidden if canonical == "gomoku" else "off")
            if hasattr(self, "undo_limit_var"):
                self.undo_limit_var.set(undo_limit)
            if follow:
                # Change the override without touching the previous position or
                # launching an AI action on it. new_game saves the prior record.
                self.model_debug_weights = {**old_weights, "gomoku": FOLLOW_OPPONENT}
            try:
                self.new_game()
            except Exception:
                if self.record is old_record:
                    self.model_debug_weights = old_weights
                    self.game_var.set(old_game)
                    self.side.set(old_side)
                    self.opponent.set(old_opponent)
                raise
        elif action == "uploadTrainingWeight":
            self._args(args)
            source = self.select_model_weight_file("gomoku")
            if not source:
                return {"uploadedRun": None}
            try:
                return {"uploadedRun": self.training.upload(source)}
            except Exception:
                return {"uploadError": "无法导入，请选择完整的棋习 9 路五子棋 .pt 权重（不超过 32 MB），并检查写入权限。"}
        elif action == "importTrainingWeight":
            self._args(args, ("runId",), ("round",))
            return self._import_training_weight(args["runId"], args.get("round"))
        elif action == "setModelDebug":
            self._args(args, ("settings",), ("weights", "analysis"))
            if "weights" in args and args["weights"] is None:
                raise ValueError("模型权重选择不完整")
            if "analysis" in args and args["analysis"] is None:
                raise ValueError("模型分析开关不完整")
            self.set_model_debug_settings(args["settings"], args.get("weights"), args.get("analysis"))
        elif action == "importModelWeight":
            self._args(args, ("game",))
            if type(args["game"]) is not str or args["game"] not in MODEL_WEIGHT_DEFAULTS:
                raise ValueError("棋种无效")
            self.import_model_weight(args["game"])
        elif action == "toggleModelAnalysis":
            self._args(args)
            self.toggle_model_analysis()
        elif action == "openRecord":
            self._args(args, (), ("review",))
            review = args.get("review", False)
            if type(review) is not bool:
                raise ValueError("复盘选项无效")
            opened, error = self.open_game(review_only=review)
            return {"recordOpened": opened, "recordOpenError": error}
        elif action == "importSgf":
            self._args(args)
            opened, error = self.import_sgf()
            return {"recordOpened": opened, "recordOpenError": error}
        elif action == "exportSgf":
            self._args(args)
            exported, error = self.export_sgf()
            return {"sgfExported": exported, "sgfExportError": error}
        elif action == "listRecords":
            self._args(args)
            return {"recordLibrary": self.list_records()}
        elif action in ("renameRecord", "deleteRecord"):
            fields = ("id", "revision", "title") if action == "renameRecord" else ("id", "revision")
            self._args(args, fields)
            if not is_record_id(args["id"]) or not is_record_revision(args["revision"]):
                raise ValueError("棋谱编号或版本无效")
            if action == "renameRecord":
                error = self.rename_saved_record(args["id"], args["revision"], args["title"])
            else:
                error = self.delete_saved_record(args["id"], args["revision"])
            return {"recordManageError": error, "recordLibrary": self.list_records()}
        elif action == "refreshRecentRecords":
            self._args(args)
            self.refresh_recent_records()
        elif action == "openRecentRecord":
            self._args(args, ("id",), ("review",))
            if not is_record_id(args["id"]):
                raise ValueError("棋谱编号无效")
            review = args.get("review", False)
            if type(review) is not bool:
                raise ValueError("复盘选项无效")
            self.open_recent_record(args["id"], review_only=review)
        elif action == "importModels":
            self._args(args)
            self.import_models()
        elif action == "setRemoteCompute":
            self._args(args, ("play", "training", "contribution"))
            if any(value != "" for value in args.values()):
                raise ValueError("请从远程算力窗口连接 AutoDL 镜像。")
            targets = dict.fromkeys(args)
            if args["play"] != getattr(self.remote_compute["play"], "alias", ""):
                if self.active:
                    raise ValueError("请等本次 AI 任务结束，再切换对局算力。")
                self.engines.set_remote(targets["play"])
                self.refresh_recent_records(clear_error=False)
            if self.training is not None:
                self.training.set_remote(targets["training"])
            self.remote_compute = targets
        elif action == "setRemotePasswordCompute":
            self._args(args, ("sessionId", "roles"))
            roles = args["roles"]
            if (not isinstance(roles, dict) or set(roles) != {"play", "training", "contribution"}
                    or any(type(value) is not bool for value in roles.values()) or not any(roles.values())):
                raise ValueError("请选择至少一个需要远程算力的任务。")
            if self.remote_sessions is None:
                raise ValueError("远程连接不可用，请重新连接。")
            target = self.remote_sessions.get(args["sessionId"])
            checks = getattr(target, "checks", None)
            if checks is not None:
                status = getattr(target, "capabilities", None) or {}
                if (checks["analysis"] != roles["play"] or checks["gomoku"] != roles["play"]
                        or checks["training"] != roles["training"]
                        or checks["contribution"] != roles["contribution"]
                        or status.get("checked") != checks
                        or any(enabled and status.get(key) is not True for key, enabled in checks.items())):
                    raise ValueError("所选任务尚未全部通过检查，请重新检查或调整选择。")
            if roles["play"] and self.active:
                raise ValueError("请等本次 AI 任务结束，再切换对局算力。")
            targets = dict(self.remote_compute)
            for role, enabled in roles.items():
                if enabled:
                    targets[role] = target
            if roles["play"]:
                self.engines.set_remote(target)
                self.refresh_recent_records(clear_error=False)
            if self.training is not None:
                self.training.set_remote(targets["training"])
            self.remote_compute = targets
            self.remote_sessions.discard(args["sessionId"])
        elif action == "installCloudEngine":
            self._args(args)
            self.cloud_training.install()
        elif action == "selectCloudEngine":
            self._args(args)
            owner = tk.Toplevel(self.root)
            try:
                owner.overrideredirect(True)
                owner.geometry("1x1+0+0")
                owner.attributes("-alpha", 0.0)
                owner.attributes("-topmost", True)
                owner.deiconify()
                owner.update_idletasks()
                owner.update()
                from tkinter import filedialog
                selected = filedialog.askopenfilename(parent=owner, title="选择官方 KataGo 训练引擎", filetypes=[("KataGo", "*.exe")])
                if selected:
                    self.cloud_training.select_engine(selected)
            finally:
                try:
                    owner.attributes("-topmost", False)
                finally:
                    owner.destroy()
        elif action == "startCloudTraining":
            self._args(args, ("username", "password", "games"), ("backend", "device"))
            self.cloud_training.start(args["username"], args["password"], args["games"],
                                      "cuda" if self.remote_compute["contribution"] else args.get("backend", "opencl"),
                                      args.get("device"),
                                      remote=self.remote_compute["contribution"])
        elif action in ("stopCloudTraining", "forceStopCloudTraining"):
            self._args(args)
            self.cloud_training.stop(force=action == "forceStopCloudTraining")
        elif action == "undo":
            self._args(args)
            self.undo_move()
        elif action == "listMistakes":
            self._args(args)
            return {"mistakes": self.list_mistakes(), "mistakeSummary": self.mistake_summary()}
        elif action == "setAutoCollectMistakes":
            self._args(args, ("enabled",))
            enabled = args["enabled"]
            if type(enabled) is not bool:
                raise ValueError("enabled 必须是布尔值")
            self.set_auto_collect_mistakes(enabled)
            return {"mistakeSummary": self.mistake_summary()}
        elif action == "addLessonMistake":
            self._args(args, ("index",))
            index = args["index"]
            cards = getattr(self, "cards", [])
            idx = self._index(index, len(cards), "lesson")
            created, message = self.collect_lesson_mistake(idx)
            return {"mistakeAdded": created, "mistakeMessage": message}
        elif action == "addCurrentMistake":
            self._args(args)
            created, message = self.collect_current_mistake()
            return {"mistakeAdded": created, "mistakeMessage": message}
        elif action == "addPuzzleMistake":
            self._args(args)
            if not (self.mode == "practice" and self.practice and getattr(self.practice, "puzzle_id", None)):
                raise ValueError("当前未进入残局练习")
            created, message = self.collect_puzzle_mistake()
            return {"mistakeAdded": created, "mistakeMessage": message, "mistakeSummary": self.mistake_summary()}
        elif action == "startMistake":
            self._args(args, ("id",))
            m_id = args["id"]
            if not is_mistake_id(m_id):
                raise ValueError("错题编号无效")
            self.start_mistake(m_id)
        elif action == "deleteMistake":
            self._args(args, ("id",))
            m_id = args["id"]
            if not is_mistake_id(m_id):
                raise ValueError("错题编号无效")
            if not self.delete_mistake(m_id):
                raise ValueError("错题不存在")
            return {"mistakes": self.list_mistakes(), "mistakeSummary": self.mistake_summary()}
        elif action == "resetMistake":
            self._args(args, ("id",))
            m_id = args["id"]
            if not is_mistake_id(m_id):
                raise ValueError("错题编号无效")
            if self.reset_mistake(m_id) is None:
                raise ValueError("错题不存在")
            return {"mistakes": self.list_mistakes(), "mistakeSummary": self.mistake_summary()}
        elif action == "listPuzzles":
            self._args(args)
            return {"puzzles": self.list_puzzles(), "puzzleSummary": self.puzzle_summary()}
        elif action == "importPuzzles":
            self._args(args, (), ("path",))
            if "path" in args:
                path = args["path"]
                if type(path) is not str or not path.strip():
                    raise ValueError("导入路径无效")
                res = self.import_puzzles_from_path(path)
            else:
                res = self.import_puzzles_dialog()
                if res is None:
                    return {"cancelled": True}
            return {
                "cancelled": False,
                "imported": res["imported"],
                "skipped": res["skipped"],
                "puzzles": self.list_puzzles(),
                "puzzleSummary": self.puzzle_summary(),
            }
        elif action == "exportPuzzles":
            self._args(args, (), ("customOnly", "path"))
            custom_only = args.get("customOnly", False)
            if type(custom_only) is not bool:
                raise ValueError("customOnly 必须是布尔值")
            if "path" in args:
                path = args["path"]
                if type(path) is not str or not path.strip():
                    raise ValueError("导出路径无效")
                count = self.export_puzzles_to_path(path, custom_only=custom_only)
                return {"cancelled": False, "count": count, "path": str(path)}
            res = self.export_puzzles_dialog(custom_only=custom_only)
            if res is None:
                return {"cancelled": True}
            return {"cancelled": False, "count": res["count"], "path": res["path"]}
        elif action == "deleteCustomPuzzle":
            self._args(args, ("id",))
            p_id = args["id"]
            if not is_puzzle_id(p_id):
                raise ValueError("残局编号无效")
            if not self.delete_custom_puzzle(p_id):
                raise ValueError("内置题不可删除或题目不存在")
            return {"puzzles": self.list_puzzles(), "puzzleSummary": self.puzzle_summary()}
        elif action == "startPuzzle":
            self._args(args, ("id",))
            p_id = args["id"]
            if not is_puzzle_id(p_id):
                raise ValueError("残局编号无效")
            self.start_puzzle(p_id)
        elif action in ("puzzleHint", "puzzleSolution", "puzzleNext"):
            self._args(args)
            if not (self.mode == "practice" and self.practice and getattr(self.practice, "puzzle_id", None)):
                raise ValueError("当前未进入残局练习")
            if action == "puzzleHint":
                self.puzzle_hint()
            elif action == "puzzleSolution":
                self.puzzle_solution()
            else:
                if not getattr(self.practice, "puzzle_next_id", None):
                    raise ValueError("当前没有下一题")
                self.puzzle_next()
        elif action == "place":
            self._args(args, ("point",))
            p = args["point"]
            if type(p) is not int or not 0 <= p < self.state.size ** 2:
                raise ValueError("落子坐标无效")
            self.place(p)
        elif action in ("pass", "score", "resume", "previous", "next", "play", "review", "analyze", "hint", "restart", "compare"):
            self._args(args)
            if self.mode == "practice":
                if action in ("previous", "next", "analyze", "hint", "restart"):
                    raise ValueError("练习中不可使用普通复盘操作")
                if action == "compare" and not self.practice_controls()["canCompare"]:
                    raise ValueError("请先完成试走")
            if action == "score" and not (self.state.game == "go" and self.state.passes == 2
                                           and self.mode == "play" and not self.record["scored"]):
                raise ValueError("当前局面不可确认数子")
            if action == "resume" and not (self.state.game == "go" and self.state.passes == 2
                                            and self.mode == "play"):
                raise ValueError("当前局面不可恢复对弈")
            if action == "pass" and not self.can_pass():
                raise ValueError("当前局面不可停着")
            if action == "restart" and (self.state.ended or self.mode == "branch"):
                raise ValueError("当前局面不可创建重下分支")
            if action == "previous" and self.cursor <= 0 and self.mode != "branch" and not self.review_trial:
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
        elif action in ("practiceStep", "practiceReset", "practiceExit", "practiceSave", "practiceLine"):
            self._args(args, ("line",) if action == "practiceLine" else ())
            controls = self.practice_controls()
            if controls is None:
                raise ValueError("当前未进入关键手练习")
            if action == "practiceLine":
                if args["line"] not in ("trial", "actual", "reference") or not controls["canCompare"]:
                    raise ValueError("当前不可切换练习变化")
                self.show_practice_line(args["line"])
            else:
                capabilities = {"practiceStep": "canStep", "practiceSave": "canSave"}
                if action in capabilities and not controls[capabilities[action]]:
                    raise ValueError("当前不可执行该练习操作")
                {
                    "practiceStep": self.practice_step, "practiceReset": self.practice_reset,
                    "practiceExit": self.practice_exit, "practiceSave": self.practice_save,
                }[action]()
        elif action in ("undoReviewTrial", "resetReviewTrial"):
            self._args(args)
            if action == "undoReviewTrial":
                self.undo_review_trial()
            else:
                self.reset_review_trial()
        elif action == "analyzeVariations":
            self._args(args)
            self.analyze_variations()
        elif action == "setContinuousAnalysis":
            self._args(args, ("enabled",))
            self.set_continuous_analysis(args["enabled"])
        elif action == "setVariationCount":
            self._args(args, ("count",))
            if self.mode != "review":
                raise ValueError("当前不在复盘模式")
            self.set_variation_count(args["count"])
        elif action == "selectVariation":
            self._args(args, ("index",), ("point",))
            if self.mode != "review":
                raise ValueError("当前不在复盘模式")
            index = args["index"]
            if "point" in args:
                if type(args["point"]) is not int or type(index) is not int:
                    raise ValueError("推荐变化坐标无效")
                options = self.variation_snapshot()["options"]
                index = next((i for i, item in enumerate(options) if item["point"] == args["point"]), None)
                if index is None:
                    raise ValueError("该推荐点已更新，请重新选择")
            self.select_variation(index)
        elif action in ("lesson", "branch", "jump"):
            if action == "lesson":
                self._args(args, ("index",))
                index = self._index(args["index"], len(self.cards), "lesson")
                self.select_lesson(index)
            elif action == "branch":
                self._args(args, ("index",))
                index = self._index(args["index"], len(self.record["branches"]), "branch")
                self.open_saved_branch(index)
            else:
                self._args(args, ("ply",))
                ply = args["ply"]
                original = [p for p in self.record["moves"] if p != RESUME]
                if type(ply) is not int or not 0 <= ply <= len(original):
                    raise ValueError("目标手数无效")
                if self.mode == "practice":
                    raise ValueError("练习中不可跳转手数")
                self.jump(ply)
        elif action == "deleteBranch":
            self._args(args, ("index", "revision"))
            if type(args["index"]) is not int or type(args["revision"]) is not int:
                raise ValueError("分支编号或版本无效")
            error = self.delete_saved_branch(args["index"], args["revision"])
            return {"branchDeleteError": error}
        else:
            raise ValueError("未知动作")
        self._sync()

    def enter_review(self):
        self.cancel()
        self.show_review()
        self.mode, self.cursor = "review", len(self.record["moves"])
        self.review_trial = []
        self.review_trial_curve = []
        self.card, self.stage, self.lesson_index, self.practice = None, 0, None, None
        self.notes.set("")
        self.update_board()

    def model_weight_label(self, game, value):
        if game == "go" and value == "KataGo":
            remote = self.remote_compute.get("play")
            if remote is not None and getattr(remote, "analysis_profile", None):
                return f"KataGo · {katago_weight_name('b11c768nbttf.bin.gz')}"
        return super().model_weight_label(game, value)

    def snapshot(self):
        s = self.state
        moves = self.history()
        counted = [p for p in moves if p != RESUME]
        original = [p for p in self.record["moves"] if p != RESUME]
        last = counted[-1] if counted else None
        scoring = s.game == "go" and s.passes == 2 and self.mode == "play"
        step = min(2, self.stage) if self.card else 0
        practice = self.practice_controls()
        hint_disabled = practice is not None or self.active or step >= 2 or (step == 0 and s.ended)
        game = next(api_name for api_name, name in _GAME_NAMES.items()
                    if GAMES[name] == (s.game, s.size))
        go_opponents = self.opponent_choices("go")
        gomoku_opponents = self.opponent_choices("gomoku")
        opponent_labels = {
            "go19": {value: self.opponent_label("go", value) for value in go_opponents},
            "go9": {value: self.opponent_label("go", value) for value in go_opponents},
            "gomoku": {value: self.opponent_label("gomoku", value) for value in gomoku_opponents},
            "gomoku15": {value: self.opponent_label("gomoku", value) for value in gomoku_opponents},
        }
        default_opponents = {
            "go19": self.default_opponent_for("go"), "go9": self.default_opponent_for("go"),
            "gomoku": self.default_opponent_for("gomoku"),
            "gomoku15": self.default_opponent_for("gomoku"),
        }
        marks = set(s.winning)
        if self.card and self.stage >= 2:
            marks.update(point for point in self.card.region
                         if self.mode not in ("play", "branch") or s.board[point] != 0 or point in self.card.pv[:1])
        if self.mode == "practice" and getattr(self, "practice", None) and getattr(self.practice, "puzzle_id", None):
            seq = (list(self.practice.reference[:self.practice.reference_steps])
                   if self.practice.puzzle_solution_mode else list(self.practice.puzzle_moves))
            last = seq[-1] if seq else None
            if (self.practice.puzzle_hint_shown and not self.practice.puzzle_solution_mode
                    and len(self.practice.puzzle_moves) < len(self.practice.reference)):
                marks.add(self.practice.reference[len(self.practice.puzzle_moves)])
            done_play = not self.practice.puzzle_solution_mode and self.practice.puzzle_status == "solved"
            done_demo = (self.practice.puzzle_solution_mode
                         and self.practice.reference_steps >= len(self.practice.reference))
            if (done_play or done_demo) and s.game == "gomoku" and not s.winning:
                marks.update(puzzle_threat_marks(s, self.practice.puzzle_turn))
        cursor = self.record["branches"][self.branch]["ply"] if self.mode == "branch" else self.cursor
        line = self.card.pv[:1] if self.card and self.mode in ("play", "branch") else self.card.pv if self.card else []
        pv = [p for p in line if p != PASS] if self.stage >= 2 else []
        move_points = [None if p == PASS else p for p in counted]
        trial = self.review_trial if self.mode == "review" else []
        base_ply = sum(p != RESUME for p in self.record["moves"][:self.cursor])
        trial_points = []
        if trial:
            from coach import variation_preview
            forbidden = forbidden_mode(self.record.get("rules", ""))
            base_state = replay(self.record["game"], self.record["moves"][:self.cursor],
                                self.record["size"], forbidden=forbidden)[-1]
            if base_state.game == "go" and base_state.passes == 2:
                base_state = base_state.play(RESUME)
            trial_points = variation_preview(base_state, trial)["movePoints"]
        analysis_enabled = getattr(self, "model_analysis_enabled", MODEL_ANALYSIS_DEFAULTS)[s.game]
        curve = list(self.review_curve) if analysis_enabled else []
        if trial:
            curve = [point for point in curve if point["ply"] <= base_ply]
            curve += list(self.review_trial_curve) if analysis_enabled else []
        candidates = []
        if analysis_enabled and self.mode in ("review", "branch"):
            if self.card and getattr(self.card, "candidates", None):
                candidates = list(self.card.candidates)
            elif (s.game == "gomoku" and not s.ended and getattr(self, "record", None)
                  and not (self.mode == "review" and self.continuous)):
                candidates = self.gomoku_live_candidates()
            elif s.game == "go" and not s.ended:
                candidates = list(getattr(self, "review_candidates", {}).get(cursor, ()))
        shortcut = self.analysis_shortcut_status()
        self._last_analysis_shortcut = shortcut
        return {
            "recordId": self.record.get("id", ""),
            "game": game, "size": s.size, "board": list(s.board), "mode": self.mode,
            "turn": s.turn, "ended": s.ended, "moves": len(counted), "total": len(original),
            "forbidden": normalize_forbidden(getattr(s, "forbidden", forbidden_mode(self.record.get("rules", "")))),
            "last": last, "lastLabel": "" if last is None else label(last, s.size),
            "status": self.status.get(), "notes": self.notes.get(), "marks": sorted(marks),
            "dead": list(self.record["dead"] if scoring or self.at_final_score() else []),
            "recentRecords": self.recent_records, "continueRecordId": self.continue_record_id,
            "recentRecordsWarning": self.recent_records_warning, "recentRecordError": self.recent_record_error,
            "opponent": self.record["opponent"], "side": "执黑" if self.record["player"] == 1 else "执白",
            "opponents": {"go19": go_opponents, "go9": go_opponents,
                          "gomoku": gomoku_opponents, "gomoku15": gomoku_opponents},
            "opponentLabel": self.opponent_label(s.game, self.record["opponent"]),
            "opponentLabels": opponent_labels, "defaultOpponents": default_opponents,
            "modelLabel": self.model_label(s.game, self.record["opponent"]),
            "canPrevious": practice is None and (cursor > 0 or bool(trial)),
            "canNext": practice is None and cursor < len(self.record["moves"]),
            "hintLabel": ("获取提示", "查看变化", "已显示变化")[step],
            "hintDisabled": hint_disabled, "canAnalyze": (bool(self.record["moves"]) and not self.active
                                                         and practice is None and not trial),
            "canExportSgf": bool(original),
            "canPass": self.can_pass(),
            "canUndo": self.can_undo(),
            "undoLimit": int(self.record.get("undo_limit", 0)),
            "undoUsed": int(self.record.get("undo_used", 0)),
            "undoRemaining": max(0, int(self.record.get("undo_limit", 0)) - int(self.record.get("undo_used", 0))),
            "canScore": scoring and not self.record["scored"], "canResume": scoring,
            "busy": self.active,
            "analysisShortcut": shortcut,
            "modelDebug": {"settings": deepcopy(getattr(self, "model_debug_settings", MODEL_DEBUG_DEFAULTS)),
                           "defaults": deepcopy(MODEL_DEBUG_DEFAULTS),
                           "weights": deepcopy(getattr(self, "model_debug_weights", MODEL_WEIGHT_DEFAULTS)),
                           "weightDefaults": dict(MODEL_WEIGHT_DEFAULTS),
                           "weightOptions": {game: self.model_weight_options(game) for game in MODEL_WEIGHT_DEFAULTS},
                           "weightLabels": {game: {value: self.model_weight_label(game, value)
                                                   for value in self.model_weight_options(game)}
                                            for game in MODEL_WEIGHT_DEFAULTS},
                           "analysisEnabled": dict(getattr(self, "model_analysis_enabled", MODEL_ANALYSIS_DEFAULTS)),
                           "analysisDefaults": dict(MODEL_ANALYSIS_DEFAULTS),
                           "analysisBusyGame": (getattr(self, "active_analysis_game", None)
                                                if self.active and getattr(self, "active_kind", None) in ("ai", "analysis", "analysis_start")
                                                else None),
                           "importMessage": getattr(self, "model_debug_import_message", ""),
                           "last": deepcopy(getattr(self, "model_debug_last", None))},
            "practice": practice,
            "lessons": [{"index": i, "ply": self.move_number(card.ply)} for i, card in enumerate(self.cards)],
            "selectedLesson": (self.lesson_index if self.card and self.mode in ("review", "practice")
                               and self.cursor == self.card.ply else None),
            "branches": [{"index": i, "ply": self.move_number(b["ply"])} for i, b in enumerate(self.record["branches"])],
            "branchRevision": self.branch_revision,
            "activeBranch": self.branch if self.mode == "branch" else None,
            "pv": pv,
            "variationReview": self.variation_snapshot(),
            "continuousAnalysis": {"enabled": bool(getattr(self, "continuous", False)),
                                   "cached": len(getattr(self, "variation_cache", {}))},
            "reviewTrial": {"active": bool(trial), "count": len(trial),
                            "basePly": base_ply, "movePoints": trial_points},
            "movePoints": move_points,
            "curve": curve,
            "candidates": candidates,
            "cloudTraining": self.cloud_training.snapshot(),
            "remoteCompute": {role: target.alias if target else ""
                              for role, target in self.remote_compute.items()},
            "mistakeSummary": self.mistake_summary(),
            "collectedLessonPlies": self.collected_lesson_plies(),
            "mistakeNotice": getattr(self, "last_mistake_notice", ""),
            "puzzleSummary": self.puzzle_summary(),
            "remoteComputeType": {role: getattr(target, "kind", "alias") if target else "local"
                                  for role, target in self.remote_compute.items()},
        }

    web_snapshot = snapshot
