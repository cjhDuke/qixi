"""主界面分析快捷启动的真实就绪、加载和失败状态。"""
import gc
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from engines import KataGo
from web_desk import WebDesk


class AnalysisShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root)
        self.addCleanup(self.close_web)

    def close_web(self):
        web = self.web
        web.close()
        self.web = self.root = None
        del web
        gc.collect()

    def publish(self, result=None):
        if result is None:
            result = self.web.results.get(timeout=10)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def test_go_loading_ready_off_and_reenable_without_reloading(self):
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "unloaded")
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        ready = [False]

        def load(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("测试任务未释放")
            ready[0] = True
            return {"rootInfo": {"visits": 1}, "moveInfos": [{"order": 0, "move": "D4"}]}

        with patch.object(self.web.engines.go, "is_ready", side_effect=lambda: ready[0]), \
             patch.object(self.web.engines.go, "analyze", side_effect=load) as analyze, \
             patch.object(self.web.engines.go, "stop") as stop:
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertTrue(started.wait(5))
            status = self.web.snapshot()["analysisShortcut"]
            self.assertEqual((status["state"], status["label"]), ("loading", "启动中"))
            self.assertIn("首次加载可能较慢", status["message"])
            self.assertIn("可能需要几分钟", status["message"])
            self.assertTrue(status["canToggle"])
            self.assertEqual(self.web.snapshot()["modelDebug"]["analysisBusyGame"], "go")
            release.set()
            self.publish()
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "off")
            self.assertFalse(self.web.model_analysis_enabled["go"])
            stop.assert_not_called()
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")
            analyze.assert_called_once()
            self.assertEqual(analyze.call_args.args[1], 2)

    def test_failure_stays_red_and_retry_runs_the_engine_again(self):
        ready = [False]
        with patch.object(self.web.engines.go, "is_ready", side_effect=lambda: ready[0]), \
             patch.object(self.web.engines.go, "analyze", side_effect=FileNotFoundError("模型文件缺失")):
            self.web.dispatch("toggleModelAnalysis", {})
            self.publish()
        status = self.web.snapshot()["analysisShortcut"]
        self.assertEqual((status["state"], status["label"]), ("error", "断开"))
        self.assertIn("模型文件缺失", status["message"])
        self.assertTrue(status["canToggle"])

        def good(*args, **kwargs):
            ready[0] = True
            return {"rootInfo": {"visits": 1}, "moveInfos": [{"order": 0, "move": "D4"}]}

        with patch.object(self.web.engines.go, "is_ready", side_effect=lambda: ready[0]), \
             patch.object(self.web.engines.go, "analyze", side_effect=good) as analyze:
            self.web.dispatch("toggleModelAnalysis", {})
            self.publish()
            analyze.assert_called_once()
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")

    def test_gomoku_start_loads_and_warms_real_analysis_model(self):
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": "本地双人"})
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "unloaded")
        self.web.dispatch("toggleModelAnalysis", {})
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "loading")
        self.publish()
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")
        self.assertTrue(self.web.analysis_model_ready("gomoku"))
        self.web.dispatch("toggleModelAnalysis", {})
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "off")

    def test_gomoku_warmup_failure_stays_red_and_retry_rechecks(self):
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": "本地双人"})
        with patch("coach.eval_gomoku_policy", side_effect=RuntimeError("推理失败")):
            self.web.dispatch("toggleModelAnalysis", {})
            self.publish()
        self.assertTrue(self.web.analysis_model_ready("gomoku"))
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "error")
        with patch("coach.eval_gomoku_policy", return_value=[]) as warmup:
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "loading")
            self.publish()
            warmup.assert_called_once()
        self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")

    def test_go_engine_exit_republishes_red_status(self):
        ready = [True]
        states = []
        self.web.on_change = lambda: states.append(self.web.snapshot()["analysisShortcut"])
        with patch.object(self.web.engines.go, "is_ready", side_effect=lambda: ready[0]):
            self.assertEqual(self.web.snapshot()["analysisShortcut"]["state"], "ready")
            ready[0] = False
            self.root.after_cancel(self.web.poll_id)
            self.web.poll()
        self.assertEqual(states[-1]["state"], "unloaded")

    def test_start_is_rejected_during_unrelated_work_without_cancelling_it(self):
        self.web.active = True
        ticket = self.web.ticket
        status = self.web.snapshot()["analysisShortcut"]
        self.assertFalse(status["canToggle"])
        with self.assertRaises(ValueError):
            self.web.dispatch("toggleModelAnalysis", {})
        self.assertEqual(self.web.ticket, ticket)
        self.assertTrue(self.web.active)
        self.web.active = False

    def test_switching_game_discards_a_stale_start_result(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        ready = [False]

        def load(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("测试任务未释放")
            ready[0] = True
            return {"rootInfo": {"visits": 1}, "moveInfos": [{"order": 0, "move": "D4"}]}

        with patch.object(self.web.engines.go, "is_ready", side_effect=lambda: ready[0]), \
             patch.object(self.web.engines.go, "analyze", side_effect=load):
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertTrue(started.wait(5))
            self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": "本地双人"})
            release.set()
            old = self.web.results.get(timeout=10)
            self.publish(old)
        status = self.web.snapshot()["analysisShortcut"]
        self.assertEqual((status["game"], status["state"]), ("gomoku", "unloaded"))
        self.assertEqual(self.web.history(), [])


class KataGoReadyTests(unittest.TestCase):
    def test_process_without_valid_analysis_is_not_ready_and_exit_is_detected(self):
        with tempfile.TemporaryDirectory(dir=PROJECT / "tests") as folder:
            model = Path(folder) / "model.bin"
            model.write_bytes(b"model")
            stat = model.stat()
            key = (model.resolve(), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

            class Process:
                def __init__(self):
                    self.running = True
                    self.stdin = io.StringIO()
                    self.stdout = io.StringIO(json.dumps({"id": "1", "rootInfo": {"visits": 1},
                                                          "moveInfos": [{"order": 0, "move": "D4"}]}) + "\n")
                def poll(self):
                    return None if self.running else 1

            engine = KataGo()
            engine.process, engine.model_key = Process(), key
            self.assertFalse(engine.is_ready(model))
            with patch.object(engine, "start"):
                engine.analyze([], 1, size=9, model_path=model)
            self.assertTrue(engine.is_ready(model))
            engine.process.running = False
            self.assertFalse(engine.is_ready(model))


class TkShortcutTests(unittest.TestCase):
    def test_native_indicator_stays_green_while_computing_with_loaded_model(self):
        gc.collect()
        with tempfile.TemporaryDirectory(dir=PROJECT / "tests") as folder, \
             patch.object(desk, "SAVES", Path(folder) / "games"):
            root = desk.tk.Tk()
            root.withdraw()
            app = desk.Desk(root)
            try:
                root.update_idletasks()
                with patch.object(app, "analysis_model_ready", return_value=True):
                    app.update_analysis_shortcut()
                    self.assertEqual(app.analysis_light.itemcget(app.analysis_dot, "fill"), "#28e16d")
                    self.assertEqual(app.analysis_shortcut_text.get(), "已连接")
                    app.active, app.active_kind, app.active_analysis_game = True, "ai", "go"
                    app.update_analysis_shortcut()
                    self.assertEqual(app.analysis_light.itemcget(app.analysis_dot, "fill"), "#28e16d")
                    self.assertEqual(app.analysis_shortcut_text.get(), "AI 思考中")
                    app.active_kind = "analysis_start"
                    app.update_analysis_shortcut()
                    self.assertEqual(app.analysis_light.itemcget(app.analysis_dot, "fill"), "#f0af35")
                    self.assertEqual(app.analysis_shortcut_text.get(), "启动中")
                    app.active, app.active_kind, app.active_analysis_game = False, None, None
                    app.model_analysis_enabled["go"] = False
                    app.update_analysis_shortcut()
                    self.assertEqual(app.analysis_light.itemcget(app.analysis_dot, "fill"), "#f44336")
                    self.assertEqual(app.analysis_shortcut_text.get(), "断开")
                root.update_idletasks()
            finally:
                app.close()
        gc.collect()


if __name__ == "__main__":
    unittest.main()
