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
    this.style = { setProperty() {} };
    this.classList = {
      _names: new Set(),
      toggle(name, force) {
        const on = force === undefined ? !this._names.has(name) : Boolean(force);
        if (on) this._names.add(name); else this._names.delete(name);
        return on;
      },
      contains(name) { return this._names.has(name); },
    };
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  createTHead() { const head = new Element("thead"); this.append(head); return head; }
  createTBody() { const body = new Element("tbody"); this.append(body); return body; }
  insertRow() { const row = new Element("tr"); this.append(row); return row; }
  insertCell() { const cell = new Element("td"); this.append(cell); return cell; }
  get cells() { return this.children; }
  setAttribute(name, value) { (this.attributes ||= {})[name] = String(value); }
  addEventListener(event, handler) { this["on" + event] = handler; }
  querySelectorAll() { return []; }
  focus() {}
  scrollIntoView() {}
  reportValidity() { return true; }
}

function optionValues(select) {
  return select.children.flatMap(child => child.name === "optgroup"
    ? child.children.map(option => option.value)
    : [child.value]);
}

function textOf(node) {
  return String(node?.textContent || "") + (node?.children || []).map(textOf).join("");
}

function tiles(host) {
  const table = host.children[0];
  return new Map((table?.children || []).map(tile => [
    tile.children[0]?.textContent, tile.children[1]?.textContent,
  ]));
}

function findAll(node, predicate, out = []) {
  if (!node) return out;
  if (predicate(node)) out.push(node);
  for (const child of node.children || []) findAll(child, predicate, out);
  return out;
}

function fixture(snapshot, runs = [], handler) {
  const nodes = {};
  const document = {
    getElementById: id => (nodes[id] ||= new Element(id)),
    createElement: tag => new Element(tag),
    createElementNS: (_namespace, tag) => new Element(tag),
  };
  let timer, request;
  const api = handler || (async (endpoint, body) => {
    if (body) request = { ...body };
    if (endpoint === "/api/training-reports") return { runs };
    if (endpoint === "/api/training") return snapshot;
    throw new Error("unexpected endpoint " + endpoint);
  });
  const context = vm.createContext({
    window: {}, document, api,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; },
  });
  return { nodes, context, api, get request() { return request; },
    async tick() { if (timer) await timer(); } };
}

test("报告待提交时不更新榜单，提交后可从历史和模型打开同一任务", async () => {
  const nodes = {};
  const document = {
    getElementById: id => (nodes[id] ||= new Element(id)),
    createElement: tag => new Element(tag),
    createElementNS: (_namespace, tag) => new Element(tag),
  };
  let timer, request;
  const run = { id: "abc123abcdef", status: "finished", metrics: [], completedRounds: 1,
    rounds: 1, weights: [{ round: 1, rating: 1280 }], location: "local" };
  const api = async (endpoint, body) => {
    if (body) request = { ...body };
    if (endpoint === "/api/training-reports") return { runs: request ? [run] : [] };
    return { phase: "finished", rounds: 1, runId: run.id, pending: !request,
      board: [], metrics: [], models: request ? [{ id: run.id + ":1", name: "自训模型",
        runId: run.id, round: 1, kind: "training", category: "自训模型", rating: 1280 }] : [] };
  };
  const context = vm.createContext({ window: {}, document, clearTimeout() {},
    setTimeout(callback) { timer = callback; } });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), context);
  const view = context.window.createQixiTraining(api);
  view.show("report");
  await timer();
  assert.equal(nodes["draft-review"].hidden, false);
  assert.equal(nodes["training-start"].disabled, true);
  assert.equal(nodes["experiment-list"].children.length, 0);
  assert.equal(nodes["ranking-list"].children.length, 0);
  await nodes["draft-submit"].onclick();
  assert.deepEqual(request, { action: "submit", runId: run.id });
  await timer();
  assert.equal(nodes["draft-review"].hidden, true);
  assert.equal(nodes["training-start"].disabled, false);
  for (const id of ["ranking-list", "experiment-list"]) {
    const table = nodes[id].children[0];
    assert.equal(table.children.length, 2);
    table.children[1].children.at(-1).children[0].onclick();
    assert.equal(nodes["run-report-select"].value, run.id);
  }
  const remove = id => nodes[id].children[0].children[1].children.at(-1).children.at(-1).onclick();
  context.window.confirm = () => false;
  await remove("ranking-list");
  assert.equal(request.action, "submit");
  context.window.confirm = message => message.includes("回收站");
  await remove("ranking-list");
  assert.deepEqual(request, { action: "deleteModel", runId: run.id, round: 1 });
  await timer();
  await remove("experiment-list");
  assert.deepEqual(request, { action: "deleteRun", runId: run.id });
});

test("从主导航进入报告时跟随当前训练，不被上次选择的历史任务粘住", async () => {
  const saved = {
    id: "abc123abcdef", status: "finished", completedRounds: 1, rounds: 1,
    metrics: [], weights: [{ round: 1, filename: "abc123abcdef-latest.pt", rating: 1280 }],
    checkpointRound: 1, checkpoint: "app/runs/local-training/abc123abcdef-latest.pt",
    location: "local",
  };
  const live = {
    phase: "running", runId: "def456abcdef", rounds: 3, round: 1, completedInRound: 0,
    games: 0, samples: 0, elapsed: 2, metrics: [{ round: 1, policy: 0.2, value: 0.1 }],
    board: [], boardSize: 13, ply: 0, last: null,
    trainingSizes: [9, 10, 11, 12, 13, 14, 15], gamesBySize: {}, learning: null,
  };
  const { nodes, context, tick } = fixture(live, [saved]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), context);
  const view = context.window.createQixiTraining(
    async endpoint => endpoint === "/api/training-reports" ? { runs: [saved] } : live);
  view.show("room");
  await tick();
  view.openCurrentReport();
  await tick();
  assert.equal(nodes["run-report-select"].value, "live");
  assert.equal(context.window.qixiWeightName(live, 1), "自训 第 1 轮 · 待评级");
});

test("网络训练进度按本轮累计显示，标明 epoch 且不随 epoch 重置", async () => {
  const snapshot = {
    phase: "running", rounds: 3, round: 2, completedInRound: 200, games: 400, samples: 20000,
    board: [], boardSize: 9, last: null, metrics: [], models: [], builtins: [], elapsed: 60,
    learning: { stage: "update", round: 2, epoch: 2, epochs: 32, batch: 63, batches: 243,
      roundBatch: 306, roundBatches: 7776, positions: 12000, gameTotal: 200, games: 200,
      targets: [1000, 500, 10500], replay: 500 },
    learner: { updates: 306, latestBatch: { round: 2, epoch: 2, epochs: 32, batch: 63,
      policy: 1.2, value: 0.5, gradNorm: 1.5, policyEntropy: 2.1 } },
  };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();
  const update = f.nodes["training-update"];
  const text = textOf(update);
  assert.match(text, /网络训练/);
  assert.match(text, /第 2 \/ 3 轮/);
  assert.match(text, /本轮累计 306 \/ 7776 批 · 4%/);
  assert.match(text, /第 2 \/ 32 epoch · 当前 epoch 63 \/ 243 批/);
  assert.match(text, /策略损失/);
  assert.match(text, /回放 500 个局面/);
  const progress = findAll(update, node => node.name === "progress");
  assert.equal(progress.length, 1);
  assert.equal(progress[0].max, 7776);
  assert.equal(progress[0].value, 306);
  assert.match(f.nodes["training-status"].textContent, /第 2 轮 · 正在更新网络 · 第 2 \/ 32 epoch · 63 \/ 243 批/);

  snapshot.learning = { ...snapshot.learning, batch: 64, roundBatch: 307 };
  snapshot.learner = { ...snapshot.learner, updates: 307,
    latestBatch: { ...snapshot.learner.latestBatch, batch: 64 } };
  await f.tick();
  assert.equal(findAll(update, node => node.name === "progress")[0].value, 307);

  snapshot.learning = { ...snapshot.learning, epoch: 3, batch: 1, roundBatch: 487 };
  snapshot.learner = { ...snapshot.learner, updates: 487,
    latestBatch: { ...snapshot.learner.latestBatch, epoch: 3, batch: 1 } };
  await f.tick();
  const next = findAll(update, node => node.name === "progress")[0].value;
  assert.ok(next > 307, "跨 epoch 后本轮累计进度应继续增加");
  assert.equal(next, 487);

  snapshot.learning = { ...snapshot.learning, stage: "update", round: 2,
    epoch: 2, epochs: 4, batch: 10, batches: 50, roundBatch: undefined, roundBatches: undefined };
  snapshot.learner = { ...snapshot.learner, latestBatch: { ...snapshot.learner.latestBatch,
    epoch: 2, epochs: 4, batch: 10 } };
  await f.tick();
  const fallback = findAll(update, node => node.name === "progress")[0];
  assert.equal(fallback.max, 200);
  assert.equal(fallback.value, 60);
  assert.match(textOf(update), /第 2 \/ 4 epoch · 当前 epoch 10 \/ 50 批/);

  snapshot.learning = { ...snapshot.learning, stage: "evaluate", epoch: 4, batch: 50,
    roundBatch: 200 };
  await f.tick();
  const evaluated = textOf(update);
  assert.match(evaluated, /参数更新已完成 200 \/ 200 批 · 100%/);
  assert.match(evaluated, /参数更新完成，正在评估模型/);
  assert.equal(findAll(update, node => node.name === "progress")[0].value, 200);
});

test("训练进入模型评估阶段后显示实时评估棋盘与胜负进度", async () => {
  const board = Array(81).fill(0);
  board[40] = 1;
  board[32] = -1;
  board[31] = 1;
  const snapshot = {
    phase: "running", rounds: 3, round: 1, completedInRound: 200, games: 200,
    samples: 16000, board, boardSize: 9, last: 31, ply: 3, gameId: "gate-4",
    metrics: [], models: [], builtins: [], elapsed: 80,
    learning: {
      stage: "evaluate", round: 1, gameTotal: 200, positions: 16000,
      batch: 243, batches: 243, epoch: 32, epochs: 32, roundBatch: 7776, roundBatches: 7776,
      evaluation: {
        phase: "gate", completed: 3, total: 24, wins: 2, draws: 0, losses: 1,
        game: {
          number: 4, opening: 2, side: "white", size: 9, last: 31, ply: 3,
          turn: "black", ended: false, result: null,
        },
      },
    },
  };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();

  assert.equal(f.nodes["room-training-eval"].hidden, false);
  assert.equal(f.nodes["room-training-eval-title"].textContent,
    "晋级对弈 · 第 4 / 24 局 · 9 路");
  assert.equal(f.nodes["room-training-eval-progress"].max, 24);
  assert.equal(f.nodes["room-training-eval-progress"].value, 3);
  assert.match(f.nodes["room-training-eval-meta"].textContent,
    /新权重执白.*开局 2.*第 3 手.*轮到黑方/);
  assert.match(f.nodes["room-training-eval-counts"].textContent,
    /实时战绩 2 胜 · 0 和 · 1 负/);
  assert.equal(f.nodes["room-training-eval-board"].hidden, false);
  assert.ok(f.nodes["room-training-eval-board"].children.length > 0);
  assert.equal(f.nodes["training-board-title"].textContent, "模型评估棋盘");
  assert.match(f.nodes["training-board-note"].textContent, /晋级对弈 · 第 4 \/ 24 局/);
  assert.match(textOf(f.nodes["training-update"]), /晋级对弈 3 \/ 24 局 · 2 胜 · 0 和 · 1 负/);

  snapshot.phase = "finished";
  snapshot.learning = { ...snapshot.learning, stage: "complete" };
  await f.tick();
  assert.equal(f.nodes["room-training-eval"].hidden, false);
  assert.equal(f.nodes["room-training-eval-empty"].hidden, true);
  assert.equal(f.nodes["training-board-title"].textContent, "模型评估棋盘");

  snapshot.phase = "idle";
  snapshot.learning = { ...snapshot.learning, stage: "prepare", evaluation: undefined };
  await f.tick();
  assert.equal(f.nodes["room-training-eval"].hidden, true);
  assert.equal(f.nodes["room-training-eval-empty"].hidden, true);
  assert.equal(f.nodes["training-board-title"].textContent, "自对弈棋盘");
});

test("逐轮结果默认跟随最新轮次，固定历史轮次后可回到最新", async () => {
  const run = {
    id: "abc123abcdef", status: "finished", rounds: 3, completedRounds: 2,
    games: 400, samples: 20000, elapsed: 60, location: "local",
    trainingSizes: [9, 15], gamesBySize: { "9": 100, "15": 300 },
    checkpointRound: 2, checkpoint: "app/runs/local-training/abc123abcdef-latest.pt",
    metrics: [
      { round: 1, policy: 0.5, value: 0.2, startRating: 1500, rating: 1516, accepted: true, match: "WWDDLL" },
      { round: 2, policy: 0.4, value: 0.1, startRating: 1500, rating: 1570, accepted: true, match: "WWWWDD" },
    ],
    weights: [{ round: 1, rating: 1516 }, { round: 2, rating: 1570 }],
  };
  const snapshot = { phase: "idle", rounds: 0, metrics: [], board: [], models: [], builtins: [] };
  const seen = [];
  const f = fixture(snapshot, [run]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {},
    (_runs, id, round) => seen.push([id, round]));
  view.show("report");
  await f.tick();
  const select = f.nodes["run-report-round"];
  const rows = () => findAll(f.nodes["run-growth"], node => node.name === "tbody")[0].children;
  assert.equal(select.value, "0");
  assert.equal(select.children[0].textContent, "跟随最新 · 第 2 轮");
  assert.equal(f.nodes["run-report-latest"].hidden, true);
  assert.equal(rows()[0].classList.contains("is-selected"), false);
  assert.equal(rows()[1].classList.contains("is-selected"), true);
  assert.equal(seen.at(-1)[1], 2);

  rows()[0].children[0].children[0].onclick();
  assert.equal(select.value, "1");
  assert.equal(f.nodes["run-report-latest"].hidden, false);
  assert.equal(rows()[0].classList.contains("is-selected"), true);
  assert.equal(rows()[1].classList.contains("is-selected"), false);
  assert.equal(seen.at(-1)[1], 1);

  f.nodes["run-report-latest"].onclick();
  assert.equal(select.value, "0");
  assert.equal(f.nodes["run-report-latest"].hidden, true);
  assert.equal(rows()[1].classList.contains("is-selected"), true);
  assert.equal(seen.at(-1)[1], 2);
});

test("实时训练完成新轮次后报告自动跟随最新，固定历史轮次时不被抢走", async () => {
  const snapshot = {
    phase: "running", runId: "live12345678", rounds: 3, round: 1, completedInRound: 200,
    games: 200, samples: 10000, elapsed: 30, board: [], boardSize: 9, last: null,
    trainingSizes: [9, 15], gamesBySize: {}, models: [], builtins: [],
    metrics: [{ round: 1, policy: 0.5, value: 0.2, startRating: 1500, rating: 1516,
      accepted: true, match: "WWDDLL" }],
  };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();
  const select = f.nodes["run-report-round"];
  const rows = () => findAll(f.nodes["run-growth"], node => node.name === "tbody")[0].children;
  assert.equal(select.value, "0");
  assert.equal(select.children[0].textContent, "跟随最新 · 第 1 轮");
  assert.equal(rows()[0].classList.contains("is-selected"), true);

  snapshot.round = 2;
  snapshot.metrics = [...snapshot.metrics, { round: 2, policy: 0.4, value: 0.1,
    startRating: 1500, rating: 1570, accepted: true, match: "WWWWDD" }];
  await f.tick();
  assert.equal(select.value, "0");
  assert.equal(select.children[0].textContent, "跟随最新 · 第 2 轮");
  assert.equal(rows()[1].classList.contains("is-selected"), true);

  select.value = "1";
  select.onchange();
  assert.equal(select.value, "1");
  assert.equal(f.nodes["run-report-latest"].hidden, false);
  assert.equal(rows()[0].classList.contains("is-selected"), true);

  snapshot.round = 3;
  snapshot.metrics = [...snapshot.metrics, { round: 3, policy: 0.3, value: 0.08,
    startRating: 1500, rating: 1601, accepted: true, match: "WWWWWD" }];
  await f.tick();
  assert.equal(select.value, "1");
  assert.equal(rows()[0].classList.contains("is-selected"), true);
  assert.equal(f.nodes["run-report-latest"].hidden, false);

  f.nodes["run-report-latest"].onclick();
  assert.equal(select.value, "0");
  assert.equal(rows()[2].classList.contains("is-selected"), true);
  assert.equal(select.children[0].textContent, "跟随最新 · 第 3 轮");
});

test("实时任务进行中优先使用实时快照，完成后切到包含权重的已保存记录", async () => {
  const live = {
    phase: "running", runId: "same12345678", rounds: 2, round: 2, completedInRound: 200,
    games: 400, samples: 20000, elapsed: 30, board: [], boardSize: 9, last: null,
    trainingSizes: [9, 15], gamesBySize: {}, models: [], builtins: [],
    metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1516, accepted: true },
      { round: 2, policy: 0.4, value: 0.1, elo: 1570, accepted: true }],
  };
  const stale = { id: "same12345678", status: "finished", rounds: 2, completedRounds: 1,
    location: "local", metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1516, accepted: true }],
    weights: [{ round: 1, rating: 1516 }], checkpoint: "app/runs/local-training/same12345678-latest.pt",
    trainingSizes: [9, 15], games: 200, samples: 10000, elapsed: 15 };
  const f = fixture(live, [stale]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();
  assert.equal(f.nodes["run-report-select"].value, "live");
  assert.equal(tiles(f.nodes["run-report-summary"]).get("完成轮数"), "2 / 2");
  assert.equal(f.nodes["run-report-round"].children[0].textContent, "跟随最新 · 第 2 轮");

  live.phase = "finished";
  stale.status = "finished";
  stale.completedRounds = 2;
  stale.metrics = [...live.metrics];
  stale.weights = [{ round: 1, rating: 1516 }, { round: 2, rating: 1570 }];
  await f.tick();
  assert.equal(f.nodes["run-report-select"].value, "same12345678");
  assert.equal(tiles(f.nodes["run-report-summary"]).get("完成轮数"), "2 / 2");
  assert.match(tiles(f.nodes["run-report-summary"]).get("保留模型"), /第 2 轮/);
});

test("全部未晋级时保留模型明确显示起始模型", async () => {
  const metrics = [31.3, 35.4, 37.5].map((rate, index) => ({
    round: index + 1, policy: 0.5, value: 0.2, startRating: 1694, elo: 1694,
    accepted: false, gateScoreRate: rate / 100,
  }));
  const run = {
    id: "rejectreject", status: "finished", rounds: 3, completedRounds: 3,
    location: "local", metrics, weights: [], checkpointRound: 0, checkpoint: "",
    seedName: "内置第 98 轮", seedRating: 1694, games: 600, samples: 48000,
    elapsed: 120, trainingSizes: [9, 15], gamesBySize: {},
  };
  const idle = { phase: "idle", rounds: 0, metrics: [], board: [], models: [], builtins: [] };
  const f = fixture(idle, [run]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();
  let summary = tiles(f.nodes["run-report-summary"]);
  assert.equal(summary.get("保留模型"), "起始模型 · 内置第 98 轮");
  assert.equal(summary.get("综合 Elo"), "1694 Elo");

  const pending = {
    ...run, phase: "finished", pending: true, runId: run.id, learner: { checkpointRound: 0 },
  };
  const live = fixture(pending);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), live.context);
  const liveView = live.context.window.createQixiTraining(live.api, () => {}, () => {});
  liveView.show("report");
  await live.tick();
  assert.match(live.nodes["draft-summary"].textContent, /保留起始模型 · 内置第 98 轮 · 1694 Elo/);
  assert.match(live.nodes["draft-notice"].textContent, /没有新权重晋级.*保留起始模型/);
});

test("开始训练后立即显示启动反馈", async () => {
  const idle = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null,
    metrics: [], games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null,
    models: [], builtins: [] };
  let release;
  const api = async (endpoint, body) => {
    if (endpoint === "/api/training" && body) {
      return new Promise(resolve => { release = resolve; });
    }
    if (endpoint === "/api/training") return idle;
    if (endpoint === "/api/training-reports") return { runs: [] };
    throw new Error("unexpected endpoint " + endpoint);
  };
  const f = fixture(idle, [], api);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();

  f.nodes["training-rounds"].value = "5";
  f.nodes["training-start"].onclick();
  assert.equal(typeof release, "function");
  assert.equal(f.nodes["training-start"].textContent, "正在启动…");
  assert.equal(f.nodes["training-start"].disabled, true);
  assert.equal(f.nodes["training-start"].attributes["aria-busy"], "true");
  assert.equal(f.nodes["room-gomoku-state"].textContent, "启动中");
  assert.equal(f.nodes["training-status"].textContent, "正在启动训练，等待训练服务响应…");
});

test("远程密码连接可选全部兼容模型，SSH 别名仅显示远端内置模型", async () => {
  const nodes = {};
  const document = {
    getElementById: id => (nodes[id] ||= new Element(id)),
    createElement: tag => new Element(tag),
    createElementNS: (_namespace, tag) => new Element(tag),
  };
  let timer;
  const snapshot = {
    phase: "idle", rounds: 0, games: 0, samples: 0, elapsed: 0,
    metrics: [], board: Array(81).fill(0), last: null, checkpoint: "", learning: null,
    builtins: [{ round: 20, rating: 1500, name: "内置第 20 轮", file: "round-00020.pt" }],
  };
  const api = async endpoint => {
    if (endpoint === "/api/training") return snapshot;
    if (endpoint === "/api/training-reports") return { runs: [] };
    throw new Error("unexpected endpoint " + endpoint);
  };
  const context = vm.createContext({
    window: {}, document, api,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), context);
  const view = context.window.createQixiTraining(api, () => {}, () => {});
  view.show("room");
  await timer();

  const seed = nodes["training-seed"];
  assert.equal(seed.disabled, false);
  assert.deepEqual(optionValues(seed), ["builtin:20"]);
  view.setRemote(true, "password");
  assert.equal(nodes["training-rounds"].max, "20");
  assert.equal(seed.disabled, false);
  assert.ok(optionValues(seed).includes("builtin:20"));

  view.setRemote(true, "alias");
  assert.equal(seed.disabled, false);
  assert.deepEqual(optionValues(seed), ["builtin:20"]);
  assert.match(seed.title, /远端内置模型.*密码连接/);
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 连续混训");
  Object.assign(snapshot, { phase: "running", compute: "gpu-host" });
  await timer();
  view.setRemote(false);
  assert.equal(nodes["training-rounds"].max, "100");
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 连续混训");
  snapshot.compute = "本机";
  await timer();
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 连续混训");
});

test("所有新训练请求统一使用连续混训，不再发送单一 boardSize", async () => {
  const builtin = { id: "builtin:200", key: "builtin:200", seedKey: "builtin:200",
    kind: "builtin", category: "内置模型", name: "内置第 200 轮", round: 200,
    rating: 1500, boardSize: 9, sizes: [9, 15], seedable: true, playable: true };
  const snapshot = { phase: "idle", rounds: 0, round: 0, completedInRound: 0,
    profileId: "gomoku-mixed-v1", trainingSizes: [], playableSizes: [9, 15],
    boardSize: 0, board: [], last: null, metrics: [], games: 0, samples: 0, elapsed: 0,
    gamesBySize: {}, checkpoint: "", learning: null, models: [builtin], builtins: [builtin] };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();

  const markup = fs.readFileSync(path.join(__dirname, "../app/ui/index.html"), "utf8");
  assert.ok(!markup.includes("training-board-size"));
  assert.ok(!markup.includes("report-board-size"));
  assert.match(markup,
    /id="training-rounds"[^>]*min="5"[^>]*max="100"[^>]*step="5"[^>]*value="5"/);
  f.nodes["training-rounds"].value = "5";
  f.nodes["training-seed"].value = "builtin:200";
  await f.nodes["training-start"].onclick();
  assert.deepEqual(f.request, { action: "start", rounds: 5,
    profileId: "gomoku-continuous-v1", builtin: 200 });
  assert.ok(!("boardSize" in f.request));
});

test("连续混训默认使用第44轮，快速模拟仍走同一链路", async () => {
  const builtin = { id: "builtin:44", key: "builtin:44", seedKey: "builtin:44",
    kind: "builtin", category: "内置模型", name: "自训 · 第44轮", round: 44,
    rating: 1854, boardSize: null, sizes: [9, 15], seedable: true, playable: true };
  const f = fixture({ phase: "idle", board: [], metrics: [], rounds: 0,
    models: [builtin], builtins: [builtin] });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();
  f.nodes["training-simulation"].checked = true;
  f.nodes["training-rounds"].value = "100";
  assert.equal(f.nodes["training-seed"].value, "builtin:44");
  assert.equal(f.nodes["training-simulation"].disabled, false);
  await f.nodes["training-start"].onclick();
  assert.deepEqual(f.request, { action: "start", rounds: 100,
    profileId: "gomoku-continuous-v1", builtin: 44, simulation: true });
});

test("快速模拟在远程仍保留，仅在勾选时提交模拟参数", async () => {
  const f = fixture({ phase: "idle", board: [], metrics: [], rounds: 0, models: [] });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();
  f.nodes["training-rounds"].value = "100";
  view.setRemote(true, "password");
  assert.equal(f.nodes["training-simulation"].disabled, false);
  assert.equal(f.nodes["training-rounds"].max, "20");
  assert.equal(f.nodes["training-rounds"].value, "20");
  f.nodes["training-simulation"].checked = true;
  f.nodes["training-rounds"].value = "10";
  f.nodes["training-seed"].value = "builtin:200";
  await f.nodes["training-start"].onclick();
  assert.deepEqual(f.request, { action: "start", rounds: 10,
    profileId: "gomoku-continuous-v1", builtin: 200, simulation: true });
});

test("棋盘随当前观察局渲染 9、13、15 路并展示混训进度分区", async () => {
  const snapshot = {
    phase: "running", profileId: "gomoku-mixed-v1",
    trainingSizes: [9, 10, 11, 12, 13, 14, 15], playableSizes: [9, 15],
    rounds: 10, round: 3, completedInRound: 62, games: 187, samples: 12345,
    gameId: "3-74", ply: 28, boardSize: 9, board: Array(81).fill(0), last: 0,
    gamesBySize: { "9": 12, "10": 2, "11": 0, "12": 3, "13": 4, "14": 7, "15": 31 },
    metrics: [], elapsed: 90, checkpoint: "", models: [], builtins: [],
    learning: { stage: "selfplay", round: 3, games: 62, gameTotal: 100, positions: 1000,
      batches: 0, batch: 0, targets: [10, 2, 50] },
  };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();

  const label = () => f.nodes["training-board"].children[0].attributes["aria-label"];
  const gridLines = () => f.nodes["training-board"].children[0].children
    .filter(child => child.name === "path").length;
  assert.match(label(), /^9 路/);
  assert.equal(gridLines(), 9);
  assert.match(f.nodes["training-details"].textContent, /第 3 \/ 10 轮/);
  assert.match(f.nodes["training-details"].textContent, /本轮 62 \/ 100 局/);
  assert.match(f.nodes["training-details"].textContent, /9 路 12 局/);
  assert.match(f.nodes["training-details"].textContent, /15 路 31 局/);
  assert.match(f.nodes["training-details"].textContent, /阶段 自对弈/);
  assert.equal(f.nodes["training-progress"].max, 10);
  assert.ok(Math.abs(f.nodes["training-progress"].value - 2.62) < 1e-9);

  snapshot.boardSize = 15;
  snapshot.board = Array(225).fill(0);
  snapshot.gameId = "3-80";
  await f.tick();
  assert.match(label(), /^15 路/);
  assert.equal(gridLines(), 15);

  snapshot.boardSize = 13;
  snapshot.board = Array(169).fill(0);
  snapshot.gameId = "3-81";
  await f.tick();
  assert.match(label(), /^13 路/);
  assert.equal(gridLines(), 13);
  assert.match(f.nodes["training-details"].textContent, /当前观察 13 路 · 第 28 手/);
});

test("搜索快照展示下一手候选，并兼容旧版上一手数据", async () => {
  const snapshot = {
    phase: "running", trainingSizes: [9, 15], rounds: 2, round: 1,
    completedInRound: 10, games: 10, samples: 100, boardSize: 13,
    board: Array(169).fill(0), gameId: "1-11", ply: 6, metrics: [],
    gamesBySize: { "9": 4, "15": 6 }, checkpoint: "", models: [], builtins: [],
    learning: { stage: "selfplay", round: 1, games: 10, gameTotal: 100,
      positions: 100, batches: 0, batch: 0, targets: [1, 1, 8] },
  };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();

  const trace = f.nodes["training-trace"];
  assert.match(textOf(trace), /等待首个自对弈搜索快照/);
  assert.doesNotMatch(textOf(trace), /分析中/);
  assert.ok(trace.children.every(child => child.name !== "table"));

  [1, -1, 1, -1, 1, -1].forEach((stone, index) => { snapshot.board[index] = stone; });
  snapshot.learning = { ...snapshot.learning, example: { kind: "next", move: null, ply: 6, turn: 1,
    value: 0.2, target: null, visits: 10,
    candidates: [{ move: 6, prior: 0.6, visits: 6 }, { move: 7, prior: 0.4, visits: 4 }] } };
  await f.tick();
  assert.match(textOf(trace), /G1/);
  assert.match(textOf(trace), /H1/);
  assert.match(textOf(trace), /下一手候选/);
  assert.match(textOf(trace), /访问占比/);
  snapshot.gameId = "1-37";
  await f.tick();
  assert.match(textOf(trace), /第 38 局 · 第 7 手/);
  assert.doesNotMatch(textOf(trace), /实下/);

  snapshot.last = 5;
  snapshot.learning = { ...snapshot.learning, example: { ply: 6, move: 5, turn: -1,
    value: 0.1, target: null, visits: 10,
    candidates: [{ move: 5, prior: 0.6, visits: 6 }, { move: 6, prior: 0.4, visits: 4 }] } };
  await f.tick();
  assert.match(textOf(trace), /候选点/);
  assert.match(textOf(trace), /策略目标/);
  assert.doesNotMatch(textOf(trace), /下一手候选/);
});

test("模型榜单保持单一综合排序且名称不带路数后缀", async () => {
  const catalog = [
    { id: "anchor:random", key: "", seedKey: "", kind: "anchor", category: "基准",
      name: "随机落子基准 · 1000 Elo", rating: 1000, boardSize: null, sizes: [9, 15] },
    { id: "builtin:200", key: "builtin:200", seedKey: "builtin:200", kind: "builtin",
      category: "内置模型", name: "自训 2026-12-12 09:52 · 1500 Elo", round: 200, rating: 1500,
      boardSize: 9, sizes: [9, 15], seedable: true, playable: true },
    { id: "aaaaaaaaaaaa:1", key: "aaaaaaaaaaaa:1", seedKey: "aaaaaaaaaaaa:1", kind: "training",
      category: "自训模型", name: "自训 2026-12-14 16:38 · 1600 Elo", runId: "aaaaaaaaaaaa", round: 1,
      rating: 1600, boardSize: null, sizes: [9, 15], seedable: true, playable: true, evaluable: true },
    { id: "bbbbbbbbbbbb:1", key: "bbbbbbbbbbbb:1", seedKey: "bbbbbbbbbbbb:1", kind: "training",
      category: "自训模型", name: "自训 2026-12-14 16:38 · 待评级", runId: "bbbbbbbbbbbb", round: 1,
      rating: null, boardSize: null, sizes: [9, 15], seedable: true, playable: true, evaluable: true },
    { id: "cccccccccccc:1", key: "cccccccccccc:1", seedKey: "cccccccccccc:1", kind: "training",
      category: "自训模型", name: "自训 2026-12-14 16:38 · 1400 Elo", runId: "cccccccccccc", round: 1,
      rating: 1400, boardSize: 9, sizes: [9], seedable: true, playable: true, evaluable: true },
  ];
  const snapshot = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null,
    metrics: [], games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null,
    models: catalog, builtins: catalog.filter(item => item.kind === "builtin") };
  const f = fixture(snapshot);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();

  const table = f.nodes["ranking-list"].children[0];
  const header = table.children[0];
  const rows = table.children.slice(1);
  assert.match(textOf(header), /综合 Elo/);
  assert.doesNotMatch(textOf(header), /棋盘/);
  assert.equal(rows.length, 4);
  assert.deepEqual(rows.map(row => row.children[0].textContent),
    ["自训 2026-12-14 16:38 · 1600 Elo", "自训 2026-12-12 09:52 · 1500 Elo",
      "自训 2026-12-14 16:38 · 1400 Elo", "自训 2026-12-14 16:38 · 待评级"]);
  assert.deepEqual(rows.map(row => row.children[2].textContent),
    ["1600 Elo", "1500 Elo", "1400 Elo", "待评级"]);
  assert.ok(rows.every(row => !/(9|15)\s*路/.test(row.children[0].textContent)));
  assert.match(textOf(f.nodes["model-leaders"]), /自训 2026-12-14 16:38 · 1600 Elo/);
  assert.doesNotMatch(textOf(f.nodes["model-leaders"]), /9 路和 15 路分开/);
  assert.ok(optionValues(f.nodes["training-seed"]).includes("aaaaaaaaaaaa:1"));
  assert.ok(optionValues(f.nodes["training-seed"]).includes("bbbbbbbbbbbb:1"));
  assert.ok(!optionValues(f.nodes["training-seed"]).includes("cccccccccccc:1"));
  assert.equal(f.nodes["model-catalog-body"], undefined);
});

test("加入对弈失败时在模型操作区显示原因并同步训练室提示", async () => {
  const run = { id: "aaaaaaaaaaaa", status: "finished", metrics: [], completedRounds: 1,
    rounds: 1, weights: [{ round: 1, rating: 1600 }], location: "remote" };
  const model = { id: "aaaaaaaaaaaa:1", key: "aaaaaaaaaaaa:1", seedKey: "aaaaaaaaaaaa:1",
    kind: "training", category: "自训模型", name: "自训 aaaaaa · 第 1 轮", runId: "aaaaaaaaaaaa",
    round: 1, rating: 1600, boardSize: null, sizes: [9, 15],
    seedable: true, playable: true, evaluable: true };
  const snapshot = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null,
    metrics: [], games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null,
    models: [model], builtins: [] };
  const f = fixture(snapshot, [run]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {}, {
    prepareModelPlay: async () => { throw new Error("请等当前对局或分析结束后再导入。"); },
  });
  view.show("report");
  await f.tick();

  const buttons = findAll(f.nodes["ranking-list"], node => node.textContent === "加入对弈");
  assert.equal(buttons.length, 1);
  await buttons[0].onclick();
  assert.equal(f.nodes["ranking-action-status"].hidden, false);
  assert.match(textOf(f.nodes["ranking-action-status"]), /请等当前对局或分析结束后再导入/);
  assert.equal(f.nodes["model-catalog-status"], undefined);
});

test("旧报告缺少 trainingSizes 和 gamesBySize 时按 9 路兼容", async () => {
  const run = { id: "oldoldoldold", status: "finished", boardSize: 9, rounds: 1,
    completedRounds: 1, games: 100, samples: 8100, elapsed: 12, location: "local",
    startedAt: "2026-12-13T10:00:00Z", finishedAt: "2026-12-13T10:01:00Z",
    metrics: [{ round: 1, policy: 0.5, value: 0.2, startRating: 1500, rating: 1510,
      accepted: true, match: "WWDDLL" }],
    weights: [{ round: 1, rating: 1510, filename: "oldoldoldold-latest.pt" }],
    checkpoint: "training/oldoldoldold-latest.pt", manifest: "training/oldoldoldold-result.json" };
  const snapshot = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null,
    metrics: [], games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null,
    models: [], builtins: [] };
  const f = fixture(snapshot, [run]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();

  const summary = tiles(f.nodes["run-report-summary"]);
  assert.equal(summary.get("训练范围"), "9 路");
  assert.equal(summary.get("完成轮数"), "1 / 1");
  assert.equal(summary.get("总局数"), "100");
  assert.equal(summary.get("总样本"), "8100");
  const fields = new Map();
  const fileNodes = f.nodes["run-report-files"].children;
  for (let index = 0; index < fileNodes.length; index += 2) {
    fields.set(fileNodes[index].textContent, fileNodes[index + 1].textContent);
  }
  assert.equal(fields.get("各尺寸局数"), "9 路 100 局");
  assert.equal(f.nodes["experiment-list"].children[0].children[1].children[2].textContent, "9 路");
});

test("训练进度、概览和报告明确区分本机 CPU、本机 CUDA 与远程 GPU", async () => {
  const remoteRun = {
    id: "remotegpu001", status: "finished", boardSize: 9, rounds: 1, completedRounds: 1,
    games: 20, samples: 500, elapsed: 60, compute: "region-42", location: "local",
    retrieved: true, metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1540,
      diagnostics: { device: "cuda" } }],
    weights: [{ round: 1, rating: 1540 }],
  };
  const localRun = {
    id: "localcpu0001", status: "finished", boardSize: 9, rounds: 1, completedRounds: 1,
    games: 20, samples: 500, elapsed: 60, compute: "本机", location: "local",
    metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1500,
      diagnostics: { device: "cpu" } }],
    weights: [{ round: 1, rating: 1500 }],
  };
  const legacyRun = {
    id: "legacy000001", status: "finished", boardSize: 9, rounds: 1, completedRounds: 1,
    games: 20, samples: 500, elapsed: 60, compute: "本机", location: "local",
    metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1500 }],
    weights: [{ round: 1, rating: 1500 }],
  };
  const live = {
    phase: "finished", runId: "live00000001", rounds: 1, round: 1, completedInRound: 20,
    games: 20, samples: 500, elapsed: 60, compute: "region-42", board: [], boardSize: 9,
    last: null, trainingSizes: [9], gamesBySize: { "9": 20 },
    metrics: [{ round: 1, policy: 0.5, value: 0.2, elo: 1540,
      diagnostics: { device: "cuda" } }],
    learner: { device: "cuda" }, models: [], builtins: [],
  };
  const f = fixture(live, [remoteRun, localRun, legacyRun]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("room");
  await f.tick();
  assert.match(f.nodes["training-details"].textContent, /远程 GPU · region-42 · CUDA/);

  view.openCurrentReport();
  await f.tick();
  assert.equal(tiles(f.nodes["run-report-summary"]).get("计算设备"), "远程 GPU · region-42 · CUDA");
  assert.match(textOf(f.nodes["experiment-list"]), /远程 GPU · region-42 · CUDA/);

  view.selectSavedRun(localRun.id);
  assert.equal(tiles(f.nodes["run-report-summary"]).get("计算设备"), "本机 CPU");

  view.selectSavedRun(legacyRun.id);
  assert.equal(tiles(f.nodes["run-report-summary"]).get("计算设备"), "本机 · 设备未记录");
});

test("混训报告顶部展示综合评级的完整汇总，分区局数放在详情", async () => {
  const run = { id: "mixmixmixmix", status: "finished",
    trainingSizes: [9, 10, 11, 12, 13, 14, 15], profileId: "gomoku-mixed-v1",
    rounds: 2, completedRounds: 2, games: 200, samples: 20000, elapsed: 30,
    gamesBySize: { "9": 12, "10": 2, "11": 3, "12": 3, "13": 4, "14": 7, "15": 169 },
    location: "local", startedAt: "2026-12-13T10:00:00Z", finishedAt: "2026-12-13T10:01:00Z",
    metrics: [
      { round: 1, policy: 0.5, value: 0.2, startRating: 1500, rating: 1510, accepted: true, match: "WWDDLL" },
      { round: 2, policy: 0.4, value: 0.1, startRating: 1500, rating: 1530, accepted: true, match: "WWWWDD",
        selfPlay: { blackWins: 82, whiteWins: 9, draws: 9, averagePlies: 21.5, healthy: false,
          uniqueGames: 96, duplicateGames: 4, uniqueOpenings: 84, openingDiversity: 0.84,
          bySize: { "15": { blackWins: 82, whiteWins: 9, draws: 9, positions: 1800,
            uniqueGames: 96, duplicateGames: 4 } } } },
    ],
    weights: [{ round: 1, rating: 1510, filename: "mixmixmixmix-r1.pt" },
      { round: 2, rating: 1530, filename: "mixmixmixmix-latest.pt" }],
    checkpoint: "training/mixmixmixmix-latest.pt", manifest: "training/mixmixmixmix-result.json",
    seedName: "内置第 200 轮" };
  const snapshot = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null,
    metrics: [], games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null,
    models: [], builtins: [] };
  const f = fixture(snapshot, [run]);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), f.context);
  const view = f.context.window.createQixiTraining(f.api, () => {}, () => {});
  view.show("report");
  await f.tick();

  const summary = tiles(f.nodes["run-report-summary"]);
  assert.equal(summary.get("训练范围"), "9～15 路");
  assert.equal(summary.get("保留模型"), "自训 2026-12-13 18:01 · 1530 Elo");
  assert.equal(summary.get("综合 Elo"), "1530 Elo");
  assert.equal(summary.get("完成轮数"), "2 / 2");
  assert.equal(summary.get("总轮数"), "2");
  assert.equal(summary.get("总局数"), "200");
  assert.equal(summary.get("总样本"), "20000");
  assert.equal(summary.get("耗时"), "30 秒");
  const fileNodes = f.nodes["run-report-files"].children;
  const games = fileNodes.find(node => node.textContent === "各尺寸局数");
  assert.ok(games);
  assert.match(fileNodes[fileNodes.indexOf(games) + 1].textContent, /9 路 12 局/);
  assert.match(fileNodes[fileNodes.indexOf(games) + 1].textContent, /15 路 169 局/);
  assert.match(textOf(f.nodes["run-growth"]), /82 \/ 9 \/ 9/);
  assert.match(textOf(f.nodes["run-growth"]), /21\.5/);
  assert.match(textOf(f.nodes["run-growth"]), /96 \/ 4/);
  assert.doesNotMatch(textOf(f.nodes["run-growth"]), /偏斜/);
  assert.equal(f.nodes["experiment-list"].children[0].children[1].children[2].textContent, "9～15 路");
});

test("对弈入口默认 15 路并记住最近一次正式五子棋尺寸", () => {
  const source = fs.readFileSync(path.join(__dirname, "../app/ui/desk.js"), "utf8");
  const start = source.indexOf("window.qixiGomokuPlaySize = {");
  const end = source.indexOf("\n};", start) + 3;
  assert.ok(start >= 0 && end > start, "找不到五子棋尺寸记忆逻辑");
  const stored = new Map();
  const context = vm.createContext({ window: { localStorage: {
    getItem: key => stored.has(key) ? stored.get(key) : null,
    setItem: (key, value) => stored.set(key, value),
  } } });
  vm.runInContext(`"use strict";\n${source.slice(start, end)}`, context);
  const helper = context.window.qixiGomokuPlaySize;
  assert.equal(helper.read(), 15);
  assert.equal(helper.type(), "gomoku15");
  helper.remember(9);
  assert.equal(helper.read(), 9);
  assert.equal(helper.type(), "gomoku");
  helper.remember(15);
  assert.equal(helper.read(), 15);
  helper.remember(12);
  assert.equal(helper.read(), 15);
  assert.match(source, /prepareTrainingPlay[\s\S]*?window\.qixiGomokuPlaySize\.type\(\)/);
  assert.match(source, /prepareCatalogPlay[\s\S]*?window\.qixiGomokuPlaySize\.type\(\)/);
  assert.match(source, /draft = \{ type: window\.qixiGomokuPlaySize\.type\(\)/);
  assert.match(source, /const type = window\.qixiGomokuPlaySize\.type\(\);/);
  assert.match(source, /qixiGomokuPlaySize\.remember\(type === "gomoku15" \? 15 : 9\)/);
});
