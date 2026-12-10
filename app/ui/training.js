"use strict";

window.createQixiTraining = function createQixiTraining(api) {
  const byId = id => document.getElementById(id);
  const rounds = byId("training-rounds");
  const start = byId("training-start");
  const stop = byId("training-stop");
  const status = byId("training-status");
  const progress = byId("training-progress");
  const details = byId("training-details");
  const checkpoint = byId("training-checkpoint");
  const board = byId("training-board");
  const empty = byId("training-empty");
  const losses = byId("training-losses");
  let visible = false, timer, sequence = 0, actionPending = false, data;
  let boardKey, metricsKey, actionError = "";
  const phases = {
    idle: "等待开始", running: "正在训练", stopping: "正在停止",
    cancelled: "已停止，已完成的轮次仍保留", finished: "训练完成",
    failed: "训练未完成，请检查运行环境和训练输出目录",
  };

  function svg(tag, attrs = {}) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    return node;
  }

  function drawBoard(stones, last) {
    const key = JSON.stringify([stones, last]);
    if (boardKey === key) return;
    boardKey = key;
    const view = svg("svg", { viewBox: "0 0 244 244", role: "img", "aria-label": "9 路五子棋自对弈棋盘" });
    for (let i = 0; i < 9; i++) {
      const p = 18 + 26 * i;
      view.append(svg("path", { d: `M18 ${p}H226 M${p} 18V226`, fill: "none", stroke: "currentColor", "stroke-width": 1 }));
    }
    stones.forEach((side, index) => {
      if (!side) return;
      const cx = 18 + 26 * (index % 9), cy = 18 + 26 * Math.floor(index / 9);
      view.append(svg("circle", { cx, cy, r: 11, fill: side === 1 ? "#28221e" : "#fff9ec", stroke: "#59493b" }));
      if (index === last) view.append(svg("circle", { cx, cy, r: 3, fill: side === 1 ? "#fff9ec" : "#28221e" }));
    });
    board.replaceChildren(view);
  }

  function drawMetrics(metrics) {
    const key = JSON.stringify(metrics);
    if (metricsKey === key) return;
    metricsKey = key;
    empty.hidden = metrics.length !== 0;
    losses.replaceChildren();
    if (!metrics.length) return;
    for (const [name, label] of [["policy", "策略损失"], ["value", "价值损失"]]) {
      const values = metrics.map(entry => entry[name]);
      const top = Math.max(...values, 0.0001);
      const point = (value, i) => [
        values.length === 1 ? 142 : 42 + 232 * i / (values.length - 1),
        68 - 52 * value / top,
      ];
      const figure = document.createElement("figure");
      const caption = document.createElement("figcaption");
      caption.textContent = `${label} · 最新 ${values.at(-1).toFixed(4)}`;
      const view = svg("svg", { viewBox: "0 0 290 92", role: "img", "aria-label": `${label}随训练轮次的变化` });
      for (const [y, value] of [[16, top], [42, top / 2], [68, 0]]) {
        view.append(svg("path", { d: `M42 ${y}H274`, stroke: "#d8cec0" }));
        const text = svg("text", { x: 2, y: y + 3 });
        text.textContent = value.toFixed(2);
        view.append(text);
      }
      const axisLabel = svg("text", { x: 158, y: 86, "text-anchor": "middle" });
      axisLabel.textContent = values.length === 1 ? "第 1 轮" : `第 1–${metrics.at(-1).round} 轮`;
      view.append(axisLabel, svg("polyline", {
        points: values.map((v, i) => point(v, i).join(",")).join(" "),
        fill: "none", stroke: "currentColor", "stroke-width": 2,
      }));
      values.forEach((value, i) => {
        const [cx, cy] = point(value, i);
        const marker = svg("circle", { cx, cy, r: 2.8, fill: "currentColor" });
        const title = svg("title");
        title.textContent = `第 ${metrics[i].round} 轮：${value.toFixed(4)}`;
        marker.append(title);
        view.append(marker);
      });
      figure.append(caption, view);
      losses.append(figure);
    }
  }

  function render() {
    const running = data?.phase === "running" || data?.phase === "stopping";
    start.disabled = !data || running || actionPending;
    stop.disabled = data?.phase !== "running" || actionPending;
    rounds.disabled = running || actionPending;
    const message = actionError || data?.error || phases[data?.phase] || "正在连接训练服务…";
    if (status.textContent !== message) status.textContent = message;
    if (!data) return;
    const completed = data.metrics.length;
    progress.max = data.rounds || 1;
    progress.value = completed;
    if (data.rounds) details.textContent = `${completed} / ${data.rounds} 轮 · ${data.games} 局已计入 · ${data.samples} 个训练局面 · ${data.elapsed} 秒 · ${data.compute || "本机"}`;
    checkpoint.hidden = !data.checkpoint;
    checkpoint.textContent = data.checkpoint ? `最新权重（未启用）：${data.checkpoint}` : "";
    drawBoard(data.board, data.last);
    drawMetrics(data.metrics);
  }

  function schedule(delay = 550) {
    clearTimeout(timer);
    if (visible && !actionPending) timer = setTimeout(refresh, delay);
  }

  async function refresh() {
    const observed = ++sequence;
    try {
      const next = await api("/api/training");
      if (observed !== sequence) return;
      data = next;
      render();
    } catch {
      if (observed === sequence) status.textContent = "无法连接训练服务，正在重试…";
    } finally {
      if (observed === sequence) schedule();
    }
  }

  async function act(payload) {
    if (actionPending) return;
    ++sequence;
    actionPending = true;
    actionError = "";
    render();
    try {
      data = await api("/api/training", payload);
    } catch (error) {
      actionError = error.message || "操作未完成";
    } finally {
      actionPending = false;
      render();
      schedule(0);
    }
  }

  start.addEventListener("click", () => {
    if (rounds.reportValidity()) act({ action: "start", rounds: Number(rounds.value) });
  });
  stop.addEventListener("click", () => act({ action: "stop" }));
  return { show(active) {
    if (visible === active) return;
    visible = active;
    ++sequence;
    schedule(0);
  } };
};
