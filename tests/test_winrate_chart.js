"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this.hidden = false;
    this.textContent = "";
  }

  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  getBoundingClientRect() { return { left: 0, width: 280 }; }
}

function chartFixture(mode = "play", lessons = [], busy = false, options = {}) {
  const container = new Element("div");
  const jumps = [];
  const document = {
    createElement: tag => new Element(tag),
    createElementNS: (_, tag) => new Element(tag),
  };
  const source = fs.readFileSync(path.join(__dirname, "../app/ui/desk.js"), "utf8");
  const start = source.indexOf("function renderWinrateChart(");
  const end = source.indexOf('\ndocument.querySelector(".brand")', start);
  assert.ok(start >= 0 && end > start, "找不到胜率曲线渲染函数");
  const context = vm.createContext({
    document,
    byId: () => container,
    state: { mode, lessons, busy, opponent: "KataGo", side: "执黑", ...options },
    actions: { jump: ply => jumps.push(ply) },
  });
  vm.runInContext(source.slice(start, end), context);
  return { container, jumps, render: (...args) => context.renderWinrateChart("chart", ...args) };
}

function winrateVisibilityFixture(saved = null) {
  const panel = new Element("div");
  const chart = new Element("div");
  const button = new Element("button");
  const elements = { "live-winrate-panel": panel, "winrate-chart-play": chart,
    "winrate-visibility-toggle": button };
  const stored = new Map(saved === null ? [] : [["qixi.showLiveWinrate", saved]]);
  let renders = 0;
  const source = fs.readFileSync(path.join(__dirname, "../app/ui/desk.js"), "utf8");
  const start = source.indexOf("const LIVE_WINRATE_STORAGE_KEY");
  const end = source.indexOf("\nlet variationHover", start);
  assert.ok(start >= 0 && end > start, "找不到实时胜率显隐逻辑");
  const context = vm.createContext({
    byId: id => elements[id],
    localStorage: {
      getItem: key => stored.has(key) ? stored.get(key) : null,
      setItem: (key, value) => stored.set(key, value),
    },
    state: { mode: "play" },
    render: () => { renders += 1; },
    updateText: (element, value) => { element.textContent = String(value); },
  });
  vm.runInContext(source.slice(start, end), context);
  return {
    chart, button, panel, stored,
    renders: () => renders,
    sync: () => context.renderLiveWinrateVisibility(),
    click: () => button.listeners.click(),
  };
}

function visibleChart(container) {
  const [head, svg] = container.children;
  const legend = head.children[1];
  const lines = svg.children.filter(item => item.tag === "path" && item.attributes.fill === "none");
  const circles = svg.children.filter(item => item.tag === "circle");
  return { legend, svg, lines, circles };
}

const curve = [{ ply: 1, winrate: 0.2 }, { ply: 2, winrate: 0.8 }];

test("复盘切换黑白胜率，更新时保留视角且不跳转棋谱", () => {
  const { container, render, jumps } = chartFixture("review");
  render(curve, 1, true);
  visibleChart(container).legend.onclick();
  const white = visibleChart(container);
  assert.equal(white.legend.children[0].children[1].textContent, "白 80%");
  assert.equal(white.lines[0].attributes.stroke, "#a9583e");
  render(curve, 2, true);
  assert.equal(visibleChart(container).legend.children[0].children[1].textContent, "白 20%");
  visibleChart(container).legend.onclick();
  assert.equal(visibleChart(container).legend.children[0].children[1].textContent, "黑 80%");
  assert.deepEqual(jumps, []);
});

test("人机执黑时只显示玩家黑方胜率、曲线和当前位置", () => {
  const { container, render } = chartFixture();
  render(curve, 1, false);
  let chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 1);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 20%");
  assert.equal(chart.lines.length, 1);
  assert.equal(chart.lines[0].attributes.stroke, "#2e2b27");
  assert.ok(Math.abs(Number(chart.lines[0].attributes.d.split(" ")[2]) - 45.6) < 1e-9);
  assert.equal(chart.circles.length, 1);
  assert.equal(chart.circles[0].attributes.fill, "#2e2b27");

  render(curve, 2, false);
  chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 1);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 80%");
  assert.equal(chart.lines.length, 1);
  assert.equal(chart.lines[0].attributes.stroke, "#2e2b27");
  assert.ok(Math.abs(Number(chart.lines[0].attributes.d.split(" ")[2]) - 45.6) < 1e-9);
  assert.equal(chart.circles.length, 1);
  assert.equal(chart.circles[0].attributes.fill, "#2e2b27");
});

test("人机执白时只显示玩家白方胜率", () => {
  const { container, render } = chartFixture("play", [], false, { side: "执白" });
  render(curve, 2, false);
  const chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 1);
  assert.equal(chart.legend.children[0].children[1].textContent, "白 20%");
  assert.equal(chart.lines.length, 1);
  assert.equal(chart.lines[0].attributes.stroke, "#a9583e");
  assert.ok(Math.abs(Number(chart.lines[0].attributes.d.split(" ")[2]) - 14.4) < 1e-9);
  assert.equal(chart.circles[0].attributes.fill, "#fffdfa");
});

test("本地双人对局同时显示黑白双方胜率", () => {
  const { container, render } = chartFixture("play", [], false, { opponent: "本地双人" });
  render(curve, 2, false);
  const chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 2);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 80%");
  assert.equal(chart.legend.children[1].children[1].textContent, "白 20%");
  assert.equal(chart.lines.length, 2);
  assert.equal(chart.lines[0].attributes.stroke, "#2e2b27");
  assert.equal(chart.lines[1].attributes.stroke, "#a9583e");
  assert.equal(chart.circles.length, 2);
});

test("本地双人复盘只显示黑方胜率", () => {
  const { container, render } = chartFixture("review", [], true, { opponent: "本地双人" });
  render(curve, 2, true);
  const chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 1);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 80%");
  assert.equal(chart.lines.length, 1);
  assert.equal(chart.lines[0].attributes.stroke, "#2e2b27");
  assert.equal(chart.circles.some(item => item.attributes.fill === "#fffdfa"), false);
  assert.equal(chart.circles.some(item => item.attributes.fill === "#2e2b27"), true);
});

const tick = () => new Promise(resolve => setImmediate(resolve));
const pointer = (container, type, clientX) => container.listeners[type]({
  type, clientX, button: 0, pointerId: 1, preventDefault() {},
});

test("人机复盘只显示玩家黑方胜率，关键手标记跟随曲线且点击仍能跳转", async () => {
  const { container, jumps, render } = chartFixture("review", [{ ply: 1 }]);
  render(curve, 2, true);
  const chart = visibleChart(container);
  assert.equal(chart.legend.children.length, 1);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 80%");
  assert.equal(chart.lines.length, 1);
  assert.equal(chart.lines[0].attributes.stroke, "#2e2b27");
  const keyMove = chart.circles.find(item => item.attributes.fill === "#c53e25");
  assert.ok(keyMove);
  const firstPointY = Number(chart.lines[0].attributes.d.split(" ")[2]);
  assert.ok(Math.abs(firstPointY - 45.6) < 1e-9);
  assert.equal(Number(keyMove.attributes.cy), firstPointY);
  const marker = chart.circles.find(item => item.attributes.fill === "#2e2b27");
  assert.ok(marker, "当前位置圆点应为黑方样式");
  pointer(container, "pointerdown", 140);
  pointer(container, "pointerup", 140);
  await tick();
  assert.deepEqual(jumps, [1]);
});

test("当前手没有分析数据时不借用其他手的胜率", () => {
  const { container, render } = chartFixture("review");
  render([{ ply: 1, winrate: 0.2 }], 2, true);
  const chart = visibleChart(container);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 —");
  assert.equal(chart.circles.length, 1);
  assert.equal(chart.circles[0].attributes.r, "1.6");
});

test("人机执白本手分析中沿用最近一手的白方胜率", () => {
  const { container, render } = chartFixture("play", [], true, { side: "执白" });
  render([{ ply: 1, winrate: 0.2 }, { ply: 2, winrate: 0.63 }], 3, false, 10);
  const chart = visibleChart(container);
  assert.equal(container.children[0].children[0].textContent, "实时胜率 · 分析中");
  assert.equal(chart.legend.children[0].children[1].textContent, "白 37%");
  assert.equal(chart.circles.length, 1);
  assert.equal(chart.circles[0].attributes.fill, "#fffdfa");
});

test("复盘未分析时显示空白胜率图，仍可按整盘手数点击跳转", async () => {
  const { container, jumps, render } = chartFixture("review");
  render([], 0, true, 10);
  assert.equal(container.hidden, false);
  assert.equal(container.dataset.empty, "true");
  const chart = visibleChart(container);
  assert.equal(chart.legend.children[0].children[1].textContent, "黑 —");
  assert.equal(container.children[0].children[0].textContent, "胜率走势 · 等待分析");
  pointer(container, "pointerdown", 140);
  pointer(container, "pointerup", 140);
  await tick();
  assert.deepEqual(jumps, [5]);
});

test("拖动胜率图按位置跳转，连续移动只保留最新目标", async () => {
  const { container, jumps, render } = chartFixture("review");
  render(curve, 1, true, 10);
  pointer(container, "pointerdown", 28);
  await tick();
  pointer(container, "pointermove", 140);
  await tick();
  pointer(container, "pointermove", 168);
  pointer(container, "pointerup", 196);
  await tick();
  assert.deepEqual(jumps, [1, 5, 7]);
});

test("复盘分析期间显示增长中的曲线，也允许点击跳转查看其他手数", async () => {
  const { container, jumps, render } = chartFixture("review", [], true);
  render([{ ply: 0, winrate: 0.5 }, { ply: 1, winrate: 0.7 }], 1, true, 10);
  assert.equal(container.hidden, false);
  assert.equal(container.dataset.clickable, "true");
  assert.equal(container.children[0].children[0].textContent, "胜率走势");
  pointer(container, "pointerdown", 140);
  pointer(container, "pointerup", 140);
  await tick();
  assert.deepEqual(jumps, [5]);
});

test("复盘当前手尚未采样时显示分析中，已有采样后不一直显示分析中", () => {
  const { container, render } = chartFixture("review", [], true);
  render([{ ply: 0, winrate: 0.5 }], 1, true, 10);
  assert.equal(container.children[0].children[0].textContent, "胜率走势 · 分析中…");
  render([{ ply: 0, winrate: 0.5 }, { ply: 1, winrate: 0.7 }], 1, true, 10);
  assert.equal(container.children[0].children[0].textContent, "胜率走势");
});

test("人机初始局面显示玩家一方，练习中隐藏曲线", () => {
  const start = chartFixture("review");
  start.render([{ ply: 0, winrate: 0.6 }, ...curve], 0, true);
  assert.equal(visibleChart(start.container).legend.children[0].children[1].textContent, "黑 60%");
  const practice = chartFixture("practice");
  practice.render(curve, 1, true);
  assert.equal(practice.container.hidden, true);
});

test("复盘中只绘制实测散点，并按手数顺序连线", () => {
  const { container, render } = chartFixture("review");
  render([{ ply: 8, winrate: 0.7 }, { ply: 2, winrate: 0.3 }, { ply: 5, winrate: 0.5 }], 3, true, 10);
  const chart = visibleChart(container);
  assert.equal(chart.circles.filter(circle => circle.attributes.r === "1.6").length, 3);
  assert.equal(chart.lines.length, 1);
  assert.match(chart.lines[0].attributes.d, /^M 56 /);
  assert.match(chart.lines[0].attributes.d, / L 140 /);
  assert.match(chart.lines[0].attributes.d, / L 224 /);
});

test("对局胜率可以隐藏、恢复并在刷新后保留选择", () => {
  const fixture = winrateVisibilityFixture();
  fixture.sync();
  assert.equal(fixture.panel.hidden, false);
  assert.equal(fixture.chart.hidden, false);
  assert.equal(fixture.button.attributes["aria-pressed"], "true");
  assert.equal(fixture.button.textContent, "隐藏胜率");

  fixture.click();
  assert.equal(fixture.renders(), 1);
  assert.equal(fixture.chart.hidden, true);
  assert.equal(fixture.button.attributes["aria-pressed"], "false");
  assert.equal(fixture.button.textContent, "显示胜率");
  assert.equal(fixture.stored.get("qixi.showLiveWinrate"), "false");

  fixture.click();
  assert.equal(fixture.chart.hidden, false);
  assert.equal(fixture.button.textContent, "隐藏胜率");
  assert.equal(fixture.stored.get("qixi.showLiveWinrate"), "true");

  const reloaded = winrateVisibilityFixture("false");
  reloaded.sync();
  assert.equal(reloaded.chart.hidden, true);
  assert.equal(reloaded.button.textContent, "显示胜率");
});
