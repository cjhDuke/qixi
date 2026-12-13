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
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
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

test("密码型远程可以选择起始模型，SSH 别名模式仍保持禁用", async () => {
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
  view.setRemote(true, "password");
  assert.equal(seed.disabled, false);
  assert.ok(optionValues(seed).includes("builtin:20"));

  view.setRemote(true, "alias");
  assert.equal(seed.disabled, true);
  assert.deepEqual(optionValues(seed), [""]);
  assert.match(seed.title, /密码连接/);
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 自对弈训练");
  Object.assign(snapshot, { phase: "running", compute: "gpu-host" });
  await timer();
  view.setRemote(false);
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 远程训练");
  snapshot.compute = "本机";
  await timer();
  assert.equal(nodes["room-gomoku-title"].textContent, "五子棋 · 本地训练");
});

test("训练报告和模型榜单按 9 路与 15 路分开", async () => {
  const nodes = {};
  const document = {
    getElementById: id => (nodes[id] ||= new Element(id)),
    createElement: tag => new Element(tag),
    createElementNS: (_namespace, tag) => new Element(tag),
  };
  let timer;
  const runs = [
    { id: "aaaaaaaaaaaa", status: "finished", boardSize: 9, completedRounds: 1, rounds: 1,
      metrics: [], weights: [{ round: 1, rating: 1400 }], location: "local", finishedAt: "2026-12-13T10:00:00Z" },
    { id: "bbbbbbbbbbbb", status: "finished", boardSize: 15, completedRounds: 1, rounds: 1,
      metrics: [], weights: [{ round: 1, rating: 1600 }], location: "local", finishedAt: "2026-12-13T11:00:00Z" },
  ];
  const catalog = [
    { id: "builtin:200", key: "builtin:200", seedKey: "builtin:200", kind: "builtin",
      category: "内置模型", name: "内置第 200 轮", round: 200, rating: 1500, boardSize: 9,
      sizes: [9, 15], seedable: true, playable: true },
    { id: "aaaaaaaaaaaa:1", key: "aaaaaaaaaaaa:1", seedKey: "aaaaaaaaaaaa:1", kind: "training",
      category: "自训模型", name: "自训 aaaaaa · 第 1 轮", runId: "aaaaaaaaaaaa", round: 1,
      rating: 1400, boardSize: 9, sizes: [9], seedable: true, playable: true, evaluable: true },
    { id: "bbbbbbbbbbbb:1", key: "bbbbbbbbbbbb:1", seedKey: "bbbbbbbbbbbb:1", kind: "training",
      category: "自训模型", name: "自训 bbbbbb · 第 1 轮", runId: "bbbbbbbbbbbb", round: 1,
      rating: 1600, boardSize: 15, sizes: [15], seedable: true, playable: true, evaluable: true },
  ];
  const snapshot = { phase: "idle", rounds: 0, boardSize: 0, board: [], last: null, metrics: [],
    games: 0, samples: 0, elapsed: 0, checkpoint: "", learning: null, models: catalog,
    builtins: catalog.filter(item => item.kind === "builtin") };
  const api = async endpoint => {
    if (endpoint === "/api/training") return snapshot;
    if (endpoint === "/api/training-reports") return { runs };
    throw new Error("unexpected endpoint " + endpoint);
  };
  const context = vm.createContext({
    window: {}, document, api,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../app/ui/training.js"), "utf8"), context);
  const view = context.window.createQixiTraining(api, () => {}, () => {});
  view.show("report");
  await timer();

  const experimentRows = () => nodes["experiment-list"].children[0].children.slice(1);
  const modelRows = () => nodes["ranking-list"].children[0].children.slice(1);
  assert.equal(experimentRows().length, 1);
  assert.equal(experimentRows()[0].children[2].textContent, "9 路");
  assert.ok(modelRows().every(row => !row.children[0].textContent.includes("bbbbbb")));

  nodes["report-board-size"].value = "15";
  nodes["report-board-size"].onchange();
  assert.equal(experimentRows().length, 1);
  assert.equal(experimentRows()[0].children[2].textContent, "15 路");
  assert.ok(modelRows().every(row => !row.children[0].textContent.includes("aaaaaa")));
  assert.ok(optionValues(nodes["training-seed"]).includes("bbbbbbbbbbbb:1"));
  assert.ok(!optionValues(nodes["training-seed"]).includes("aaaaaaaaaaaa:1"));
});
