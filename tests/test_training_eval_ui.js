"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(name) {
    this.name = name;
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.textContent = "";
    this.children = [];
    this.dataset = {};
    this.attributes = {};
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(event, handler) { this["on" + event] = handler; }
  closest() { return null; }
  focus() {}
  scrollIntoView() {}
}

function textOf(node) {
  return String(node?.textContent || "") + (node?.children || []).map(textOf).join("");
}

function tiles(host) {
  return new Map((host.children || []).map(tile => [
    tile.children[0]?.textContent, tile.children[1]?.textContent,
  ]));
}

function fixture(runs, status, handler) {
  const nodes = {};
  const document = {
    getElementById: id => (nodes[id] ||= new Element(id)),
    createElement: tag => new Element(tag),
    createElementNS: (_namespace, tag) => new Element(tag),
  };
  let timer;
  const api = handler || (async endpoint => {
    if (endpoint.startsWith("/api/training-evaluation?")) return status;
    throw new Error("unexpected endpoint " + endpoint);
  });
  const context = vm.createContext({
    window: {}, document, api,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; },
  });
  context.window.qixiWeightName = (run, round) => run.label || `自训 ${run.id.slice(0, 6)} · 第 ${round} 轮`;
  return { nodes, context, api, async tick() { if (timer) await timer(); } };
}

test("评估页按 trainingSizes 展示混训范围，逐局结果带棋盘尺寸", async () => {
  const run = {
    id: "mixmixmixmix", status: "finished", location: "local", completedRounds: 1,
    checkpointRound: 1, trainingSizes: [9, 10, 11, 12, 13, 14, 15],
    checkpoint: "training/mixmixmixmix-latest.pt",
    weights: [{ round: 1, rating: 1530 }],
    metrics: [{ round: 1, startRating: 1500 }],
  };
  const status = {
    status: "finished", runId: run.id, trainingSizes: [9, 10, 11, 12, 13, 14, 15],
    baseline: "内置第 200 轮", games: 12, totalGames: 12,
    wins: 8, draws: 2, losses: 2, scoreRate: 0.75, rating: 1530, elapsed: 12,
    randomWins: 10, randomDraws: 1, randomLosses: 1, randomScoreRate: 0.875,
    results: [
      { opening: 1, side: "black", result: "win", plies: 30, size: 9 },
      { opening: 2, side: "white", result: "draw", plies: 44, size: 15 },
    ],
    randomResults: [],
  };
  const f = fixture([run], status);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training-eval.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTrainingEvaluation(f.api, {
    uploaded() {}, setSeed() {}, openReport() {}, preparePlay() {},
  });
  view.update([run], run.id, 1);
  view.show("report");
  await f.tick();

  const resultTiles = tiles(f.nodes["checkpoint-eval-results"]);
  assert.equal(resultTiles.get("训练范围"), "9～15 路");
  assert.ok(!resultTiles.has("棋盘"));
  assert.match(f.nodes["checkpoint-eval-source"].textContent, /9～15 路/);
  assert.match(textOf(f.nodes["checkpoint-eval-games"]), /棋盘/);
  assert.match(textOf(f.nodes["checkpoint-eval-games"]), /9 路/);
  assert.match(textOf(f.nodes["checkpoint-eval-games"]), /15 路/);
});

test("开始模型评估后立即显示提交反馈", async () => {
  const run = {
    id: "mixmixmixmix", status: "finished", location: "local", completedRounds: 1,
    checkpointRound: 1, trainingSizes: [9, 15],
    checkpoint: "training/mixmixmixmix-latest.pt",
    weights: [{ round: 1, rating: 1530 }],
    metrics: [{ round: 1, startRating: 1500 }],
  };
  const status = { status: "finished", runId: run.id, trainingSizes: [9, 15],
    games: 12, totalGames: 12, results: [], randomResults: [] };
  let release;
  const api = async (endpoint, body) => {
    if (endpoint === "/api/training-evaluation" && body) {
      return new Promise(resolve => { release = resolve; });
    }
    if (endpoint.startsWith("/api/training-evaluation?")) return status;
    throw new Error("unexpected endpoint " + endpoint);
  };
  const f = fixture([run], status, api);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training-eval.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTrainingEvaluation(f.api, {
    uploaded() {}, setSeed() {}, openReport() {}, preparePlay() {},
  });
  view.update([run], run.id, 1);
  view.show("report");
  await f.tick();

  f.nodes["checkpoint-eval-start"].onclick();
  assert.equal(typeof release, "function");
  assert.equal(f.nodes["checkpoint-eval-start"].textContent, "正在提交评估…");
  assert.equal(f.nodes["checkpoint-eval-start"].disabled, true);
  assert.equal(f.nodes["checkpoint-eval-start"].attributes["aria-busy"], "true");
  assert.equal(f.nodes["checkpoint-eval-status"].textContent,
    "正在提交模型评估，等待评估服务响应…");
});

test("旧评估记录缺少 trainingSizes 时按单一 boardSize 兼容", async () => {
  const run = {
    id: "oldoldoldold", status: "finished", location: "local", completedRounds: 1,
    checkpointRound: 1, boardSize: 9,
    checkpoint: "training/oldoldoldold-latest.pt",
    weights: [{ round: 1, rating: 1400 }],
    metrics: [{ round: 1, startRating: 1400 }],
  };
  const status = {
    status: "finished", runId: run.id, boardSize: 9,
    baseline: "内置第 200 轮", games: 12, totalGames: 12,
    wins: 6, draws: 2, losses: 4, scoreRate: 0.58, rating: 1400, elapsed: 10,
    randomWins: 9, randomDraws: 1, randomLosses: 2, randomScoreRate: 0.79,
    results: [{ opening: 1, side: "black", result: "win", plies: 30 }],
    randomResults: [],
  };
  const f = fixture([run], status);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training-eval.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTrainingEvaluation(f.api, {
    uploaded() {}, setSeed() {}, openReport() {}, preparePlay() {},
  });
  view.update([run], run.id, 1);
  view.show("report");
  await f.tick();

  const resultTiles = tiles(f.nodes["checkpoint-eval-results"]);
  assert.equal(resultTiles.get("训练范围"), "9 路");
  assert.match(textOf(f.nodes["checkpoint-eval-games"]), /—/);
});
