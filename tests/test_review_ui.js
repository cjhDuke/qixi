"use strict";

// 在 Node 中执行正式棋盘脚本和复盘控制器，避免启动应用或后台进程。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(tag = "div", texts = []) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.textContent = "";
    this.value = "";
    this.width = 1184;
    this.height = 1184;
    this.tabIndex = 0;
    this.texts = texts;
    this.classes = new Set();
    this.classList = { toggle: (name, force) => {
      if (force === undefined) force = !this.classes.has(name);
      if (force) this.classes.add(name); else this.classes.delete(name);
      return force;
    }};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(name, listener) { (this.listeners[name] ||= []).push(listener); }
  dispatch(name, event = {}) {
    return Promise.all((this.listeners[name] || []).map(listener => listener({
      currentTarget: this, preventDefault() {}, ...event,
    })));
  }
  matches(selector) { return selector === ":focus-visible" && Boolean(this.focusVisible); }
  focus() { this.dispatch("focus"); }
  getBoundingClientRect() { return { left: 0, top: 0, width: this.width, height: this.height }; }
  getContext() {
    const texts = this.texts;
    const gradient = { addColorStop() {} };
    const methods = {
      createLinearGradient: () => gradient,
      createRadialGradient: () => gradient,
      fillText: text => texts.push(String(text)),
    };
    return new Proxy(methods, {
      get: (target, key) => key in target ? target[key] : () => {},
      set: (target, key, value) => { target[key] = value; return true; },
    });
  }
}

function source(name) {
  return fs.readFileSync(path.join(__dirname, "../app/ui", name), "utf8");
}

test("复盘快捷键仅在棋盘页面生效，打开弹窗后不操作底层棋局", () => {
  const script = source("desk.js");
  const start = script.indexOf('window.addEventListener("keydown"');
  const end = script.indexOf("\nif (session)", start);
  assert.ok(start >= 0 && end > start);
  let press, modal = false;
  const calls = [];
  const context = {
    window: { addEventListener: (_, handler) => { press = handler; } },
    document: { activeElement: null, querySelector: () => modal },
    byId: () => ({}), state: { canPrevious: true, canUndo: true },
    actions: { previous: () => calls.push("previous"), undo: () => calls.push("undo") },
    draft: null, recordLibraryOpen: false, mistakeBookOpen: false, puzzleBankOpen: false,
    notice: null, branchDeleteTarget: null, mainView: "play",
  };
  vm.runInNewContext(script.slice(start, end), context);
  const previous = { key: "ArrowLeft", preventDefault() {} };
  press(previous);
  press({ key: "z", ctrlKey: true, preventDefault() {} });
  press({ ...previous, defaultPrevented: true });
  for (const view of ["training", "contribute", "report"]) {
    context.mainView = view;
    press(previous);
  }
  context.mainView = "play";
  modal = true;
  press({ key: "Escape" });
  press(previous);
  assert.deepEqual(calls, ["previous", "undo"]);
});

test("开始错题和残局练习都会返回棋盘页面", async () => {
  const script = source("desk.js");
  for (const name of ["startMistake", "startPuzzle"]) {
    const start = script.indexOf(`async function ${name}(`);
    const end = script.indexOf("\n}", start);
    assert.ok(start >= 0 && end > start);
    const context = {
      mainView: "report", state: { mode: "practice" }, runAction: async () => true,
      mistakeBookOpen: true, puzzleBankOpen: true, render() {}, byId: () => null,
      window: { scrollTo() {} },
    };
    await vm.runInNewContext(`"use strict";\n${script.slice(start, end + 2)}\n${name}("sample")`, context);
    assert.equal(context.mainView, "play");
    assert.equal(name === "startMistake" ? context.mistakeBookOpen : context.puzzleBankOpen, false);
  }
});

test("正式复盘页保留推荐变化并移除重复的教练提示模块", () => {
  const html = source("index.html");
  assert.match(html, /id="variation-review"/);
  assert.match(html, /id="continuous-analysis"/);
  assert.doesNotMatch(html, /id="review-coach"/);
  assert.doesNotMatch(html, /id="review-hint"/);
});

test("对弈和复盘在页面顶部标注模型名，不再在侧栏底部重复", () => {
  const html = source("index.html");
  const head = html.slice(html.indexOf('<div class="page-head">'), html.indexOf('<div class="workspace">'));
  assert.match(head, /id="model-label"/);
  assert.doesNotMatch(html, /id="summary-opponent"/);
  const desk = source("desk.js");
  assert.match(desk, /byId\("model-label"\)/);
  assert.match(desk, /state\.modelLabel/);
});

test("五子棋新局从围棋切换时默认选中强档模型", () => {
  const script = source("desk.js");
  const start = script.indexOf("function preferredOpponent(");
  const end = script.indexOf("\n}", start) + 2;
  assert.ok(start >= 0 && end > start);
  const context = {
    state: {
      modelDebug: { weights: { go: "KataGo", gomoku: "跟随开局选择" } },
      defaultOpponents: { gomoku15: "自训 · 第3轮" },
    },
  };
  const sandbox = { ...context, result: "" };
  vm.runInNewContext(`${script.slice(start, end)}\nresult = preferredOpponent("gomoku15", "KataGo", ["初级 · 第20轮", "自训 · 第3轮"]);`, sandbox);
  assert.equal(sandbox.result, "自训 · 第3轮");
});

function boardFixture() {
  const texts = [];
  const board = new Element("canvas", texts);
  const document = { createElement: tag => new Element(tag, texts) };
  const window = {};
  const context = vm.createContext({ window, document, getComputedStyle: () => ({ getPropertyValue: () => "" }) });
  vm.runInContext(source("board.js"), context);
  const moves = [];
  const hovers = [];
  const view = window.createQixiBoard(board, point => moves.push(point), point => hovers.push(point));
  return { board, view, moves, hovers, texts };
}

function boardState() {
  return {
    size: 9, board: Array(81).fill(0), mode: "review", turn: 1, marks: [], dead: [], pv: [],
    movePoints: [], candidates: [], reviewCandidates: [],
  };
}

test("五子棋落子先即时显示，服务端失败时回滚", async () => {
  const script = source("desk.js");
  const start = script.indexOf("function boardPointLabel(");
  const end = script.indexOf("\nlet variationHover", start);
  assert.ok(start >= 0 && end > start, "找不到五子棋即时落子逻辑");
  const base = {
    game: "gomoku15", size: 15, board: Array(225).fill(0), mode: "play", side: "执黑",
    turn: 1, moves: 0, total: 0, ended: false,
  };
  let finish;
  let renders = 0;
  const context = vm.createContext({
    boardColumns: "ABCDEFGHJKLMNOPQRST",
    state: base,
    pending: false,
    session: "test-session",
    render: () => { renders += 1; },
    runAction: () => new Promise(resolve => { finish = resolve; }),
    window: { QixiSound: { playStone() {} } },
  });
  vm.runInContext(script.slice(start, end), context);
  const pendingMove = context.placePoint(112);
  assert.equal(context.state.board[112], 1);
  assert.equal(context.state.moves, 1);
  assert.equal(context.state.last, 112);
  assert.equal(context.state.lastLabel, "H8");
  assert.equal(context.state.turn, -1);
  assert.equal(renders, 1);
  finish(false);
  await pendingMove;
  assert.equal(context.state.board[112], 0);
  assert.equal(context.state.moves, 0);
  assert.equal(context.state.turn, 1);
  assert.equal(renders, 2);
  const local = vm.createContext({ boardColumns: "ABCDEFGHJKLMNOPQRST" });
  vm.runInContext(script.slice(start, end), local);
  const whiteTurn = local.optimisticGomokuState({
    ...base, opponent: "本地双人", turn: -1,
  }, 113);
  assert.equal(whiteTurn.board[113], -1);
});

function coordinates(point) {
  const step = (1184 - 99 * 2) / 8;
  return { clientX: 99 + point % 9 * step, clientY: 99 + Math.floor(point / 9) * step };
}

function reviewFixture() {
  const elements = new Map();
  const byId = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const texts = [];
  const document = { createElement: tag => new Element(tag, texts) };
  const renders = [];
  let resets = 0;
  const boardView = { render: value => renders.push(value), resetHover: () => { resets += 1; } };
  const calls = [];
  const runAction = async (action, args) => { calls.push({ action, args }); return true; };
  const context = vm.createContext({ byId, document, boardView, runAction });
  const controller = source("desk.js");
  const begin = controller.indexOf('const variationList = byId("variation-list")');
  const end = controller.indexOf("\nfunction renderLessons()", begin);
  const contextBegin = controller.indexOf("function variationContext(");
  const contextEnd = controller.indexOf("\nasync function api(", contextBegin);
  assert.ok(begin >= 0 && end > begin && contextBegin >= 0 && contextEnd > contextBegin);
  vm.runInContext(`let state, stateText, draft, variationHover = null, variationPinned = null, mainView = "play", immersive = false, pending = false;
    let connectionLost = false, showMoveNumbers = false, showHeatmap = false;
    function render() { if (state) { renderImmersive(); renderVariations(); renderVariationDisplay(); } }
    function currentOpponents() { return []; }
    ${controller.slice(contextBegin, contextEnd)}
    ${controller.slice(begin, end)}`, context);
  function apply(next) { context.next = next; vm.runInContext("applyState(next)", context); }
  function hover(point) { context.point = point; vm.runInContext('setVariationHover("board", point)', context); }
  return {
    byId, apply, hover, calls, renders, last: () => renders.at(-1), resets: () => resets,
    setView(view) { context.view = view; vm.runInContext("mainView = view; renderImmersive();", context); },
  };
}

function reviewState() {
  const board = Array(81).fill(0);
  board[40] = 1;
  const preview = (points, colors) => {
    const position = board.slice();
    const steps = points.map((point, index) => {
      if (point != null) position[point] = colors[index];
      return { changes: point == null ? [] : [[point, colors[index]]], movePoints: points.slice(0, index + 1) };
    });
    return { board: position, movePoints: points, sequence: points.map(p => p == null ? "停着" : `P${p}`), steps };
  };
  const options = [
    { point: 0, label: "A9", winrate: 0.6, blackWinrate: 0.4, preview: preview([0, 1], [-1, 1]) },
    { point: 2, label: "C9", winrate: 0, blackWinrate: 1, preview: preview([2, null, 3], [-1, 1, -1]) },
    { point: 4, label: "E9", winrate: null, blackWinrate: null, preview: preview([4, 0], [-1, 1]) },
    { point: -1, label: "停着", winrate: 0.3, blackWinrate: 0.7, preview: preview([null, 5], [-1, 1]) },
  ];
  return {
    game: "go9", size: 9, moves: 1, turn: -1, board, mode: "review", busy: false,
    pv: [], marks: [], candidates: [],
    variationReview: { count: 6, busy: false, canAnalyze: true, color: -1, options, selected: null, preview: null },
    continuousAnalysis: { enabled: false, cached: 0 },
  };
}

async function wheel(element, deltaY, extra = {}) {
  let prevented = false;
  await element.dispatch("wheel", { deltaY, preventDefault() { prevented = true; }, ...extra });
  return prevented;
}

test("棋盘的鼠标悬停仅在交叉点变更时通知，离开和触屏可清除", async () => {
  const { board, view, hovers, moves } = boardFixture();
  view.render(boardState());
  await board.dispatch("pointermove", { ...coordinates(0), pointerType: "mouse" });
  await board.dispatch("pointermove", { ...coordinates(0), pointerType: "mouse" });
  await board.dispatch("pointermove", { ...coordinates(2), pointerType: "mouse" });
  await board.dispatch("pointerleave");
  assert.deepEqual(hovers, [0, 2, null]);
  await board.dispatch("pointermove", { ...coordinates(4), pointerType: "touch" });
  await board.dispatch("click", coordinates(4));
  assert.deepEqual(hovers, [0, 2, null]);
  assert.deepEqual(moves, [4]);
  await board.dispatch("keydown", { key: "ArrowLeft" });
  await board.dispatch("keydown", { key: "Enter" });
  assert.deepEqual(moves, [4, 3]);
  await board.dispatch("pointermove", { ...coordinates(0), pointerType: "mouse" });
  view.resetHover();
  await board.dispatch("pointermove", { ...coordinates(0), pointerType: "mouse" });
  assert.deepEqual(hovers.slice(-2), [0, 0]);
  await board.dispatch("pointercancel");
  assert.equal(hovers.at(-1), null);
});

test("棋盘候选绘制支持 0% 与缺失值，悬停隐藏由复盘控制器负责", () => {
  const { view, texts } = boardFixture();
  const state = boardState();
  state.reviewCandidates = [{ point: 0, winrate: 0 }, { point: 1, winrate: null }];
  view.render(state);
  assert.ok(texts.includes("0%"));
  assert.ok(texts.includes("—"));
  texts.length = 0;
  state.variationPreview = true;
  state.board[1] = 1;
  view.render(state);
  assert.ok(texts.includes("—"));
});

test("悬停进入、切换、离开恢复原局，且悬停不发送动作", () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  assert.equal(ui.last().board, state.board);
  assert.equal(ui.last().reviewCandidates.length, 3); // 停着没有棋盘坐标
  assert.equal(ui.last().reviewCandidates[0].winrate, 0.6); // 棋盘数字使用当前行棋方胜率
  assert.equal(ui.last().reviewCandidates[1].winrate, 0);
  ui.hover(0);
  assert.equal(ui.last().board, state.variationReview.options[0].preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  assert.equal(ui.byId("variation-reset").hidden, true);
  ui.hover(2);
  assert.equal(ui.last().board, state.variationReview.options[1].preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：1. P2  2. 停着  3. P3");
  ui.hover(null);
  assert.equal(ui.last().board, state.board);
  assert.equal(ui.last().reviewCandidates.length, 3);
  assert.equal(ui.byId("variation-sequence").hidden, true);
  assert.equal(ui.calls.length, 0);
});

test("棋盘悬停时滚轮逐手查看变化，停着计入手数且不更改原局", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  const original = structuredClone(state);
  ui.apply(state);
  ui.hover(2);
  const board = ui.byId("board");
  assert.match(ui.byId("variation-status").textContent, /3\/3 手/);
  assert.equal(await wheel(board, -120), true);
  assert.equal(ui.last().board[2], -1);
  assert.equal(ui.last().board[3], 0);
  assert.deepEqual(Array.from(ui.last().movePoints), [2, null]);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：1. P2  2. 停着");
  await wheel(board, -120);
  assert.deepEqual(Array.from(ui.last().movePoints), [2]);
  await wheel(board, -120);
  assert.deepEqual(Array.from(ui.last().board), state.board);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：当前局面");
  assert.equal(await wheel(board, -120), true);
  assert.match(ui.byId("variation-status").textContent, /0\/3 手/);
  await wheel(board, 120);
  await wheel(board, 120);
  await wheel(board, 120);
  assert.equal(ui.last().board, state.variationReview.options[1].preview.board);
  ui.hover(0);
  assert.match(ui.byId("variation-status").textContent, /2\/2 手/);
  ui.hover(null);
  assert.equal(ui.last().board, state.board);
  assert.equal(ui.calls.length, 0);
  assert.deepEqual(state, original);
});

test("列表悬停和固定选择都可滚动变化，组合键仍交给页面", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.variationReview.selected = 0;
  state.variationReview.preview = state.variationReview.options[0].preview;
  ui.apply(state);
  const board = ui.byId("board");
  const list = ui.byId("variation-list");
  assert.equal(await wheel(board, -120), true);
  assert.match(ui.byId("variation-status").textContent, /1\/2 手/);
  assert.equal(await wheel(board, 120), true);
  const pass = list.children[3];
  await pass.dispatch("pointerenter", { pointerType: "mouse" });
  assert.equal(await wheel(board, -120), false);
  assert.equal(await wheel(list, -120, { ctrlKey: true }), false);
  assert.equal(await wheel(list, -120, { deltaX: 150 }), false);
  assert.equal(await wheel(list, -10), true);
  assert.match(ui.byId("variation-status").textContent, /2\/2 手/);
  await wheel(list, -10);
  await wheel(list, -10);
  await wheel(list, -10);
  assert.match(ui.byId("variation-status").textContent, /1\/2 手/);
  assert.deepEqual(Array.from(ui.last().movePoints), [null]);
  await pass.dispatch("pointerleave");
  assert.deepEqual(Array.from(ui.last().board), state.variationReview.preview.board);
  assert.equal(await wheel(list, -120), true);
  assert.match(ui.byId("variation-status").textContent, /1\/2 手/);
  assert.equal(ui.calls.length, 0);
});

test("变化提子可随滚轮还原，试下编号不会落在已被提走的棋子上", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.board[0] = -1;
  state.board[1] = 1;
  state.reviewTrial = { active: true, count: 1, movePoints: [0] };
  const final = state.board.slice();
  final[0] = 0;
  final[10] = final[18] = 1;
  state.variationReview.options = [{
    point: 10, label: "B8", preview: {
      board: final, movePoints: [10, null, 18], sequence: ["B8", "A8", "A7"],
      steps: [
        { changes: [[10, 1]], movePoints: [10] },
        { changes: [[9, -1]], movePoints: [10, 9] },
        { changes: [[0, 0], [9, 0], [18, 1]], movePoints: [10, null, 18] },
      ],
    },
  }];
  ui.apply(state);
  ui.hover(10);
  assert.deepEqual(Array.from(ui.last().movePoints), [null, 10, null, 18]);
  await wheel(ui.byId("board"), -120);
  assert.equal(ui.last().board[0], -1);
  assert.equal(ui.last().board[9], -1);
  assert.equal(ui.last().board[18], 0);
  assert.deepEqual(Array.from(ui.last().movePoints), [0, 10, 9]);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：2. B8  3. A8");
});

test("持续分析不会替换悬停线路，离开后才恢复", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  ui.hover(2);
  await wheel(ui.byId("board"), -120);
  const polling = structuredClone(state);
  polling.status = "持续采样中";
  ui.apply(polling);
  assert.match(ui.byId("variation-status").textContent, /2\/3 手/);
  assert.equal(ui.last().board[3], 0);
  const shorter = structuredClone(polling);
  shorter.variationReview.options[1].preview.steps.pop();
  shorter.variationReview.options[1].preview.sequence.pop();
  shorter.variationReview.options[1].preview.movePoints.pop();
  shorter.variationReview.options[1].preview.board[3] = 0;
  ui.apply(shorter);
  assert.match(ui.byId("variation-status").textContent, /2\/3 手/);
  assert.equal(ui.last().board[3], 0);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：1. P2  2. 停着");
  const next = structuredClone(shorter);
  next.moves += 1;
  next.variationReview.options = [];
  ui.apply(next);
  assert.equal(ui.last().board, next.board);
  assert.equal(await wheel(ui.byId("board"), -120), false);
});

test("固定变化不被悬停修改，离开后恢复；列表支持停着与键盘", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.variationReview.selected = 0;
  state.variationReview.preview = state.variationReview.options[0].preview;
  ui.apply(state);
  ui.hover(2);
  assert.equal(ui.last().board, state.variationReview.options[1].preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  ui.hover(null);
  assert.equal(ui.last().board, state.variationReview.preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  assert.equal(ui.byId("variation-reset").hidden, false);
  const list = ui.byId("variation-list");
  assert.equal(list.children[0].children[1].textContent, "白胜率 60.0%");
  assert.equal(list.children[1].children[1].textContent, "白胜率 0.0%");
  assert.equal(list.children[2].children[1].textContent, "胜率暂无");
  const pass = list.children[3];
  pass.focusVisible = true;
  await pass.dispatch("focus");
  assert.equal(ui.last().board, state.variationReview.options[3].preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  await pass.dispatch("blur");
  assert.equal(ui.last().board, state.variationReview.preview.board);
  assert.equal(ui.last().reviewCandidates.length, 0);
  await pass.dispatch("click");
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls)), [{ action: "selectVariation", args: { index: 3, point: -1 } }]);
});

test("点击列表固定变化后冻结线路，再次点击恢复普通候选点", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  const list = ui.byId("variation-list");
  const row = list.children[1];
  await row.dispatch("pointerenter", { pointerType: "mouse" });
  await row.dispatch("click");
  assert.equal(ui.last().reviewCandidates.length, 0);
  assert.equal(ui.byId("variation-reset").hidden, false);
  assert.match(ui.byId("variation-status").textContent, /已固定 C9/);

  const polling = structuredClone(state);
  polling.continuousAnalysis = { enabled: true, cached: 3 };
  polling.variationReview.selected = 1;
  polling.variationReview.preview = polling.variationReview.options[1].preview;
  polling.variationReview.options[1].preview.steps.pop();
  polling.variationReview.options[1].preview.sequence.pop();
  polling.variationReview.options[1].preview.movePoints.pop();
  polling.variationReview.options[1].preview.board[3] = 0;
  ui.apply(polling);
  assert.equal(ui.last().board[3], -1);
  assert.equal(ui.last().reviewCandidates.length, 0);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：1. P2  2. 停着  3. P3");

  await wheel(ui.byId("board"), -120);
  assert.match(ui.byId("variation-status").textContent, /2\/3 手/);
  const later = structuredClone(polling);
  later.variationReview.options[1].preview.board[2] = 0;
  later.variationReview.options[1].preview.sequence = ["P3"];
  ui.apply(later);
  assert.match(ui.byId("variation-status").textContent, /2\/3 手/);
  assert.equal(ui.last().board[2], -1);

  await list.children[1].dispatch("click");
  assert.deepEqual(Array.from(ui.last().board), state.board);
  assert.equal(ui.last().reviewCandidates.length, 3);
  assert.equal(ui.byId("variation-sequence").hidden, true);
  assert.equal(ui.byId("variation-reset").hidden, true);
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls)), [
    { action: "selectVariation", args: { index: 1, point: 2 } },
    { action: "selectVariation", args: { index: null } },
  ]);
});

test("数量选择提交动作，减少结果时同步棋盘和列表并清除过期悬停", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  ui.hover(2);
  const select = ui.byId("variation-count");
  select.value = "1";
  await select.dispatch("change");
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls)), [{ action: "setVariationCount", args: { count: 1 } }]);
  assert.equal(select.value, "6"); // 当前后端仍为旧快照时恢复真实值
  const next = structuredClone(state);
  next.variationReview.count = 1;
  next.variationReview.options = next.variationReview.options.slice(0, 1);
  ui.apply(next);
  assert.equal(select.value, "1");
  assert.equal(ui.byId("variation-list").children.length, 1);
  assert.equal(ui.last().reviewCandidates.length, 1);
  assert.equal(ui.last().board, next.board);
});

test("持续分析按钮切换状态并同步 aria-pressed", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  const button = ui.byId("continuous-analysis");
  assert.equal(button.textContent, "持续分析");
  assert.equal(button.attributes["aria-pressed"], "false");
  await button.dispatch("click");
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls)), [
    { action: "setContinuousAnalysis", args: { enabled: true } },
  ]);
  const next = structuredClone(state);
  next.continuousAnalysis = { enabled: true, cached: 2 };
  next.busy = true;
  ui.apply(next);
  assert.equal(button.textContent, "停止持续分析");
  assert.equal(button.attributes["aria-pressed"], "true");
  assert.equal(ui.byId("variation-status").textContent,
    "持续采样中；悬停预览，点击列表固定变化。");
  await button.dispatch("click");
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls.at(-1))), {
    action: "setContinuousAnalysis", args: { enabled: false },
  });
});

test("同手轮询不会丢失悬停，手数、候选或模型状态改变时清除", () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  ui.hover(0);
  const polling = structuredClone(state);
  polling.status = "轮询状态更新";
  ui.apply(polling);
  assert.deepEqual(Array.from(ui.last().board), polling.variationReview.options[0].preview.board);
  const next = structuredClone(polling);
  next.moves = 2;
  next.board[41] = -1;
  next.variationReview.options = [];
  ui.apply(next);
  assert.equal(ui.last().board, next.board);
  assert.ok(ui.resets() >= 2);
  ui.apply(state);
  ui.hover(0);
  const disabled = structuredClone(state);
  disabled.variationReview.canAnalyze = false;
  disabled.variationReview.options = [];
  ui.apply(disabled);
  assert.equal(ui.last().board, disabled.board);
});

test("沉浸按钮仅对局可用，切换页面或复盘时自动退出并恢复侧栏", async () => {
  const ui = reviewFixture();
  const play = { ...reviewState(), mode: "play" };
  ui.apply(play);
  const button = ui.byId("immersive-toggle");
  assert.equal(button.hidden, false);
  assert.equal(button.attributes["aria-pressed"], "false");
  await button.dispatch("click");
  assert.equal(button.textContent, "退出沉浸");
  assert.equal(button.attributes["aria-pressed"], "true");
  assert.equal(ui.byId("side-rail").hidden, true);
  assert.ok(ui.byId("desk").classes.has("immersive"));
  ui.setView("training");
  assert.equal(ui.byId("side-rail").hidden, false);
  assert.equal(button.hidden, true);
  ui.setView("play");
  assert.equal(button.attributes["aria-pressed"], "false");
  await button.dispatch("click");
  ui.apply(reviewState());
  assert.equal(button.hidden, true);
  assert.equal(ui.byId("side-rail").hidden, false);
  assert.equal(ui.byId("desk").classes.has("immersive"), false);
});

test("试下棋子自动从一编号，持续分析时仍可选择变化", async () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.busy = true;
  state.continuousAnalysis.enabled = true;
  state.variationReview.busy = true;
  state.variationReview.canAnalyze = false;
  state.reviewTrial = { active: true, count: 2, movePoints: [5, 6] };
  ui.apply(state);
  assert.equal(ui.last().showMoveNumbers, true);
  assert.deepEqual(ui.last().movePoints, [5, 6]);
  const row = ui.byId("variation-list").children[0];
  assert.equal(row.disabled, false);
  await row.dispatch("click");
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls.at(-1))),
    { action: "selectVariation", args: { index: 0, point: 0 } });
});

test("复盘点击候选点也会直接试下", () => {
  const calls = [];
  let click;
  const window = { createQixiBoard: (_canvas, onMove) => { click = onMove; return {}; } };
  const document = { getElementById: () => ({}), querySelector: () => ({ content: "test" }) };
  const context = vm.createContext({ window, document, calls });
  const controller = source("desk.js");
  const end = controller.indexOf("const gameNames");
  vm.runInContext(`let state = { mode: "review", variationReview: { options: [{ point: 2 }] } };
    function clearVariationView() {}
    function setVariationHover() {}
    function placePoint(point) { return runAction("place", { point }); }
    function runAction(action, args) { calls.push({ action, args }); }
    ${controller.slice(0, end)}`, context);
  click(2);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [{ action: "place", args: { point: 2 } }]);
});

test("试下时预览变化保留试下编号并继续编号", () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.board[5] = -1;
  state.board[6] = 1;
  state.reviewTrial = { active: true, count: 2, movePoints: [5, 6] };
  state.variationReview.options[0].preview.board[5] = -1;
  state.variationReview.options[0].preview.board[6] = 1;
  ui.apply(state);
  ui.hover(0);
  assert.deepEqual(Array.from(ui.last().movePoints), [5, 6, 0, 1]);
  assert.equal(ui.byId("variation-sequence").textContent, "变化手数：3. P0  4. P1");
});

test("持续采样更新胜率时保留相同选点的按钮", () => {
  const ui = reviewFixture();
  const state = reviewState();
  state.busy = true;
  state.continuousAnalysis.enabled = true;
  state.variationReview.busy = true;
  ui.apply(state);
  const row = ui.byId("variation-list").children[0];
  const next = structuredClone(state);
  next.variationReview.options[0].blackWinrate = 0.73;
  next.variationReview.options[0].preview.sequence = ["A", "B", "C"];
  ui.apply(next);
  assert.equal(ui.byId("variation-list").children[0], row);
  assert.equal(row.children[1].textContent, "白胜率 27.0%");
});

test("推荐变化只显示当前落子一方的胜率", () => {
  const ui = reviewFixture();
  const state = reviewState();
  ui.apply(state);
  assert.equal(ui.byId("variation-list").children[0].children[1].textContent, "白胜率 60.0%");
  const black = structuredClone(state);
  black.variationReview.color = 1;
  ui.apply(black);
  assert.equal(ui.byId("variation-list").children[0].children[1].textContent, "黑胜率 40.0%");
});
