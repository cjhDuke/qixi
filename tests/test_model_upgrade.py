"""旧实验轮次棋谱在模型升级后的复盘与分析回归测试。"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import desk
from rules import RULES, replay
from web_desk import WebDesk
from tk_cleanup import close_tk


NEW_LEVELS = ("初级 · 第20轮", "中级 · 第80轮", "高级 · 第200轮",
              "自训 · 第3轮", "自训 · 第98轮", "自训 · 第44轮")
OLD_LEVELS = ("初级实验 · 第1轮", "中级实验 · 第30轮", "高级实验 · 第100轮")
OLD_HASH = "0" * 64
NEW_HASH = "1" * 64


class ModelUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(self.temp.cleanup)
        self.saves = Path(self.temp.name) / "saves"
        self.saves.mkdir()
        self.saves_patch = mock.patch.object(desk, "SAVES", self.saves)
        self.saves_patch.start()
        self.addCleanup(self.saves_patch.stop)
        self.root = desk.tk.Tk()
        self.root.withdraw()
        self.addCleanup(close_tk, self, "desk", "root")
        self.desk = WebDesk(self.root)
        self.desk.engines.folder = Path(self.temp.name) / "imported-models"
        self.desk.engines.custom_gomoku = Path(self.temp.name) / "gomoku-custom"
        self.desk.engines.custom_go = Path(self.temp.name) / "go-custom"
        self.desk.trial_path = Path(self.temp.name) / "trial.pt"

    def _record_file(self, opponent=OLD_LEVELS[0], moves=(0, 1)):
        record = {
            "id": "20260101-010101-abcdef01", "game": "gomoku", "size": 9,
            "rules": RULES["gomoku"], "opponent": opponent, "player": 1,
            "moves": list(moves), "branches": [], "dead": [], "scored": False,
            "model": OLD_HASH,
        }
        path = self.saves / (record["id"] + ".json")
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return path, path.read_bytes(), record

    def _open(self, opponent=OLD_LEVELS[0], moves=(0, 1)):
        path, original_bytes, record = self._record_file(opponent, moves)
        with mock.patch.object(desk.filedialog, "askopenfilename", return_value=str(path)):
            self.desk.open_game()
        self.assertEqual(self.desk.record["id"], record["id"])
        self.assertEqual(self.desk.mode, "review")
        self.assertEqual(self.desk.history(), list(moves))
        snapshot = self.desk.snapshot()
        self.assertNotIn(opponent, snapshot["opponents"]["gomoku"])
        self.assertEqual(snapshot["opponent"], opponent)
        return path, original_bytes, record

    def _wait(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()  # WebDesk 的 Tk timer 会轮询后台结果。
            if predicate():
                return
            time.sleep(.01)
        self.fail("异步操作未在时限内完成")

    def test_new_game_options_and_ai_reply_use_current_checkpoint(self):
        self.desk.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": NEW_LEVELS[0]})
        self.assertEqual(self.desk.opponent_options, [*NEW_LEVELS, desk.HUMAN])
        manifest = json.loads((self.desk.engines.checkpoints / "manifest.json").read_text(encoding="utf-8"))
        self.desk.dispatch("place", {"point": 40})
        self._wait(lambda: not self.desk.active and len(self.desk.record["moves"]) == 2)
        black, white = self.desk.record["moves"]
        self.assertEqual(black, 40)
        self.assertIn(white, replay("gomoku", [black], 9)[-1].empty)
        self.assertEqual(self.desk.record["model"], manifest["levels"][NEW_LEVELS[0]]["sha256"])

    def test_builtin_models_use_trained_time_and_elo_names(self):
        from training import builtin_models
        models = {model["round"]: model for model in builtin_models()}
        self.assertEqual(models[3]["name"], "自训 2026-12-15 00:38 · 1594 Elo")
        self.assertEqual(models[3]["rating"], 1594)
        self.assertEqual(models[3]["sizes"], [9, 10, 11, 12, 13, 14, 15])
        self.assertTrue(models[3]["playable"])
        self.assertEqual(models[20]["name"], "自训 2026-12-12 09:52 · 1146 Elo")
        self.assertEqual(models[80]["name"], "自训 2026-12-12 09:52 · 1359 Elo")
        self.assertEqual(models[200]["name"], "自训 2026-12-12 09:52 · 1500 Elo")
        self.assertEqual(models[98]["name"], "自训 第 98 轮 · 1694 Elo")
        self.assertEqual(models[98]["rating"], 1694)
        self.assertEqual(models[98]["sizes"], [9, 10, 11, 12, 13, 14, 15])
        self.assertTrue(models[98]["playable"])
        self.assertEqual(models[44]["rating"], 1854)
        self.assertTrue(models[44]["playable"])
        self.assertEqual(self.desk.default_opponent_for("gomoku"), "自训 · 第3轮")
        self.desk.opponent.set("KataGo")
        self.desk.choices("gomoku")
        self.assertEqual(self.desk.opponent.get(), "自训 · 第3轮")

    def test_snapshot_marks_model_in_play_and_review(self):
        option = self.desk.default_opponent_for("gomoku")
        self.desk.dispatch("newGame", {"game": "gomoku15", "side": "执黑", "opponent": option})
        snapshot = self.desk.snapshot()
        self.assertEqual(snapshot["defaultOpponents"]["gomoku"], option)
        self.assertEqual(snapshot["defaultOpponents"]["gomoku15"], option)
        self.assertEqual(snapshot["opponentLabels"]["gomoku15"][option],
                         "自训 2026-12-15 00:38 · 1594 Elo")
        self.assertEqual(snapshot["modelLabel"], "自训 2026-12-15 00:38 · 1594 Elo")
        self.assertEqual(snapshot["opponentLabel"], "自训 2026-12-15 00:38 · 1594 Elo")
        self.desk.dispatch("review", {})
        reviewed = self.desk.snapshot()
        self.assertEqual(reviewed["mode"], "review")
        self.assertEqual(reviewed["modelLabel"], "自训 2026-12-15 00:38 · 1594 Elo")

    def test_go_model_labels_use_short_weight_names(self):
        from model_labels import katago_weight_name
        self.assertEqual(katago_weight_name("g170e-b20c256x2-s5303129600-d1228401921.bin.gz"),
                         "b20c256x2")
        self.assertEqual(katago_weight_name("kata1-tf3-b11c768-s12652M-d6659M.bin.gz"),
                         "Transformer 11B")
        self.assertEqual(katago_weight_name("b10c512h8nbt3tflrs-fson-silu-rsnh.bin.gz"),
                         "Transformer 10B")
        self.desk.dispatch("newGame", {"game": "go19", "side": "执黑", "opponent": "KataGo"})
        snapshot = self.desk.snapshot()
        self.assertEqual(snapshot["opponentLabels"]["go19"]["KataGo"], "KataGo · b20c256x2")
        self.assertEqual(snapshot["modelLabel"], "KataGo · b20c256x2")
        self.desk.dispatch("review", {})
        self.assertEqual(self.desk.snapshot()["modelLabel"], "KataGo · b20c256x2")

    def test_remote_go_model_label_uses_mirror_weight_shorthand(self):
        class Remote:
            alias = "root@example:22"
            kind = "password"
            analysis_profile = {"id": "a" * 24, "modelSha256": "b" * 64, "version": "v1.18.2"}

        self.desk.remote_compute["play"] = Remote()
        self.assertEqual(self.desk.model_weight_label("go", "KataGo"), "KataGo · Transformer 11B")
        self.desk.dispatch("newGame", {"game": "go19", "side": "执黑", "opponent": "KataGo"})
        snapshot = self.desk.snapshot()
        self.assertEqual(snapshot["opponentLabels"]["go19"]["KataGo"], "KataGo · Transformer 11B")
        self.assertEqual(snapshot["modelLabel"], "KataGo · Transformer 11B")

    def test_open_old_record_enters_review_and_remains_replayable(self):
        self._open(OLD_LEVELS[1], moves=(0, 1, 2))
        self.desk.dispatch("previous", {})
        self.assertEqual(self.desk.mode, "review")
        self.assertEqual(self.desk.history(), [0, 1])
        self.desk.dispatch("next", {})
        self.assertEqual(self.desk.history(), [0, 1, 2])

    def test_play_cancel_keeps_old_record_in_review(self):
        _, _, old = self._open()
        with mock.patch.object(self.desk, "confirm_model_upgrade", return_value=False) as confirm:
            self.desk.dispatch("play", {})
        confirm.assert_called_once_with(NEW_LEVELS[0])
        self.assertEqual(self.desk.mode, "review")
        self.assertEqual(self.desk.record["id"], old["id"])

    def test_play_confirm_forks_record_preserves_file_and_waits_for_human_turn(self):
        path, original_bytes, old = self._open(moves=(0, 1))
        with mock.patch.object(self.desk, "confirm_model_upgrade", return_value=True):
            self.desk.dispatch("play", {})
        self.assertEqual(self.desk.mode, "play")
        self.assertEqual(self.desk.record["opponent"], NEW_LEVELS[0])
        self.assertNotEqual(self.desk.record["id"], old["id"])
        self.assertEqual(self.desk.record["moves"], [0, 1])
        self.assertEqual(path.read_bytes(), original_bytes)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["opponent"], OLD_LEVELS[0])
        self.assertTrue((self.saves / (self.desk.record["id"] + ".json")).is_file())
        self.assertFalse(self.desk.active)  # 两手后轮到执黑的人类玩家。

    def test_old_highest_checkpoint_analysis_uses_strongest_builtin_model(self):
        _, _, _ = self._open(OLD_LEVELS[2])
        selected = object()
        returned = {"round": 200, "sha256": NEW_HASH}
        called, forwarded = [], []

        def get_model(level):
            called.append(level)
            return selected, returned

        def lessons(_engines, _game, _moves, _player, _live, model, _cancelled, **_kwargs):
            forwarded.append(model)
            return []

        with mock.patch.object(self.desk.engines, "gomoku", side_effect=get_model), \
                mock.patch.object(desk, "lessons", side_effect=lessons):
            self.desk.get_lessons(False, lambda _cards: None)
            self._wait(lambda: not self.desk.active)
        self.assertEqual(called, [NEW_LEVELS[-1]])
        self.assertEqual(forwarded, [selected])


if __name__ == "__main__":
    unittest.main()
