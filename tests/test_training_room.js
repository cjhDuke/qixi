"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
test("连续混训预览按轮数提示评测，候选损失使用 0.5", () => {
  const snap = { profileId:"gomoku-continuous-v1", phase:"idle", localDevice:"cpu",
    rounds:3, seedRating:1854, metrics:[] };
  const preview = adapt("gomoku",snap);
  assert.match(preview.evalRows[0][1], /不足 5 轮/);
  assert.equal(preview.quotaRows.length, 7);
  assert.equal(preview.trend.points.length, 0);
  const live = adapt("gomoku", {...snap,phase:"running",rounds:100,round:6,
    metrics:[{round:5,champion:5,policy:2,value:1,gateWdl:"WD".repeat(100),gateLow:.55,gateHigh:.9}],
    learning:{stage:"review",reviewed:88,historyRounds:5}});
  assert.deepEqual(live.trend.points,[[5,2.5]]);
  assert.match(live.trend.note,/0.5/);
  assert.equal(live.stages.find(s=>s.tone==="active").label,"困难局面复搜");
  assert.equal(live.stages.at(-1).label,"最终盲测");
  assert.equal(new Map(live.kpis).get("当前冠军"),"第 5 轮");
  assert.match(new Map(live.evalRows).get("对冠军"),/75.0%/);
  assert.equal(new Map(live.kpis).get("计算设备"),"本机 CPU");
});

const { adapt, tabs, shouldMonitor, computeLabel } = require("../app/ui/training-room.js");

test("训练设备区分本机与远程的 CPU、CUDA 和未知状态", () => {
  assert.equal(computeLabel("本机", "cpu"), "本机 CPU");
  assert.equal(computeLabel("本机", "cuda"), "本机 GPU · CUDA");
  assert.equal(computeLabel("region-42", "cpu"), "远程 CPU · region-42");
  assert.equal(computeLabel("region-42", "cuda"), "远程 GPU · region-42 · CUDA");
  assert.equal(computeLabel("本机", undefined), "本机 · 设备未记录");
  assert.equal(computeLabel("region-42", undefined), "远程 · region-42 · 设备未记录");
});

test("混训按真实权重显示批次和轮次损失，识别本机 CUDA", () => {
  const view = adapt("gomoku", {
    localDevice: "cuda", metrics: [{ round: 1, policy: 2, value: 1, diagnostics: { valueWeight: 0.15 } }],
    learner: { valueWeight: 0.15, latestBatch: { policy: 1, value: 0.5, gradNorm: 2.5, policyEntropy: 1.5 } },
  });
  assert.deepEqual(view.kpis[2], ["最近批次 Loss", "1.075"]);
  assert.deepEqual(view.trend.points, [[1, 2.15]]);
  assert.deepEqual(view.compute[1], ["下次计算位置", "本机 GPU · CUDA"]);
  assert.deepEqual(view.compute[2], ["底层设备", "未报告"]);
  assert.ok(view.compute.some(([name, n]) => name === "最近梯度范数" && n === "2.500"));
});

test("混训概览显示当前训练轮次、epoch 与保留权重轮次的区别", () => {
  const view = adapt("gomoku", {
    phase: "running", rounds: 3, round: 2, completedInRound: 200, games: 400,
    metrics: [{ round: 1, policy: 1, value: 0.2, elo: 1516, accepted: true, diagnostics: {} }],
    learning: { stage: "update", round: 2, epoch: 12, epochs: 32, batch: 63, batches: 243,
      roundBatch: 2740, roundBatches: 7776, gameTotal: 200 },
    learner: { checkpointRound: 1, device: "cuda" },
  });
  assert.deepEqual(view.kpis[0], ["当前模型", "第 1 轮 · 1516 Elo"]);
  assert.ok(view.kpis.some(([label, value]) => label === "训练轮次" && value === "第 2 / 3 轮"));
  assert.ok(view.kpis.some(([label, value]) => label === "本轮进度" && value === "第 12 / 32 epoch · 2740 / 7776 批"));
  assert.equal(view.stages[2].tone, "active");
  assert.equal(view.stages[2].status, "第 12 / 32 epoch · 63 / 243 批");

  const selfPlay = adapt("gomoku", {
    phase: "running", rounds: 3, round: 2, completedInRound: 40, games: 240,
    metrics: [],
    learning: { stage: "selfplay", round: 2, games: 40, gameTotal: 200 },
  });
  assert.ok(selfPlay.kpis.some(([label, value]) => label === "本轮进度" && value === "40 / 200 局"));
  assert.equal(selfPlay.stages[0].status, "自对弈 40 / 200 局");
});

test("模型评估阶段概览显示实时对局进度和胜负", () => {
  const view = adapt("gomoku", {
    phase: "running", rounds: 3, round: 1, metrics: [],
    learning: {
      stage: "evaluate", round: 1, gameTotal: 200,
      evaluation: {
        phase: "gate", completed: 3, total: 24, wins: 2, draws: 0, losses: 1,
        game: { number: 4, size: 9, ply: 18 },
      },
    },
  });
  assert.ok(view.kpis.some(([label, value]) =>
    label === "本轮进度" && value === "晋级对弈 3 / 24 局"));
  assert.equal(view.stages[4].tone, "active");
  assert.equal(view.stages[4].status, "晋级对弈 3 / 24 局 · 2 胜 0 和 1 负");
});

test("快速模拟按完整轮次估算剩余时间，保留未晋级的实际得分", () => {
  const view = adapt("gomoku", {
    phase: "running", rounds: 5, elapsed: 90, seedRating: 1500,
    metrics: [{ round: 1, policy: 1, value: 0.5, elo: 1500, accepted: false,
      gateScoreRate: 0.375, diagnostics: { roundSeconds: 60 } }],
  });
  assert.ok(view.kpis.some(([name, v]) => name === "当前 Elo" && v === 1500));
  assert.ok(view.kpis.some(([name, v]) => name === "最近晋级评测" && v === "37.5% · 未晋级"));
  assert.ok(view.kpis.some(([, v]) => v === "约剩 4 分钟"));
});

test("剩余时间只采纳当前算子、精度和回放条件下的完整轮次", () => {
  const metrics = [900, 800, 750, 60, 120, 420].map((seconds, i) => ({
    round: i + 1, elo: 1500, replay: i === 2 ? 0 : 7000,
    diagnostics: { roundSeconds: seconds, inferenceBackend: i === 0 ? "cpu-fp32" : "cuda-triton-graph",
      updatePrecision: i === 1 ? "fp32" : "bf16" },
  }));
  const view = adapt("gomoku", { phase: "running", rounds: 10, elapsed: 3050, metrics });
  assert.ok(view.kpis.some(([name, v]) => name.includes("3 轮中位数") && v === "约剩 8 分钟"));
});

test("Go keeps operational data and does not invent loss, samples, or server updates", () => {
  const view = adapt("go", {
    phase:"running", execution:"remote", started:3, completed:1, uploaded:1, trainingRows:0,
    performance:{ movesPerSecond:2, nnEvalsPerSecond:40 },
    boards:[{ status:"live", winrates:[[12, .55]], replay:[{ visits:80 }]}],
  }, "gpu-go");
  assert.equal(view.session.open, 2);
  assert.equal(view.samples, null);
  assert.equal(view.search.visits, 80);
  assert.deepEqual(view.trend.points, [[12, .55]]);
  assert.equal(view.trend.percent, true);
  assert.equal(view.stages.at(-1).tone, "external");
  assert.ok(tabs.go.some(([key]) => key === "history"));
  assert.ok(!tabs.go.some(([key]) => key === "update"));
  assert.match(JSON.stringify(view.compute), /40\.0/);
  assert.doesNotMatch(JSON.stringify(view.kpis), /Loss|GPU 利用率/);
});

test("Gomoku uses actual optimizer metrics and is compatible with absent worker telemetry", () => {
  const old = adapt("gomoku", { phase:"idle", metrics:[] });
  assert.equal(old.trend.points.length, 0);
  assert.deepEqual(old.compute[2], ["底层设备", "未报告"]);
  assert.deepEqual(old.compute[1], ["下次计算位置", "本机 · 设备未记录"]);
  const view = adapt("gomoku", {
    phase:"running", runId:"sample", compute:"worker", games:4, samples:55,
    boardSize:13, ply:28, completedInRound:30, board:Array(169).fill(0), gameId:"1-30",
    metrics:[{ round:1, policy:2, value:0.5 }],
    learning:{ stage:"update", targets:[15, 5, 35], gameTotal:100 },
    learner:{ architecture:{width:32}, device:"cuda", positionsPerSecond:12.3,
      checkpointRound:1, latestBatch:{policy:1, value:0.25} },
  });
  assert.deepEqual(view.kpis[0], ["当前模型", "第 1 轮权重"]);
  assert.doesNotMatch(view.kpis[0][1], /9 路|15 路/);
  assert.deepEqual(view.kpis[4], ["当前棋局", "13 路 · 第 28 手"]);
  assert.deepEqual(view.kpis[5], ["本轮进度", "30 / 100 局"]);
  assert.deepEqual(view.kpis[2], ["最近批次 Loss", "1.250"]);
  assert.deepEqual(view.trend.points, [[1, 2.5]]);
  assert.deepEqual(view.targets, [15,5,35]);
  assert.equal(view.stages[2].tone, "active");
  assert.deepEqual(view.compute[0], ["实际执行设备", "远程 GPU · worker · CUDA"]);
  assert.deepEqual(view.compute[2], ["底层设备", "CUDA"]);
  assert.deepEqual(view.kpis[6], ["计算设备", "远程 GPU · worker · CUDA"]);
  const localCuda = adapt("gomoku", {
    phase:"running", compute:"本机", localDevice:"cuda",
    metrics:[{ round:1, policy:1, value:0.2, diagnostics:{ device:"cuda" } }],
  });
  assert.deepEqual(localCuda.compute[0], ["实际执行设备", "本机 GPU · CUDA"]);
  const localCpu = adapt("gomoku", {
    phase:"finished", compute:"本机", localDevice:"cpu",
    metrics:[{ round:1, policy:1, value:0.2, diagnostics:{ device:"cpu" } }],
  });
  assert.deepEqual(localCpu.compute[0], ["实际执行设备", "本机 CPU"]);
  const remoteCpu = adapt("gomoku", {
    phase:"running", compute:"worker", metrics:[], learner:{ device:"cpu" },
  });
  assert.deepEqual(remoteCpu.compute[0], ["实际执行设备", "远程 CPU · worker"]);
  const retainedSeed = adapt("gomoku", {
    phase: "finished", seedName: "内置第 98 轮",
    learner: { checkpointRound: 0 },
    metrics: [{ round: 1, policy: 1, value: 0.2, accepted: false }],
  });
  assert.deepEqual(retainedSeed.kpis[0], ["当前模型", "起始模型 · 内置第 98 轮"]);
  const diversity = adapt("gomoku", {
    phase:"running",
    metrics:[{ round:1, policy:1, value:0.2, elo:1510,
      selfPlay:{ blackWins:55, whiteWins:35, draws:10, uniqueGames:96,
        duplicateGames:4, uniqueOpenings:84, openingDiversity:0.84 } }],
  });
  assert.ok(diversity.kpis.some(([label, value]) =>
    label === "独立对局 / 重复棋局" && value === "96 / 4"));
  assert.ok(diversity.kpis.some(([label, value]) =>
    label === "独立开局 / 开局多样性" && value === "84 · 84.0%"));
});

test("Host metrics follow active Go and Gomoku jobs only on the compute pane", () => {
  assert.equal(shouldMonitor("go", "compute", { phase:"running" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"starting" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"stopping" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"idle" }), false);
  assert.equal(shouldMonitor("go", "overview", { phase:"running" }), false);
  assert.equal(shouldMonitor("gomoku", "compute", { phase:"running" }), true);
  assert.equal(shouldMonitor("go", "compute", null), false);
  assert.equal(shouldMonitor("gomoku", "compute", { phase:"finished" }), false);
  assert.equal(shouldMonitor("gomoku", "overview", { phase:"running" }), false);
});

test("算力监控跟随正在运行的任务，跨主机和跨会话的迟到数据不会混入", async t => {
  const { create } = require("../app/ui/training-room.js");
  function element() {
    return {
      children: [], append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; }, setAttribute() {},
    };
  }
  const nodes = {};
  const doc = { getElementById: id => nodes[id] ||= element(), createElement: element, createElementNS: element };
  const pending = [];
  const room = create(doc, path => new Promise(resolve => pending.push({ path, resolve })));
  t.after(() => room.monitor(null));
  const title = () => nodes["room-host-title"].textContent;
  const values = () => JSON.stringify(nodes["room-host-metrics"]);
  room.go({ phase: "running", execution: "remote", runId: "first" });
  room.render("go", "compute");
  assert.equal(pending[0].path, "/api/host-metrics?mode=go");
  room.configured("go", null);
  room.render("go", "compute");
  assert.equal(pending.length, 1);
  pending[0].resolve({ scope: "remote-host", runId: "first", host: "instance:22", cpuCores: 12,
    sampledAt: 1, cpuPercent: 9.4, gpuPercent: 96, gpuSampledAt: 1, gpuSource: "nvidia-smi" });
  await Promise.resolve();
  assert.match(title(), /远程实例.*instance:22/);
  assert.match(values(), /12 核/);
  assert.match(values(), /96.0%/);
  room.gomoku({ phase: "running", compute: "本机", runId: "second" });
  room.render("gomoku", "compute");
  assert.equal(pending[1].path, "/api/host-metrics?mode=gomoku");
  assert.doesNotMatch(values(), /96.0%/);
  room.gomoku({ phase: "running", compute: "本机", runId: "third" });
  room.render("gomoku", "compute");
  pending[2].resolve({ scope: "local-host", runId: "third", sampledAt: 2, cpuPercent: 12.3 });
  pending[1].resolve({ scope: "remote-host", runId: "second", sampledAt: 1, cpuPercent: 88 });
  await Promise.resolve();
  assert.match(title(), /本机/);
  assert.match(values(), /12.3%/);
  assert.doesNotMatch(values(), /88.0%/);
  room.gomoku({ phase: "finished", runId: "third" });
  room.render("gomoku", "compute");
  assert.doesNotMatch(values(), /12.3%/);
});
