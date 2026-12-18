from pathlib import Path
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
                room.start(1, profile_id=tr.CONTINUOUS_ID)
            with self.assertRaises(ValueError):
                room.start(1, seed, profile_id=tr.CONTINUOUS_ID, simulation_visits=8)
            plan = ct.sp.plan_round(self.rng, 1, 4)
            for task in plan:
                task.update(size=9, opening=(40,41,30,50))
            win = dict(wdl="W"*200, score=1., low=.98, high=1.)
            with patch.object(ct, "match", side_effect=lambda *a, **kw: [{"result":"win"}]*100), patch.object(ct, "summary", return_value=win), \
                 patch.object(ct, "QUOTA", {9:4}), patch.object(ct, "schedule", return_value=plan), \
                 patch.object(ct, "budget", return_value=2), patch.object(ct, "review", return_value={}):
                room.start(5, seed, profile_id=tr.CONTINUOUS_ID)
                room.worker.join(60)
            state = room.snapshot()
            self.assertEqual(state["phase"], "finished", state.get("error"))
            self.assertTrue(state.get("pending"), state.get("reportError"))
            self.assertEqual(state["games"], 20)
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
