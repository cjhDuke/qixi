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
    metrics:[{ round:1, policy:2, value:0.5 }],
    learning:{ stage:"update", targets:[15, 5, 35] },
    learner:{ architecture:{width:32}, device:"cuda", positionsPerSecond:12.3,
      checkpointRound:1, latestBatch:{policy:1, value:0.25} },
  });
  assert.deepEqual(view.kpis[2], ["最近批次 Loss", "1.250"]);
  assert.deepEqual(view.trend.points, [[1, 2.5]]);
  assert.deepEqual(view.targets, [15,5,35]);
  assert.equal(view.stages[2].tone, "active");
  assert.deepEqual(view.compute[2], ["执行设备", "CUDA"]);
});

test("Host metrics run only for an active Go contribution on its compute pane", () => {
  assert.equal(shouldMonitor("go", "compute", { phase:"running" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"starting" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"stopping" }), true);
  assert.equal(shouldMonitor("go", "compute", { phase:"idle" }), false);
  assert.equal(shouldMonitor("go", "overview", { phase:"running" }), false);
  assert.equal(shouldMonitor("gomoku", "compute", { phase:"running" }), false);
  assert.equal(shouldMonitor("go", "compute", null), false);
});
