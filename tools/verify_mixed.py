"""在本机复验五子棋混训，不连接远程服务，不改动内置权重或棋谱。"""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
from html import escape
import json
from pathlib import Path
import sys
import time

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import load_net
import training
from training import GAMES, MAX_ROUNDS, REFERENCE, Training
from training_rating import GATE_VISITS, RATING_VISITS, heldout_openings as independent_openings, mixed_games


def save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)


def progress_page(output, state):
    rows = [m for m in state["metrics"] if "elo" in m]
    ratings = [state["seedRating"]] + [m["elo"] for m in rows]
    lo, hi = min(ratings) - 10, max(ratings) + 10
    points = " ".join(f"{60 + 800 * i / state['rounds']:.1f},{210 - 180 * (v - lo) / (hi - lo):.1f}"
                      for i, v in enumerate(ratings))
    learning = state["learning"]
    labels = {"prepare": "初始化", "selfplay": "自对弈", "samples": "整理样本",
              "update": "更新参数", "evaluate": "对局评测", "save": "保存权重", "complete": "本轮结束"}
    stage = labels[learning["stage"]]
    if learning["stage"] == "selfplay":
        stage += f' · {learning["positions"]} 个局面'
    if learning["stage"] == "update":
        stage += f' · epoch {learning["epoch"]}/{learning["epochs"]}'
    active = state["phase"] in ("running", "stopping")
    if not active:
        stage = {"finished": "训练结束", "failed": "训练失败", "cancelled": "已停止"}[state["phase"]]
    refresh = '<meta http-equiv="refresh" content="15">' if active else ""
    error = escape(state.get("error") or state.get("reportError") or "")
    details = "".join(
        f'<tr><td>{r["round"]}</td><td>{r["elo"]}</td><td>{r["delta"]:+}</td>'
        f'<td>{"晋级" if r["accepted"] else "回滚"}</td><td>{r["gateScoreRate"]:.1%}</td>'
        f'<td>{r["rawScoreRate"]:.1%}</td><td>{r["diagnostics"]["roundSeconds"]:.0f} 秒</td></tr>'
        for r in reversed(rows))
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}
<title>棋习 · 本机 CUDA 训练</title><style>
body{{max-width:920px;margin:5vh auto;padding:0 20px;font:16px/1.65 "Microsoft YaHei",sans-serif;color:#243b38;background:#faf8f2}}
svg,table{{width:100%;background:white;border-radius:12px}}th,td{{padding:8px;text-align:center;border-bottom:1px solid #eee}}
</style><h1>棋习 · 本机 CUDA　{ratings[-1]} Elo（{ratings[-1]-ratings[0]:+}）</h1>
<p>{escape(state['seedName'])}　已评 {len(rows)}/{state['rounds']} 轮　当前第 {state['round']} 轮 · {stage}</p>
<p>最近更新 {datetime.now():%Y-%m-%d %H:%M:%S}　自对弈 {state['games']} 局　晋级 {sum(r['accepted'] for r in rows)} 轮　{error}</p>
<svg viewBox="0 0 910 250"><text x="8" y="35">{hi}</text><text x="8" y="215">{lo}</text>
<path d="M60 30H860M60 210H860" stroke="#ddd"/><text x="55" y="235">0</text>
<text x="829" y="235">{state['rounds']} 轮</text><polyline fill="none" stroke="#087969" stroke-width="3" points="{points}"/></svg>
<p>内部 Elo 从 {ratings[0]} 起算。未晋级时保留上一版分数。参考得分是本轮候选对内置第 200 轮的独立评测。</p>
<table><tr><th>轮次</th><th>Elo</th><th>变化</th><th>结果</th><th>晋级赛得分</th><th>参考得分</th><th>耗时</th></tr>{details}</table></html>"""
    temp = output / "progress.tmp"
    temp.write_text(html, encoding="utf-8")
    try:
        temp.replace(output / "progress.html")
    except PermissionError as error:
        # Windows 浏览器读取页面时可能短暂锁定文件，不中断训练。
        print(f"进度页写入失败，最新内容见 {temp}：{error}", file=sys.stderr)


def simulate(args, device):
    torch.manual_seed(args.seed)
    job = Training(training.OUTPUT if args.local_cuda else args.output, device, rng_seed=args.seed)
    try:
        label = "标准混训 · 每手 192～320 次" if args.visits is None and device == "cuda" else (
            "标准混训" if args.visits is None else f"模拟混训 · 每手 {args.visits} 次")
        job.start(args.rounds, seed=REFERENCE, seed_name=f"内置第 200 轮 · {label}",
                  simulation_visits=args.visits)
        last = None
        with (args.output / "progress.jsonl").open("x", encoding="utf-8") as journal:
            while True:
                state = job.snapshot()
                stage = state["learning"]["stage"]
                key = state["round"], stage, state["phase"], int(time.monotonic() // 15)
                if last != key:
                    last = key
                    item = dict(runId=state["runId"], phase=state["phase"], stage=stage, round=state["round"],
                                games=state["games"], elapsed=state["elapsed"],
                                positions=state["learning"].get("positions", 0),
                                epoch=state["learning"].get("epoch", 0),
                                backend=(state["learner"] or {}).get("inferenceBackend"),
                                visits=(state["learning"].get("example") or {}).get("visits"),
                                batch=state["learning"].get("batch", 0),
                                gamesBySize=state["gamesBySize"])
                    if state.get("error"):
                        item["error"] = state["error"]
                    completed = next((row for row in reversed(state["metrics"]) if "elo" in row), None)
                    if completed:
                        item["lastRound"] = completed
                    if device == "cuda":
                        item["peakAllocatedMiB"] = round(torch.cuda.max_memory_allocated() / 2**20, 1)
                    print(json.dumps(item, ensure_ascii=False), file=journal, flush=True)
                    if args.local_cuda:
                        progress_page(args.output, state)
                    print(f"第 {state['round']} 轮 {stage} · {state['games']} 局 · "
                          f"{item['positions']} 局面 · 第 {item['batch']} 批 · "
                          f"Elo {completed['elo'] if completed else state['seedRating']}", flush=True)
                if state["phase"] not in ("running", "stopping"):
                    break
                time.sleep(0.4)
        if state["phase"] != "finished" or state.get("reportError"):
            raise RuntimeError(state.get("error") or state.get("reportError") or state["phase"])
        report = next(r for r in job.reports() if r["id"] == job.run_id)
        if report["games"] != args.rounds * GAMES or report["metrics"] != state["metrics"]:
            raise RuntimeError("保存的报告与训练状态不一致")
        print("Elo", [entry["elo"] for entry in report["metrics"]], flush=True)
        if args.local_cuda:
            save(args.output / "report.json", report)
            best = training.best_round(report["metrics"])
            if not best:
                return []
            suffix = "latest" if best == report["checkpointRound"] else f"r{best}"
            return [job.output / f"{job.run_id}-{suffix}.pt"]
    finally:
        job.close()
    return sorted(args.output.glob("*.pt"))


def holdout_openings(seed, count):
    """独立的六手开局，同一中心区域内无放回落子，按 1:2 分配 9、15 路。"""
    return ([(9, opening) for opening in independent_openings(9, count, seed)] +
            [(15, opening) for opening in independent_openings(15, 2 * count, seed)])


def score(games):
    counts = Counter(game["result"] for game in games)
    points = {"win": 1, "draw": 0.5, "loss": 0}
    values = np.array([points[g["result"]] for g in games]).reshape(-1, 2).mean(axis=1)
    # 以开局对为单位重采样，保留同一开局黑白两局间的相关性。
    rng = np.random.default_rng(59281)
    means = rng.choice(values, size=(5000, len(values))).mean(axis=1)
    return dict(wins=counts["win"], draws=counts["draw"], losses=counts["loss"],
                score=float(values.mean()), interval95=np.quantile(means, [0.025, 0.975]).tolist())


def verify(args, candidates, device):
    pairs = holdout_openings(args.holdout_seed, args.pairs)
    reference, _ = load_net(REFERENCE, device)
    for path in candidates:
        net, number = load_net(path, device)
        games = mixed_games(net, reference, pairs, lambda _: args.holdout_visits, None)
        if not games or len(games) != 2 * len(pairs):
            raise RuntimeError("独立对局未完成")
        splits = {str(size): score([g for g in games if g["size"] == size]) for size in (9, 15)}
        result = dict(model=path.name, round=number, sha=hashlib.sha256(path.read_bytes()).hexdigest(),
                      opponent=REFERENCE.name, opponentSha=hashlib.sha256(REFERENCE.read_bytes()).hexdigest(),
                      visits=args.holdout_visits, seed=args.holdout_seed, openings=pairs, games=games,
                      bySize=splits, overall=score(games))
        save(args.output / f"{path.stem}-holdout.json", result)
        print(path.name, number, result["overall"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="新的实验目录")
    parser.add_argument("--rounds", type=int, choices=range(1, MAX_ROUNDS + 1), default=6)
    parser.add_argument("--local-cuda", action="store_true",
                        help="强制使用本机 CUDA，训练结果存入棋习，独立复测最高 Elo 晋级权重")
    budget = parser.add_mutually_exclusive_group()
    budget.add_argument("--visits", type=int, default=8, help="每手自对弈搜索量，晋级固定为 32")
    budget.add_argument("--standard", action="store_true", help="按棋盘尺寸使用设备的标准搜索量")
    parser.add_argument("--train-epochs", type=int, default=training.TRAIN_EPOCHS,
                        help="每轮在同一批自对弈与回放样本上的训练 epoch 数")
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--holdout-seed", type=int, default=3557911)
    parser.add_argument("--holdout-visits", type=int, default=RATING_VISITS,
                        help="独立复测时双方每手搜索量，默认 16")
    parser.add_argument("--pairs", type=int, default=32, help="9 路开局数，15 路取两倍，合计 6 倍局数")
    parser.add_argument("--candidate", nargs="+", type=Path, help="仅评测已有权重")
    args = parser.parse_args()
    if (min(args.visits, args.holdout_visits, args.train_epochs) < 1
            or args.train_epochs > 128 or not 1 <= args.pairs <= 128
            or min(args.seed, args.holdout_seed) < 0):
        parser.error("搜索量和训练 epoch 须为正数，训练 epoch 不超过 128，每组开局数为 1～128，随机种子须非负")
    training.TRAIN_EPOCHS = args.train_epochs
    if args.standard:
        args.visits = None
    torch.set_num_threads(1)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if args.local_cuda and device != "cuda":
        parser.error("当前 Python 环境无法使用 CUDA，请检查 NVIDIA 驱动与 PyTorch 环境")
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "settings.json", dict(vars(args), output=args.output.name,
         gpu=torch.cuda.get_device_name() if device == "cuda" else None, cuda=torch.version.cuda,
         candidate=[p.name for p in args.candidate or []], device=device, torch=str(torch.__version__),
         numpy=np.__version__, gateVisits=GATE_VISITS, gamesPerRound=GAMES,
         trainEpochs=args.train_epochs))
    candidates = args.candidate or simulate(args, device)
    if not candidates:
        print("没有晋级的权重，保留原始训练报告。")
        return
    verify(args, candidates, device)


if __name__ == "__main__":
    main()
