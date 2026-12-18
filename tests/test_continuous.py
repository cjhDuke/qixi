from pathlib import Path
import io
import json
import sys
import unittest
from unittest.mock import patch
import tempfile
from copy import deepcopy

import numpy as np
import torch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import training as tr
import training_continuous as ct
from remote_compute import RemoteCompute


class ContinuousTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        torch.manual_seed(17)
        self.rng=np.random.default_rng(17)
        self.net=ct.az.FCNNetwork(width=8,blocks=1).eval()

    def test_optimizer_snapshot_immutable(self):
        layer=torch.nn.Linear(1,1)
        opt=torch.optim.AdamW(layer.parameters())
        def update():
            opt.zero_grad()
            layer(torch.ones(1,1)).sum().backward()
            opt.step()
        update()
        snap=tr._snapshot_training_state(layer,opt)
        tr._restore_training_state(layer,opt,snap)
        update()
        tr._restore_training_state(layer,opt,snap)
        self.assertEqual(opt.state[layer.weight]['step'].item(),1)

    def test_game_validation_and_learning(self):
        plan=ct.sp.plan_round(self.rng,1,4)
        for t in plan:
            t.update(size=9,opening=(40,41,30,50))
        sets=[]
        result=ct.sp.play_round(self.net,plan,self.rng,None,None,simulation_visits=2,
                                budget=lambda g:2,collect_games=lambda gs:sets.extend(ct.split_games(gs,self.rng)))
        fit,val,side=sets
        self.assertEqual(result['gamesBySize'][9],4)
        self.assertFalse({id(r[0]) for r in fit[9]} & {id(r[0]) for r in val[9]})
        difficult=ct.review(self.net,fit,self.rng,visits=3)
        self.assertTrue(difficult)
        data=ct.mix(fit,[],[difficult],[side],self.rng)
        ema=deepcopy(self.net).requires_grad_(False)
        before=deepcopy(ema.state_dict())
        opt=ct.optimizer_for(self.net)
        epochs,chosen=ct.learn(self.net,ema,opt,data,val,self.rng,limit=2)
        self.assertTrue(any(not torch.equal(v,before[k]) for k,v in ema.state_dict().items()))
        self.assertEqual(epochs[chosen-1][2],min(e[2] for e in epochs))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'resume.pt'
            ct.save_session(p,dict(learner=ct.snapshot(self.net,ema,opt),history=ct.pack_replay(fit)))
            saved=torch.load(p,weights_only=True)
            ct.restore(self.net,ema,opt,saved['learner'])
            self.assertEqual(len(ct.unpack_replay(saved['history'])[9]),len(fit[9]))

    def test_protocol(self):
        a,b,m,f,blocked=ct.protocol()
        self.assertEqual(len(blocked),2350)
        self.assertEqual(len(f),250)
        plan=ct.schedule(self.net,self.rng,1,blocked)
        self.assertEqual({n:sum(t['size']==n for t in plan[:300]) for n in ct.QUOTA},ct.QUOTA)
        self.assertEqual(sum('opening' in t for t in plan),90)
        games=ct.match(self.net,self.net,[m[0],m[-1]],visits=2)
        self.assertEqual(ct.summary(games)['score'],.5)

    def test_desktop_continuous_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            seed = out / "seed.pt"
            ct.save_session(seed, dict(formatVersion=2, rules="freestyle", round=44,
                                       config=dict(arch="fcn", width=8, blocks=1), weights=self.net.state_dict()))
            room = tr.Training(out, device="cpu", manual_submit=True)
            self.addCleanup(room.close)
            with self.assertRaises(ValueError):
                room.start(5, profile_id=tr.CONTINUOUS_ID)
            with self.assertRaises(ValueError):
                room.start(5, seed, profile_id=tr.CONTINUOUS_ID, resume=(seed, {}))
            for invalid in (1, 3, 4, 6, 7, 9, 11):
                with self.subTest(rounds=invalid), \
                        self.assertRaisesRegex(ValueError, "5 的倍数"):
                    room.start(invalid, seed, profile_id=tr.CONTINUOUS_ID)
            plan = ct.sp.plan_round(self.rng, 1, 4)
            for task in plan:
                task.update(size=9, opening=(40,41,30,50))
            win = dict(wdl="W"*200, score=1., low=.98, high=1.)
            with patch.object(ct, "match", side_effect=lambda *a, **kw: [{"result":"win"}]*100), patch.object(ct, "summary", return_value=win), \
                 patch.object(ct, "QUOTA", {9:4}), patch.object(ct, "schedule", return_value=plan), \
                 patch.object(ct, "budget", return_value=2), patch.object(ct, "review", return_value={}):
                room.start(5, seed, profile_id=tr.CONTINUOUS_ID, simulation_visits=8)
                room.worker.join(60)
            state = room.snapshot()
            self.assertEqual(state["phase"], "finished", state.get("error"))
            self.assertTrue(state.get("pending"), state.get("reportError"))
            self.assertEqual(state["games"], 20)
            self.assertEqual(state["simulationVisits"], 8)
            self.assertEqual(state["checkpointRound"], 5)
            rid = state["runId"]
            room.resolve_draft(rid, True)
            self.assertEqual(ct.az.load_net(out / f"{rid}-latest.pt")[1], 5)
            last = room.reports()[0]["metrics"][-1]
            self.assertEqual(last["champion"], 5)
            self.assertEqual(state["learner"]["valueWeight"], .5)
            self.assertEqual(last["device"], "cpu")
            self.assertEqual(last["gateLow"], .98)
            best = min(state["learning"]["epochHistory"], key=lambda e: e[2])
            self.assertEqual(last["validationLoss"], best[2])
            self.assertAlmostEqual(last["policy"] + .5 * last["value"], best[1])
            self.assertEqual(last["baselineWdl"], "W"*200)
            self.assertTrue((out / f"{rid}-champion-005.pt").exists())
            self.assertTrue((out / f"{rid}-continuous.pt").exists())
            self.assertTrue((out / f"{rid}-metrics.json").exists())
            self.assertFalse((out / f"{rid}-blind.json").exists())

    def test_no_local_training(self):
        if sys.platform=='win32':
            with self.assertRaisesRegex(RuntimeError,'Colab'):
                ct.run(Path('none'),Path('none'))

    def test_remote_continuous_receives_latest_weight_and_report(self):
        quota = {9: 45, 10: 6, 11: 8, 12: 10, 13: 14, 14: 22, 15: 195}
        snapshot = {
            "phase": "finished", "profileId": tr.CONTINUOUS_ID, "rounds": 5, "round": 5,
            "completedInRound": 300, "games": 1500, "samples": 30000, "elapsed": 10,
            "board": [0] * 81, "boardSize": 9, "last": None, "gameId": None, "ply": 0,
            "gamesBySize": {str(size): count * 5 for size, count in quota.items()},
            "metrics": [{"round": index, "policy": .5, "value": .2,
                         "champion": index if index == 5 else 0, "device": "cuda"}
                        for index in range(1, 6)],
            "checkpoint": "app/runs/local-training/abcdef123456-latest.pt",
            "learning": {"stage": "complete", "round": 5, "games": 300, "gameTotal": 300,
                         "positions": 6000, "batch": 7, "batches": 7},
            "learner": {"device": "cuda", "quota": quota, "valueWeight": .5,
                        "updatePrecision": "fp32",
                        "architecture": {"width": 128, "blocks": 8}},
        }
        weight = b"continuous-latest-weight"
        output = ((json.dumps(snapshot) + "\n").encode()
                  + f"weight 5 {len(weight)}\n".encode() + weight + b"done\n")

        class FakeProcess:
            def __init__(self):
                self.stdout = io.BytesIO(output)
                self.stdin = io.BytesIO()
                self.returncode = None
            def poll(self):
                return self.returncode
            def wait(self, timeout=None):
                self.returncode = 0
                return 0
            def kill(self):
                self.returncode = 1

        process = FakeProcess()
        remote = RemoteCompute("gpu-host", capabilities={
            "mixedTraining": True, "continuousTraining": True})
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(RemoteCompute, "training", return_value=process) as launch:
            room = tr.Training(Path(folder), device="cpu", manual_submit=True)
            self.addCleanup(room.close)
            room.set_remote(remote)
            room.start(5, tr.BUILTINS / "round-00044.pt", "自训 · 第44轮", 1854, None,
                       profile_id=tr.CONTINUOUS_ID, simulation_visits=8)
            room.worker.join(20)
            state = room.snapshot()
            self.assertEqual(state["phase"], "finished", state.get("error"))
            self.assertTrue(state.get("pending"), state.get("reportError"))
            self.assertEqual(launch.call_args.kwargs["builtin_round"], 44)
            self.assertEqual(launch.call_args.kwargs["simulation_visits"], 8)
            run_id = state["runId"]
            room.resolve_draft(run_id, True)
            self.assertEqual((Path(folder) / f"{run_id}-latest.pt").read_bytes(), weight)
            report = next(row for row in room.reports() if row["id"] == run_id)
            self.assertEqual(report["profileId"], tr.CONTINUOUS_ID)
            self.assertEqual(report["checkpointRound"], 5)
            self.assertEqual(report["metrics"][-1]["champion"], 5)
