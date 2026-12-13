"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { adapt, tabs, shouldMonitor } = require("../app/ui/training-room.js");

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
  assert.deepEqual(old.compute[2], ["执行设备", "未报告"]);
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
  assert.deepEqual(view.compute[2], ["执行设备", "CUDA"]);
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
