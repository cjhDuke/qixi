"use strict";

window.qixiFormatTrainedTime = value => {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const shifted = new Date(date.getTime() + 8 * 60 * 60 * 1000);
  const pad = number => String(number).padStart(2, "0");
  return shifted.getUTCFullYear() + "-" + pad(shifted.getUTCMonth() + 1) + "-" + pad(shifted.getUTCDate())
    + " " + pad(shifted.getUTCHours()) + ":" + pad(shifted.getUTCMinutes());
};
window.qixiModelLabel = (name, rating) => {
  const text = String(name || "模型");
  if (/Elo|待评级/.test(text)) return text;
  return text + " · " + (Number.isInteger(rating) ? rating + " Elo" : "待评级");
};
window.qixiImportedModelName = (name, rating) => {
  const clean = String(name || "").trim() || "权重";
  const base = /^(导入|自选)/.test(clean) ? clean : "导入 " + clean;
  return base + " · " + (Number.isInteger(rating) ? rating + " Elo" : "待评级");
};
window.qixiTrainedModelName = (finishedAt, rating, round) => {
  const stamp = window.qixiFormatTrainedTime(finishedAt);
  const score = Number.isInteger(rating) ? rating + " Elo" : "待评级";
  if (stamp) return `自训 ${stamp} · ${score}`;
  if (round != null) return `自训 第 ${round} 轮 · ${score}`;
  return `自训 · ${score}`;
};
window.qixiWeightName = (run, round) => {
  const weight = run?.weights?.find(item => item.round === round);
  const metric = run?.metrics?.[round - 1];
  const rating = weight?.rating ?? metric?.rating ?? metric?.elo;
  if (run?.label) return window.qixiImportedModelName(run.label, rating);
  return window.qixiTrainedModelName(run?.finishedAt, rating, round);
};

function qixiDeviceKind(value) {
  const kind = String(value || "").trim().toLowerCase();
  if (!kind) return "";
  if (kind === "cpu") return "CPU";
  if (kind === "cuda" || kind.startsWith("cuda:")) return "GPU · CUDA";
  if (kind === "mps") return "GPU · MPS";
  return kind.toUpperCase();
}

function qixiComputeLabel(compute, device, location) {
  const name = String(compute || "").trim();
  const remote = location === "remote" || Boolean(name && name !== "本机" && !name.startsWith("本机 "));
  const kind = qixiDeviceKind(device);
  if (!remote) {
    if (!kind) return "本机 · 设备未记录";
    return kind === "CPU" ? "本机 CPU" : "本机 " + kind;
  }
  const host = name && name !== "远程主机" ? name : "";
  if (!kind) return ["远程", host, "设备未记录"].filter(Boolean).join(" · ");
  if (kind === "CPU") return ["远程 CPU", host].filter(Boolean).join(" · ");
  return ["远程 " + kind.split(" · ")[0], host, kind.split(" · ").slice(1).join(" · ")]
    .filter(Boolean).join(" · ");
}

function qixiInferenceLabel(value) {
  return ({
    "cuda-fp16-compile": "GPU · FP16 + 编译",
    "cuda-fp16-fused": "GPU · FP16 + BN 融合",
    "cuda-triton-graph": "GPU · Triton + CUDA Graph",
    "cuda-triton-bias-graph": "GPU · Triton 大批次融合 + CUDA Graph",
    "cuda-autocast": "GPU · FP16 autocast",
    "cpu-fp32": "CPU · float32",
    "cpu-fp32-fused": "CPU · FP32 + BN 融合",
    "mps-fp32": "MPS · float32",
  })[value] || (String(value || "").trim() || "—");
}

function qixiSnapshotDevice(snapshot) {
  return snapshot?.learner?.device
    || snapshot?.metrics?.findLast?.(row => row.diagnostics?.device)?.diagnostics?.device
    || "";
}

window.createQixiTraining = function createQixiTraining(api, onSnapshot, onReports, actions = {}) {
  const byId = id => document.getElementById(id);
  const rounds = byId("training-rounds");
  const simulation = byId("training-simulation");
  const continuous = byId("training-continuous");
  const continuousId = "gomoku-continuous-v1";
  let previewRequested = window.location?.hash === "#training-continuous";
  function chooseContinuous() {
    if (continuous.checked) {
      simulation.checked = false;
      if (!seed.value) {
        const merged = models().find(item => item.sources?.some(source => source.id === "builtin:44"));
        seed.value = merged?.seedKey ?? "builtin:44";
      }
    }
    simulation.disabled = rounds.disabled || remote || continuous.checked;
  }
  continuous.addEventListener("change", () => { chooseContinuous(); render(); });
  rounds.addEventListener("input", () => { if (continuous.checked) render(); });
  const start = byId("training-start");
  const stop = byId("training-stop");
  const status = byId("training-status");
  const progress = byId("training-progress");
  const details = byId("training-details");
  const checkpoint = byId("training-checkpoint");
  const board = byId("training-board");
  const boardTitle = byId("training-board-title");
  const boardNote = byId("training-board-note");
  const roomEval = byId("room-training-eval");
  const roomEvalBoard = byId("room-training-eval-board");
  const roomEvalTitle = byId("room-training-eval-title");
  const roomEvalProgressLabel = byId("room-training-eval-progress-label");
  const roomEvalProgress = byId("room-training-eval-progress");
  const roomEvalMeta = byId("room-training-eval-meta");
  const roomEvalCounts = byId("room-training-eval-counts");
  const roomEvalEmpty = byId("room-training-eval-empty");
  const empty = byId("training-empty");
  const losses = byId("training-losses");
  let screen, timer, sequence = 0, actionPending = false, pendingAction = "", data;
  let savedRuns = [], historyLoaded = false, historyFailed = false, historyAt = 0;
  const reportSelect = byId("run-report-select");
  const reportRound = byId("run-report-round");
  let runChoice = "", roundPin = 0, optionsKey, roundsKey, summaryKey, lastChoice;
  const chartKeys = new WeakMap();
  const boardCache = new WeakMap();
  let actionError = "";
  const phases = {
    idle: "等待开始", running: "正在训练", stopping: "正在停止",
    cancelled: "已停止，已完成的轮次仍保留", finished: "训练完成",
    failed: "训练未完成，请检查运行环境和训练输出目录",
  };

  const runSizes = run => Array.isArray(run?.trainingSizes) && run.trainingSizes.length
    ? [...new Set(run.trainingSizes.map(Number).filter(size => size >= 9 && size <= 15))]
      .sort((left, right) => left - right)
    : [Number(run?.boardSize) || 9];
  const modelSizes = model => Array.isArray(model?.sizes) && model.sizes.length
    ? model.sizes.map(Number).filter(size => size >= 9 && size <= 15) : [Number(model?.boardSize) || 9];
  const mixedCompatible = model => {
    const sizes = modelSizes(model);
    return sizes.includes(9) && sizes.includes(15);
  };
  const displayRating = model => model.rating;
  const sizedRuns = () => savedRuns;
  function sizesLabel(sizes, fallback = 9) {
    const list = [...new Set((Array.isArray(sizes) ? sizes : []).map(Number)
      .filter(size => size >= 9 && size <= 15))].sort((left, right) => left - right);
    const use = list.length ? list : [fallback];
    if (use.length === 1) return use[0] + " 路";
    const contiguous = use.every((size, index) => !index || size === use[index - 1] + 1);
    if (contiguous && use[0] === 9 && use.at(-1) === 15) return "9～15 路";
    if (contiguous) return use[0] + "～" + use.at(-1) + " 路";
    return use.map(size => size + " 路").join("、");
  }
  const runRange = run => sizesLabel(runSizes(run));
  function gamesBySizeText(gamesBySize, fallbackGames, fallbackSize) {
    const entries = Object.entries(gamesBySize || {}).map(([size, count]) => [Number(size), Number(count)])
      .filter(([size, count]) => size >= 9 && size <= 15 && Number.isFinite(count) && count > 0)
      .sort((left, right) => left[0] - right[0]);
    if (!entries.length) {
      return fallbackGames ? sizesLabel([fallbackSize], fallbackSize) + " " + fallbackGames + " 局" : "";
    }
    return entries.map(([size, count]) => size + " 路 " + count + " 局").join(" · ");
  }
  function snapshotSize(snapshot) {
    const size = Number(snapshot?.boardSize);
    if (size >= 9 && size <= 15) return Math.round(size);
    const cells = Array.isArray(snapshot?.board) ? snapshot.board.length : 0;
    const root = Math.sqrt(cells);
    return Number.isInteger(root) && root >= 9 && root <= 15 ? root : 9;
  }
  const stageLabels = {
    openings:"筛选开局", review:"困难局面复搜", mix:"混合回放", blind:"冠军盲测",
    prepare: "准备启动", selfplay: "自对弈", samples: "划分样本",
    update: "网络训练", save: "保存检查点", evaluate: "模型评估",
    transfer: "接收远程权重", complete: "本轮完成",
  };
  const evaluationPhases = {
    gate: "晋级对弈", seed: "起始模型对照",
    random: "随机落子基准", reference: "参考模型复测",
  };
  const resultLabels = { win: "胜", draw: "和", loss: "负" };
  const defaultBoardNote = "跟随当前观察棋局；切换对局时同步更新棋盘尺寸、落子与下一手候选概率。";
  boardNote.textContent = defaultBoardNote;

  function liveEvaluation(snapshot) {
    const evaluation = snapshot?.learning?.evaluation;
    return evaluation?.game ? evaluation : null;
  }

  function evaluationText(evaluation) {
    const game = evaluation.game;
    const phase = evaluationPhases[evaluation.phase] || "模型评估";
    const side = game.side === "black" ? "黑" : "白";
    const turn = game.turn === "black" ? "黑" : "白";
    const state = game.ended
      ? "本局结束：" + (resultLabels[game.result] || "—")
      : `第 ${game.ply} 手 · 轮到${turn}方`;
    return {
      phase, side,
      title: `${phase} · 第 ${game.number} / ${evaluation.total} 局 · ${game.size} 路`,
      meta: `新权重执${side} · 开局 ${game.opening} · ${state}`,
      counts: `实时战绩 ${evaluation.wins} 胜 · ${evaluation.draws} 和 · ${evaluation.losses} 负`,
    };
  }

  function svg(tag, attrs = {}) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    return node;
  }

  function starPoints(size) {
    const edge = size >= 13 ? 3 : 2;
    const center = Math.floor((size - 1) / 2);
    const points = new Set();
    for (const x of [edge, size - 1 - edge]) {
      for (const y of [edge, size - 1 - edge]) points.add(y * size + x);
    }
    if (size % 2) {
      for (const value of [edge, center, size - 1 - edge]) {
        points.add(center * size + value);
        points.add(value * size + center);
      }
    } else {
      points.add(center * size + center);
      points.add((center + 1) * size + center);
      points.add(center * size + center + 1);
      points.add((center + 1) * size + center + 1);
    }
    return [...points].filter(point => point >= 0 && point < size * size);
  }

  function drawBoard(stones, last, trace, size = 9, gameId = null, target = board, label = "") {
    size = Math.round(Number(size));
    size = size >= 9 && size <= 15 ? size : 9;
    const cached = boardCache.get(target) || { gameId: null, key: undefined };
    if (gameId !== cached.gameId) {
      cached.gameId = gameId;
      cached.key = undefined;
    }
    const key = JSON.stringify([size, gameId, stones, last, trace, label]);
    if (cached.key === key) return;
    cached.key = key;
    boardCache.set(target, cached);
    const letters = "ABCDEFGHIJKLMNO".slice(0, size);
    const step = 208 / (size - 1);
    const radius = Math.max(3.8, Math.min(10, step * 0.41));
    const fontSize = size <= 9 ? 9 : size <= 13 ? 7.5 : 6.5;
    const preview = Boolean(trace && (trace.kind === "next" || trace.move == null));
    const view = svg("svg", { viewBox: "-8 -8 252 252", role: "img",
      "aria-label": label || `${size} 路五子棋自对弈棋盘及 MCTS ${preview ? "下一手候选" : "候选"}访问热度` });
    for (let i = 0; i < size; i++) {
      const p = 18 + step * i;
      view.append(svg("path", { d: `M18 ${p}H226 M${p} 18V226`, fill: "none", stroke: "currentColor", "stroke-width": 1 }));

      const col = svg("text", { x: p, y: 4, "text-anchor": "middle", fill: "currentColor",
        "font-size": fontSize });
      col.textContent = letters[i];
      const row = svg("text", { x: 1, y: p + 3, "text-anchor": "middle", fill: "currentColor",
        "font-size": fontSize });
      row.textContent = i + 1;
      view.append(col, row);
    }
    for (const point of starPoints(size)) {
      view.append(svg("circle", { cx: 18 + step * (point % size), cy: 18 + step * Math.floor(point / size),
        r: Math.max(1.2, radius * 0.18), fill: "currentColor" }));
    }
    const stonesOnBoard = stones.reduce((total, stone) => total + (stone ? 1 : 0), 0);
    if (trace && (preview ? trace.ply === stonesOnBoard : trace.move === last)) {
      for (const candidate of trace.candidates) {
        if (!candidate.visits || stones[candidate.move]) continue;
        const cx = 18 + step * (candidate.move % size), cy = 18 + step * Math.floor(candidate.move / size);
        const share = candidate.visits / trace.visits;
        const circle = svg("circle", { cx, cy, r: radius * 0.45 + radius * 0.64 * Math.sqrt(share), fill: "#a9583e",
          "fill-opacity": 0.25 + 0.55 * share, stroke: "#844329", "stroke-width": 1 });
        const title = svg("title");
        title.textContent = `MCTS 访问 ${candidate.visits} 次（${(share * 100).toFixed(1)}%）`;
        circle.append(title);
        view.append(circle);
        const count = svg("text", { x: cx, y: cy + 3, "text-anchor": "middle", fill: "#2d1b13",
          "font-size": Math.max(5, radius * 0.72), "font-weight": 700 });
        count.textContent = candidate.visits;
        view.append(count);
      }
    }
    stones.forEach((side, index) => {
      if (!side) return;
      const cx = 18 + step * (index % size), cy = 18 + step * Math.floor(index / size);
      view.append(svg("circle", { cx, cy, r: radius, fill: side === 1 ? "#28221e" : "#fff9ec", stroke: "#59493b" }));
      if (index === last) view.append(svg("circle", { cx, cy, r: Math.max(1.8, radius * 0.28),
        fill: side === 1 ? "#fff9ec" : "#28221e" }));
    });
    target.replaceChildren(view);
  }

  function renderRoomEvaluation(snapshot) {
    const evaluation = liveEvaluation(snapshot);
    const visible = Boolean(evaluation);
    roomEval.hidden = !visible;
    roomEvalEmpty.hidden = visible || snapshot?.profileId === continuousId;
    if (!visible) {
      roomEvalBoard.hidden = true;
      roomEvalBoard.replaceChildren();
      boardCache.delete(roomEvalBoard);
      return;
    }
    const summary = evaluationText(evaluation);
    const total = Math.max(1, Number(evaluation.total) || 1);
    roomEvalTitle.textContent = summary.title;
    roomEvalProgressLabel.textContent = `已完成 ${evaluation.completed} / ${evaluation.total} 局`;
    roomEvalProgress.max = total;
    roomEvalProgress.value = Math.max(0, Math.min(total, Number(evaluation.completed) || 0));
    roomEvalMeta.textContent = summary.meta;
    roomEvalCounts.textContent = summary.counts;
    roomEvalBoard.hidden = false;
    drawBoard(
      snapshot.board,
      snapshot.last,
      null,
      snapshotSize(snapshot),
      snapshot.gameId,
      roomEvalBoard,
      `${snapshotSize(snapshot)} 路五子棋模型评估棋盘，${summary.title}，第 ${evaluation.game.ply} 手`,
    );
  }

  function drawMetrics(metrics, container = losses, round) {
    const key = JSON.stringify([metrics, round]);
    if (chartKeys.get(container) === key) return;
    chartKeys.set(container, key);
    if (container === losses) empty.hidden = metrics.length !== 0;
    container.replaceChildren();
    if (!metrics.length) return;
    const series = [["policy","策略损失"],["value","价值损失"]];
    if (metrics.every(row => Number.isFinite(row.validationLoss))) series.push(["validationLoss","验证损失"]);
    for (const [name, label] of series) {
      const values = metrics.map(entry => entry[name]);
      const top = Math.max(...values, 0.0001);
      const point = (value, i) => [
        values.length === 1 ? 142 : 42 + 232 * i / (values.length - 1),
        68 - 52 * value / top,
      ];
      const figure = document.createElement("figure");
      const caption = document.createElement("figcaption");
      const selected = metrics.findIndex(entry => entry.round === round);
      caption.textContent = selected === -1 ? `${label} · 最新 ${values.at(-1).toFixed(4)}`
        : `${label} · 第 ${round} 轮 ${values[selected].toFixed(4)}`;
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
        const marker = svg("circle", { cx, cy, r: i === selected ? 5.5 : 2.8, fill: "currentColor" });
        const title = svg("title");
        title.textContent = `第 ${metrics[i].round} 轮：${value.toFixed(4)}`;
        marker.append(title);
        view.append(marker);
      });
      figure.append(caption, view);
      container.append(figure);
    }
  }

  let learningKey;
  function make(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  const learningStages = {
    prepare: "准备启动", selfplay: "自对弈进行中", samples: "整理训练样本",
    update: "正在更新网络", save: "正在保存检查点", evaluate: "正在评估模型",
    complete: "本轮已完成", transfer: "接收远程权重",
  };
  const learningChips = {
    prepare: "准备启动", selfplay: "自对弈", samples: "整理样本", update: "网络训练",
    save: "保存检查点", evaluate: "模型评估", complete: "本轮完成", transfer: "接收权重",
  };

  function renderLearning(data) {
    const run = data?.learning;
    const latest = data?.learner?.latestBatch;
    const key = JSON.stringify([run, data?.profileId, data?.phase, data?.rounds, data?.round,
      data?.gameId, data?.completedInRound, latest, data?.learner?.updates]);
    if (key === learningKey) return;
    learningKey = key;
    const update = byId("training-update");
    const search = byId("training-trace");
    const trace = run?.example;
    const preview = Boolean(trace && (trace.kind === "next" || trace.move == null));
    update.replaceChildren(make("h2", "样本与网络更新", "report-panel-title"));
    search.replaceChildren(make("h2", preview ? "下一手搜索快照" : "本轮搜索快照", "report-panel-title"));
    const continuousMode = data?.profileId === continuousId;
    if (continuousMode) {
      search.append(make("p", "每局前 6 手搜索 64 次。此后五格内有同色四子时用 64 次，有三子两空时用 256 次。其余局面 9～12 路用 96 次，13～15 路用 128 次。", "dashboard-note"));
      const l = run || {};
      update.replaceChildren(make("h2", "验证选优与 EMA 更新", "report-panel-title"));
      update.append(make("p", "AdamW · 每批最多 128 个局面 · 冻结批归一化统计。每批用 0.1% 新参数更新 EMA，策略损失 + 0.5 × 价值损失。", "dashboard-note"),
        metricTiles([["当前 epoch",l.epoch ? l.epoch+" / 最多 10" : "—"],
          ["本 epoch 批次",l.batches ? l.batch+" / "+l.batches : "—"],
          ["验证最佳 epoch", l.selected ?? "—"],["输出头学习率",l.lr?.toExponential(2) ?? "—"],
          ["主干学习率",l.lr ? (l.lr*.1).toExponential(2) : "—"],
          ["学习率倍率",l.scale ?? "—"],["连续未突破次数",l.stale ?? "—"],
          ["对起点历史峰值",l.peak != null ? (100*l.peak).toFixed(1)+"%" : "—"]]),
        make("p", "前 5 轮预热，输出头学习率最高 5×10⁻⁵，主干为其 1/10。至少训练 4 个 epoch，连续 2 个 epoch 未改善即早停。恢复验证损失最低时的网络、EMA 与优化器。", "dashboard-note"));
      for (const [ep,loss,val] of l.epochHistory || []) {
        update.append(make("p", "Epoch "+ep+" · 训练 "+loss.toFixed(4)+" · 验证 "+val.toFixed(4)
          +(ep === l.selected ? " · 当前最佳" : ""), "rl-targets"));
      }
    }
    if (!trace) {
      search.append(make("p", data?.phase === "running"
        ? "等待首个自对弈搜索快照…"
        : "自对弈搜索开始后显示候选。", "dashboard-note"));
    }
    if (!continuousMode) renderClassicUpdate(data, run, latest, update);
    if (!trace) return;
    renderTrace(data, trace, preview, search);
  }

  function renderClassicUpdate(data, run, latest, update) {
    if (!run) {
      update.append(make("p", "开始训练后显示当前阶段、epoch 与本轮累计批次进度。", "dashboard-note"));
      return;
    }
    const roundNo = Number(run.round) || Number(data?.round) || 1;
    const totalRounds = Number(data?.rounds) || 0;
    const roundLabel = `第 ${roundNo}${totalRounds ? " / " + totalRounds : ""} 轮`;
    const fixed = (value, digits) => Number.isFinite(value) ? value.toFixed(digits) : "—";
    const stageLine = make("div", "", "rl-stage-line");
    const stageChip = make("span", learningChips[run.stage] || "训练", "rl-stage-chip");
    if (run.stage) stageChip.dataset.stage = run.stage;
    stageLine.append(stageChip, make("span", roundLabel, "rl-stage-round"));
    update.append(stageLine);
    const evaluation = liveEvaluation(data);
    if (evaluation) {
      const summary = evaluationText(evaluation);
      const group = make("div", "", "rl-meter");
      const meter = make("progress");
      meter.max = Math.max(1, Number(evaluation.total) || 1);
      meter.value = Math.max(0, Math.min(meter.max, Number(evaluation.completed) || 0));
      meter.setAttribute("aria-label", summary.title);
      group.append(
        make("span", `${summary.phase} ${evaluation.completed} / ${evaluation.total} 局 · `
          + `${evaluation.wins} 胜 · ${evaluation.draws} 和 · ${evaluation.losses} 负`),
        meter,
      );
      update.append(group, make("p", `${summary.title} · ${summary.meta}`, "rl-targets"));
    }
    if (run.stage === "selfplay" && Number(run.gameTotal) > 0) {
      const games = Math.min(Number(run.gameTotal), Math.max(0, Number(run.games) || 0));
      const parts = [`自对弈 ${games} / ${run.gameTotal} 局`];
      if (Number(run.positions) > 0) parts.push(`已生成 ${run.positions} 个待训练局面`);
      parts.push("生成样本后显示批次进度");
      update.append(make("p", parts.join(" · "), "dashboard-note"));
    } else if (run.batches) {
      const epochs = Math.max(1, Number(run.epochs) || 1);
      const epoch = Math.min(epochs, Math.max(1, Number(run.epoch) || 1));
      const batches = Math.max(1, Number(run.batches) || 1);
      const batch = Math.min(batches, Math.max(0, Number(run.batch) || 0));
      const roundBatches = Number.isFinite(run.roundBatches) && run.roundBatches >= batches
        ? run.roundBatches : batches * epochs;
      const updated = ["save", "evaluate", "complete", "transfer"].includes(run.stage);
      const roundBatch = updated ? roundBatches : Math.min(roundBatches, Math.max(0,
        Number.isFinite(run.roundBatch) ? run.roundBatch : (epoch - 1) * batches + batch));
      const share = roundBatches ? Math.round(100 * roundBatch / roundBatches) : 0;
      const batchText = updated
        ? `参数更新已完成 ${roundBatch} / ${roundBatches} 批 · ${share}%`
        : `本轮累计 ${roundBatch} / ${roundBatches} 批 · ${share}%`;
      const meter = make("progress");
      meter.max = roundBatches;
      meter.value = roundBatch;
      meter.setAttribute("aria-label", batchText);
      const group = make("div", "", "rl-meter");
      group.append(make("span", batchText), meter);
      update.append(group);
      const stateText = updated
        ? run.stage === "save" ? "正在保存检查点"
          : run.stage === "transfer" ? "正在接收远程权重"
          : run.stage === "complete" ? "本轮已完成" : "参数更新完成，正在评估模型"
        : "正在更新网络";
      const epochText = run.stage === "update"
        ? `${epochs > 1 ? `第 ${epoch} / ${epochs} epoch` : "当前 epoch"} · 当前 epoch ${batch} / ${batches} 批`
        : run.stage === "complete" ? `共 ${epochs} epoch · ${roundBatches} 批`
        : `已完成 ${epochs} epoch · 每 epoch ${batches} 批`;
      update.append(make("p", `${stateText} · ${epochText}`, "rl-targets"));
      if (latest?.round === roundNo && Number.isFinite(latest?.policy)) {
        update.append(metricTiles([
          ["策略损失", fixed(latest.policy, 4)], ["价值损失", fixed(latest.value, 4)],
          ["梯度范数", fixed(latest.gradNorm, 3)], ["策略熵（nat）", fixed(latest.policyEntropy, 3)],
          ...(Number.isFinite(data?.learner?.updates) ? [["累计优化批次", String(data.learner.updates)]] : []),
        ]));
      }
    } else {
      const stageText = learningStages[run.stage];
      update.append(make("p", [stageText, "生成样本后显示批次进度"]
        .filter(Boolean).join(" · "), "dashboard-note"));
    }
    if (run.targets) {
      const [loss, draw, win] = run.targets;
      const replay = Number.isFinite(run.replay) ? ` · 回放 ${run.replay} 个局面` : "";
      update.append(make("p", `本轮价值目标分布：+1 胜 ${win} · 0 和 ${draw} · −1 负 ${loss}（按每个局面的待走方统计）${replay}`, "rl-targets"));
    }
  }

  function renderTrace(data, trace, preview, search) {
    const size = snapshotSize(data);
    const letters = "ABCDEFGHIJKLMNO".slice(0, size);
    const side = trace.turn === 1 ? "黑" : "白";
    const coord = move => letters[move % size] + (1 + Math.floor(move / size));
    const pct = value => (100 * value).toFixed(1) + "%";
    const recordText = games => ["W", "D", "L"].map(r => games.split(r).length - 1).join(" / ");
  const signed = value => value > 0 ? "+" + value : String(value).replace("-", "−");
    const card = make("div", "", "rl-example");
    const game = /^\d+-(\d+)$/.exec(data.gameId || "");
    const gameTitle = game ? `第 ${Number(game[1]) + 1} 局` : "观察局";
    card.append(make("h3", preview
      ? `${gameTitle} · 第 ${trace.ply + 1} 手 · ${side}方待走`
      : `${gameTitle} · 第 ${trace.ply} 手 · ${side}下 ${coord(trace.move)}`));
    card.append(make("p", preview
      ? `当前局面搜索价值 ${signed(Number(trace.value.toFixed(2)))}（${side}方视角，−1 到 +1）`
      : `搜索价值 ${signed(Number(trace.value.toFixed(2)))}（${side}方视角，−1 到 +1） · 终局价值目标 ${trace.target === null ? "待定" : signed(trace.target)}`));
    const table = make("table", "", "rl-candidates");
    const captionRow = make("caption", `${preview ? "下一手候选" : "候选点"}（最多 5 个） · 总访问 ${trace.visits} 次`);
    const head = make("thead");
    const headings = make("tr");
    ["落点", "搜索先验", "访问次数", preview ? "访问占比" : "策略目标"].forEach(name => {
      const heading = make("th", name);
      heading.scope = "col";
      headings.append(heading);
    });
    head.append(headings);
    const body = make("tbody");
    trace.candidates.forEach(candidate => {
      const row = make("tr");
      const chosen = !preview && candidate.move === trace.move;
      if (chosen) row.dataset.chosen = "true";
      const point = make("th", coord(candidate.move) + (chosen ? "（实下）" : ""));
      point.scope = "row";
      const probability = candidate.visits / trace.visits;
      const target = make("td", pct(probability), "rl-target");
      target.style.setProperty("--rl-share", (100 * probability) + "%");
      row.append(point, make("td", pct(candidate.prior)), make("td", String(candidate.visits)), target);
      body.append(row);
    });
    table.append(captionRow, head, body);
    card.append(table, make("p", data.profileId === continuousId
      ? "访问占比来自当前搜索。训练时难例会重新搜索，策略目标可能改变，终局胜负保持不变。"
      : preview
      ? "圆点显示实际自对弈搜索的访问占比。自对弈从空盘开始，开局按 τ=0.75 抽样，随后按 τ=0.15 保留低温度变化。策略目标始终使用实际搜索访问占比。"
      : "棋盘棕色圆点是未落子候选的访问热度；数字是访问次数。每手根先验按温度 1.2 平滑并在开局加入 25% Dirichlet 噪声；之后按 τ=0.15 保留低温度变化。重复完整棋局不进入训练。", "rl-caption"));
    search.append(card);
  }

  function subnav(id) {
    const buttons = [...byId(id).querySelectorAll("button[data-panel]")];
    function select(target) {
      for (const button of buttons) {
        const selected = button.dataset.panel === target;
        button.setAttribute("aria-pressed", String(selected));
        byId(button.dataset.panel).hidden = !selected;
      }
    }
    for (const button of buttons) button.addEventListener("click", () => select(button.dataset.panel));
    return select;
  }

  const reportPanel = subnav("report-subnav");
  const rankingFilter = byId("ranking-filter");
  const experimentFilter = byId("experiment-filter");
  let tablesKey;

  function openResult(id, round = 0) {
    reportPanel("report-runs");
    runChoice = id;
    roundPin = Number(round) || 0;
    lastChoice = id === "live" ? (data?.runId || "live") : id;
    renderReport();
    reportSelect.focus();
  }

  function reportTable(host, headers, rows, emptyText) {
    if (!rows.length) {
      host.textContent = emptyText;
      return;
    }
    const table = make("table", "", "report-table");
    const head = make("tr");
    for (const title of headers) head.append(make("th", title));
    table.append(head);
    for (const { values, controls, selected } of rows) {
      const row = make("tr");
      if (selected) row.className = "is-selected";
      for (const value of values) row.append(make("td", String(value)));
      const cell = make("td");
      for (const [title, handler, disabled] of controls) {
        const button = make("button", title, "glass-control dashboard-jump");
        if (title.startsWith("删除")) button.className += " report-delete";
        button.type = "button";
        button.disabled = Boolean(disabled);
        button.onclick = () => handler(button);
        cell.append(button);
      }
      row.append(cell);
      table.append(row);
    }
    host.replaceChildren(table);
  }

  async function recycleResult(run, model) {
    if (actionPending) return;
    const count = run.weightCount ?? run.weights?.length ?? 0;
    const message = model
      ? model.kind === "upload"
        ? "将「" + model.name + "」的训练室副本、导入记录和评估结果移入回收站？原始文件不受影响。"
        : "将「" + model.name + "」的权重和独立评估结果移入回收站？保留训练记录、曲线和其他轮次。"
      : "将 " + formatTime(run.finishedAt) + " 的实验 " + run.id.slice(0, 6) + " 移入回收站？"
        + (count ? "同时删除本机的 " + count + " 个关联权重及其独立评估结果。" : "仅删除本机记录。");
    if (!window.confirm(message)) return;
    const notice = byId("report-management");
    notice.hidden = false;
    notice.textContent = "正在移入回收站…";
    await act(model ? { action: "deleteModel", runId: run.id, round: model.round }
      : { action: "deleteRun", runId: run.id });
    notice.textContent = actionError || (model ? "模型已移入回收站。" : "实验已移入回收站。");
  }

  function renderTables(selectedRound) {
    const busy = actionPending || ["running", "stopping"].includes(data?.phase);
    const key = JSON.stringify([savedRuns, models(), rankingFilter.value, experimentFilter.value,
      runChoice, selectedRound, seed.disabled, data?.pending, historyLoaded, historyFailed, busy]);
    if (key === tablesKey) return;
    tablesKey = key;
    const continueWith = (model, trigger) => {
      actions.continueTraining(trigger);
      setCatalogSeed(model);
    };
    const source = rankingFilter.value;
    const ranked = models().filter(model => model.kind !== "anchor" && (!source ||
      (source === "import" ? ["upload", "custom"].includes(model.kind) : source === model.kind)))
      .sort((left, right) => (displayRating(right) ?? -1) - (displayRating(left) ?? -1));
    const rows = ranked.map(model => {
      const run = savedRuns.find(item => item.id === model.runId);
      const shownRating = displayRating(model);
      const controls = [];
      if (run) controls.push(["查看第 " + model.round + " 轮", () => openResult(run.id, model.round)]);
      if (run && model.playable && actions.prepareModelPlay) {
        controls.push(["加入对弈", trigger => catalogAction("play", model, trigger), actionPending]);
      }
      if (model.seedable) controls.push(["设为起始", trigger => continueWith(model, trigger), seed.disabled || data?.pending]);
      if (run) controls.push(["删除模型", () => recycleResult(run, model), busy]);
      const base = run?.seedRating ?? run?.metrics?.[0]?.startRating;
      return { selected: run?.id === runChoice && model.round === selectedRound,
        values: [window.qixiModelLabel(model.name, shownRating), model.category, scoreText(shownRating),
          base != null && shownRating != null ? signed(shownRating - base) : "—",
          catalogBasis({ ...model, rating: shownRating })], controls };
    });
    reportTable(byId("ranking-list"), ["模型", "来源", "综合 Elo", "较起点", "评估依据", "操作"],
      rows, "暂无此类模型");
    const experiments = [];
    for (const run of sizedRuns()) {
      if (run.kind === "upload") continue;
      const remoteRun = run.retrieved || run.location === "remote";
      const rejected = run.metrics.filter(row => row.accepted === false || (row.gateWdl && row.champion !== row.round)).length;
      const filter = experimentFilter.value;
      if ((filter === "rollback" && !rejected) || (filter === "remote" && !remoteRun)
          || (filter === "local" && remoteRun)) continue;
      const controls = [["查看结果", () => openResult(run.id)]];
      const best = (run.weights || []).filter(weight => weight.rating != null)
        .sort((left, right) => right.rating - left.rating)[0];
      if (best) controls.push(["最佳 · 第 " + best.round + " 轮", () => openResult(run.id, best.round)]);
      const latest = run.weights?.at(-1);
      const runDevice = run.learner?.device || run.metrics.at(-1)?.device
        || run.metrics.findLast?.(row => row.diagnostics?.device)?.diagnostics?.device || "";
      const runCompute = qixiComputeLabel(
        run.compute || (remoteRun ? "远程主机" : "本机"), runDevice, run.location);
      if (latest) controls.push(["继续训练", trigger => continueWith({
        seedKey: run.id + ":" + latest.round, seedable: true }, trigger), seed.disabled || data?.pending]);
      controls.push(["删除实验", () => recycleResult(run), busy]);
      experiments.push({ selected: run.id === runChoice, controls,
        values: [formatTime(run.finishedAt), seedLabel(run), runRange(run), runCompute,
          run.completedRounds + " / " + run.rounds, rejected, scoreText(latest?.rating ?? ratingOf(run, run.completedRounds))] });
    }
    reportTable(byId("experiment-list"), ["结束时间", "起始模型", "训练范围", "计算", "完成轮次", "未晋级", "最佳 Elo", "操作"],
      experiments, historyFailed ? "历史记录读取失败" : historyLoaded ? "暂无符合条件的训练记录" : "正在读取…");
  }

  rankingFilter.addEventListener("change", renderReport);
  experimentFilter.addEventListener("change", renderReport);
  byId("draft-preview").addEventListener("click", () => openResult("live"));
  byId("draft-submit").addEventListener("click", () => act({ action: "submit", runId: data.runId }));
  byId("draft-discard").addEventListener("click", () => {
    if (window.confirm("放弃本次训练？未提交的权重和结果将无法恢复。")) {
      act({ action: "discard", runId: data.runId });
    }
  });

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function metricTiles(entries) {
    const metrics = make("dl", "", "dashboard-metrics");
    for (const [label, value] of entries) {
      const tile = make("div");
      tile.append(make("dt", label), make("dd", String(value)));
      metrics.append(tile);
    }
    return metrics;
  }

  function formatTime(value) {
    if (!value) return "";
    const time = new Date(value);
    return Number.isNaN(time.getTime()) ? "" : time.toLocaleString("zh-CN", { hour12: false });
  }

  const percent = value => (value * 100).toFixed(1) + "%";
  const recordText = games => ["W", "D", "L"].map(r => games.split(r).length - 1).join(" / ");
  const signed = value => (value > 0 ? "+" : "") + value;
  const seed = byId("training-seed");
  seed.addEventListener("change", () => { if (continuous.checked) render(); });
  let builtins = [], catalog = [], remote = false, remoteSeedable = false, seedKey, leaderKey;
  const scoreText = rating => rating == null ? "待评级" : rating + " Elo";
  const ratingOf = (run, i) => run.weights?.find(w => w.round === i)?.rating
    ?? run.metrics[i - 1]?.rating ?? run.metrics[i - 1]?.elo;
  function seedLabel(run) {
    if (run.seedName) return run.seedName;
    if (!run.seed) return "从零训练 · 随机初始化";
    const parent = savedRuns.find(item => item.id === run.seed.split("-")[0]);
    if (!parent) return "历史模型 " + run.seed.slice(0, 6);
    return window.qixiWeightName(parent, Number(run.seed.match(/-r(\d+)/)?.[1]) || parent.completedRounds);
  }

  function models() {
    if (catalog.length) return catalog;
    const choices = [{ id: "anchor:random", key: "", seedKey: "", name: "随机落子基准",
      group: "基准", category: "基准", kind: "anchor", rating: 1000, boardSize: null,
      sizes: [9, 15], seedable: false, playable: false }];
    choices.push(...builtins.map(item => ({ ...item, key: "builtin:" + item.round,
      seedKey: "builtin:" + item.round, group: "内置模型", category: "内置模型", kind: "builtin",
      boardSize: item.boardSize ?? 9, sizes: item.sizes || [9, 15], seedable: true, playable: true })));
    for (const run of savedRuns) {
      if (run.status === "failed") continue;
      for (const weight of (run.weights || []).slice().reverse()) {
        choices.push({ key: run.id + ":" + weight.round, seedKey: run.id + ":" + weight.round,
          name: window.qixiWeightName(run, weight.round), group: run.label ? "导入模型" : "自训模型",
          category: run.label ? "导入模型" : "自训模型", kind: run.kind === "upload" ? "upload" : "training",
          runId: run.id, round: weight.round, rating: weight.rating, boardSize: run.boardSize ?? null,
          sizes: runSizes(run), seedable: true, playable: true,
          evaluable: true });
      }
    }
    return choices;
  }

  function renderSeeds() {
    const choices = remote && !remoteSeedable
      ? []
      : models().filter(item => item.seedable !== false && item.kind !== "anchor"
        && mixedCompatible(item));
    const key = JSON.stringify([remote, remoteSeedable, choices]);
    if (key === seedKey) return;
    seedKey = key;
    const old = seed.value;
    const scratch = make("option", "从零训练 · 随机初始化");
    scratch.value = "";
    seed.replaceChildren(scratch);
    for (const label of ["基准", "内置模型", "自训模型", "导入模型", "已导入对局模型"]) {
      const group = make("optgroup");
      group.label = label;
      for (const item of choices.filter(m => (m.category || m.group) === label)) {
        const option = make("option", window.qixiModelLabel(item.name, displayRating(item)));
        option.value = item.seedKey ?? item.key ?? "";
        group.append(option);
      }
      if (group.children.length) seed.append(group);
    }
    seed.value = choices.some(m => (m.seedKey ?? m.key ?? "") === old) ? old : "";
  }

  function drawLeaders() {
    const host = byId("model-leaders");
    const ranked = models()
      .map(m => ({ ...m, rating: displayRating(m) }))
      .filter(m => m.kind !== "anchor" && m.rating != null)
      .sort((a, b) => b.rating - a.rating);
    const key = JSON.stringify([ranked]);
    if (key === leaderKey) return;
    leaderKey = key;
    host.hidden = !ranked.length;
    if (host.hidden) return;
    const top = ranked[0];
    const tied = ranked.filter(m => m.rating === top.rating);
    const best = ranked.find(m => m.kind !== "builtin");
    const bestCount = ranked.filter(m => m.kind !== "builtin" && m.rating === best?.rating).length;
    const header = make("div", "", "leader-summary");
    for (const [label, model] of [["当前最强" + (tied.length > 1 ? " · " + tied.length + " 个并列" : ""), top],
      ["自训与导入最佳" + (bestCount > 1 ? " · " + bestCount + " 个并列" : ""), best]]) {
      const block = make("div");
      block.append(make("span", label),
        make("strong", model ? window.qixiModelLabel(model.name, model.rating) : "暂无同标准评分"));
      header.append(block);
    }
    const details = make("details");
    details.append(make("summary", "查看排名与评分规则 · " + ranked.length + " 个模型"),
      make("p", "综合 Elo 使用独立于晋级门禁的评估开局，随机落子固定为 1000 Elo，内置模型提供统一校准。每个模型用 6 组评估开局交换黑白，对基准及随机落子各下 12 局；直接交手的胜和负按有上限的 Elo 更新。", "dashboard-note"));
    const list = make("ol");
    for (const model of ranked) {
      const item = make("li");
      item.append(make("span", window.qixiModelLabel(model.name, model.rating)));
      list.append(item);
    }
    details.append(list);
    host.replaceChildren(header, details);
  }

  function catalogBasis(model) {
    if (model.kind === "anchor") return "固定 1000 分";
    const random = model.random;
    const reference = model.reference;
    const parts = [];
    if (random) parts.push("随机 " + recordText(random));
    if (reference) parts.push("基准模型 " + recordText(reference));
    if (model.ratingSource === "evaluation") parts.push("独立复核");
    if (model.ratingVersion === 1) parts.push("旧版评分，可重新评估");
    if (!model.rating && model.kind === "custom") parts.push("对局已可用，等待导入评估");
    return parts.join(" · ") || "待评级";
  }

  function setCatalogSeed(model) {
    if ((remote && !remoteSeedable) || (model.kind !== "anchor" && !model.seedable)) return;
    seed.value = model.seedKey ?? "";
    seed.focus();
  }

  async function catalogAction(action, model, trigger) {
    if (actionPending) return;
    if (action === "play") {
      if (!actions.prepareModelPlay || !model.playable) return;
      actionPending = true;
      actionError = "";
      render();
      try {
        await actions.prepareModelPlay(model, trigger);
      } catch (error) {
        actionError = error.message || "无法准备该模型。";
      } finally {
        actionPending = false;
        render();
      }
    } else if (action === "evaluate") {
      if (!actions.evaluateModel || !model.evaluable || !model.runId) return;
      actionPending = true;
      actionError = "";
      render();
      try {
        await actions.evaluateModel(model, trigger);
      } catch (error) {
        actionError = error.message || "无法开始模型评估。";
      } finally {
        actionPending = false;
        render();
        schedule(0);
      }
    }
  }

  let growthKey;
  function drawGrowth(report, selected) {
    const host = byId("run-growth");
    const metrics = report?.metrics || [];
    const key = JSON.stringify([metrics, report?.weights, selected, report?.phase]);
    if (key === growthKey) return;
    growthKey = key;
    host.hidden = !metrics.length || (!metrics.some(m => m.match) && !report.weights && !report.phase);
    host.replaceChildren();
    if (host.hidden) return;
    const initial = metrics[0]?.startRating;
    const ratings = metrics.map(m => ratingOf(report, m.round));
    const gap = ratings.findIndex(v => v == null);
    const rated = gap < 0 ? ratings : ratings.slice(0, gap);
    if (rated.length && (initial != null || rated.length > 1)) {
      const points = initial == null ? rated : [initial, ...rated];
      const origin = initial ?? rated[0];
      const low = Math.min(...points), high = Math.max(...points);
      const span = Math.max(32, high - low);
      const x = i => 56 + 568 * i / (points.length - 1);
      const y = v => 76 - (v - (low + high) / 2) * 100 / span;
      const view = svg("svg", { viewBox: "0 0 660 155", role: "img", "aria-label": "统一基准 Elo 逐轮变化" });
      for (const value of new Set([low, origin, high])) {
        if (value !== origin && Math.abs(y(value) - y(origin)) < 16) continue;
        view.append(svg("path", { d: `M48 ${y(value)}H644`, stroke: "#ddcfc0", "stroke-dasharray": "4 4" }));
        const label = svg("text", { x: 6, y: y(value) + 4 });
        label.textContent = value;
        view.append(label);
      }
      view.append(svg("polyline", { points: points.map((v,i) => x(i) + "," + y(v)).join(" "),
        stroke: "#a4442c", "stroke-width": 2.5, fill: "none" }));
      points.forEach((value, i) => {
        const number = initial == null ? i + 1 : i;
        const dot = svg("circle", { cx: x(i), cy: y(value), r: number === selected ? 6 : 3.5, fill: "#a4442c" });
        const title = svg("title");
        title.textContent = (number ? "第 " + number + " 轮" : "初始") + " · " + value;
        dot.append(title);
        view.append(dot);
        if (number === selected) {
          const mark = svg("text", { x: x(i), y: Math.max(12, y(value) - 11),
            "text-anchor": "middle", fill: "#a4442c", "font-size": 12, "font-weight": 700 });
          mark.textContent = value;
          view.append(mark);
        }
        if (points.length <= 10 || !i || i === points.length - 1 || (i % Math.ceil(points.length / 10) === 0 && i < points.length - 2)) {
          const tick = svg("text", { x: x(i), y: 149, "text-anchor": "middle" });
          tick.textContent = number ? "第" + number + "轮" : "初始";
          view.append(tick);
        }
      });
      host.append(make("h3", "Elo 变化"), view);
      if (rated.length > 1 && rated.every(value => value === rated[0])) {
        host.append(make("p", "各轮评分暂时相同。随机落子只排除明显不符，后续仍以直接交手和内置基准拉开强弱。", "dashboard-note"));
      }
    }
    const wrap = make("div", "", "report-table-wrap");
    const table = make("table", "", "report-table");
    const hasSelfPlay = metrics.some(row => row.selfPlay);
    const isContinuous = report.profileId === continuousId;
    const head = table.createTHead().insertRow();
    for (const name of ["模型", "Elo", initial == null && ratings[0] != null ? "较第 1 轮" : "较起点",
      "随机落子 · 胜和负", "基准模型 · 胜和负", "对起始模型 · 胜和负", isContinuous ? "对冠军 · 胜和负" : "对上一版 · 胜和负",
      ...(hasSelfPlay ? ["自对弈 · 黑胜/白胜/和", "平均手数", "独立 / 重复", "独立开局"] : [])]) {
      head.append(make("th", name));
    }
    const body = table.createTBody();
    for (const row of metrics) {
      const tr = body.insertRow();
      const i = row.round;
      const result = row.gateWdl ?? row.match;
      const weight = report.weights?.find(w => w.round === i);
      tr.classList.toggle("is-selected", selected === i);
      const button = make("button", "第 " + i + " 轮", "dashboard-jump");
      button.type = "button";
      if (isContinuous && row.rollback) button.append(" · 已回滚");
      else if (isContinuous && row.champion === i) button.append(" · 晋级");
      if (row.accepted === false) {
        button.append(" · 未晋级");
        button.title = "该轮未通过门禁，训练沿用之前晋级的模型。";
      }
      button.onclick = () => { roundPin = i; renderReport(); };
      tr.insertCell().append(button);
      const rating = ratings[i - 1];
      const ref = row.reference;
      const base = initial ?? ratings[0];
      const sideScore = result && result.length % 2 === 0 ? [0, 1].map(offset => {
        const games = [...result].filter((_, index) => index % 2 === offset);
        const points = games.reduce((sum, outcome) => sum + (outcome === "W" ? 1 : outcome === "D" ? 0.5 : 0), 0);
        return percent(points / games.length);
      }) : [];
      const selfPlay = row.selfPlay;
      for (const value of [rating ?? "—", rating != null && base != null ? signed(rating - base) : "—",
        row.random ? recordText(row.random) : weight?.random ? recordText(weight.random) : "—",
        ref ? recordText(ref) : weight?.reference ? recordText(weight.reference) : "—",
        row.baselineWdl ? recordText(row.baselineWdl) : row.vsSeed ? recordText(row.vsSeed) : i === 1 && result ? recordText(result.slice(0, 12)) : "—",
        result ? recordText(result) + (result.length > (isContinuous ? 100 : 36) ? " · 含加赛" : "")
          : !isContinuous && report.phase === "running" && i === metrics.length ? "评估中" : "—",
        ...(hasSelfPlay ? [selfPlay ? `${selfPlay.blackWins} / ${selfPlay.whiteWins} / ${selfPlay.draws}`
          : "—", selfPlay?.averagePlies ?? "—",
        selfPlay && Number.isInteger(selfPlay.uniqueGames) ? `${selfPlay.uniqueGames} / ${selfPlay.duplicateGames ?? 0}` : "—",
        selfPlay && Number.isInteger(selfPlay.uniqueOpenings) ? selfPlay.uniqueOpenings : "—"] : [])]) {
        tr.insertCell().textContent = value;
      }
      if (sideScore.length) {
        tr.cells[6].append(make("span", `黑 ${sideScore[0]} / 白 ${sideScore[1]}`, "gate-scores"));
      }
    }
    wrap.append(table);
    host.append(wrap);
    if (isContinuous) {
      const m = metrics.find(item => item.round === selected) || metrics.at(-1);
      host.append(make("p","每 5 轮对冠军进行 100 局换色评测，得分率达到 52% 再加赛 100 局。对起点另下 200 局。空白轮次未评测，末轮 EMA 可单独评级。","dashboard-note"),
        metricTiles([["当前选中","第 "+m.round+" 轮"],["该轮冠军",m.champion ? "第 "+m.champion+" 轮" : "起始模型"],
          ["训练损失",(m.policy+.5*m.value).toFixed(4)],["验证损失",m.validationLoss?.toFixed(4) ?? "—"],
          ["最佳 / 实际 epoch",m.selected ? m.selected+" / "+m.epochCount : "—"],
          ["学习率",m.lr?.toExponential(2) ?? "—"],["训练 / 验证局面",m.train ? m.train+" / "+m.validation : "—"],
          ["复搜局面",m.reviewed ?? "—"]]));
      return;
    }
    host.append(make("p", "随机落子基准固定 1000 Elo。对上一版先下 36 局，接近均势时换开局再加赛 12 局。胜计 1 分，和计半分，总分低于 52% 时不晋级。独立评估集每轮重测参考模型与随机落子，未晋级轮次显示沿用模型的 Elo。", "dashboard-note"));
    const row = metrics.find(item => item.round === selected);
    const diag = row?.diagnostics;
    if (!diag) return;
    const show = (value, digits = 2) => Number.isFinite(value) ? value.toFixed(digits) : "—";
    host.append(make("h3", `第 ${selected} 轮训练诊断`), metricTiles([
      ["整轮耗时", show(diag.roundSeconds) + " 秒"], ["自对弈", show(diag.selfPlaySeconds) + " 秒"],
      ["参数更新", show(diag.updateSeconds) + " 秒"], ["评估与保存", show(diag.evaluationSeconds) + " 秒"],
      ["学习率", diag.learningRate ?? "—"], ["价值损失权重", diag.valueWeight ?? "—"],
      ["梯度范数 · 均值 / 峰值", show(diag.gradNorm) + " / " + show(diag.maxGradNorm)],
      ["策略熵（nat）", show(diag.policyEntropy, 3)],
      ...(diag.policySource === "mcts-visits" ? [["策略目标", "纯自对弈 · 搜索访问占比"]] : []),
      ...(Number.isInteger(diag.searchActors) ? [["搜索并行度",
        diag.searchActors > 0 ? diag.searchActors + " 个 actor" : "串行"]] : []),
      ...(diag.inferenceBackend ? [["推理路径", qixiInferenceLabel(diag.inferenceBackend)]] : []),
      ...(diag.updatePrecision ? [["更新精度", diag.updatePrecision.toUpperCase()]] : []),
      ...(Number.isInteger(diag.trainEpochs) ? [["训练 epoch / 采用", show(diag.selectedEpoch ?? diag.trainEpochs, 0)
        + " / " + diag.trainEpochs]] : []),
      ...(Number.isInteger(diag.validationSamples) ? [["留出验证样本", diag.validationSamples]] : []),
      ...(Number.isFinite(diag.validationLoss) ? [["留出验证损失", show(diag.validationLoss, 4)]] : []),
      ...(Number.isInteger(row.selfPlay?.assisted) ? [["战术辅助落子", row.selfPlay.assisted]] : []),
      ...(Number.isInteger(row.selfPlay?.uniqueGames) ? [["独立对局 / 重复棋局",
        row.selfPlay.uniqueGames + " / " + (row.selfPlay.duplicateGames ?? 0)]] : []),
      ...(Number.isInteger(row.selfPlay?.uniqueOpenings) ? [["独立开局 / 开局多样性",
        row.selfPlay.uniqueOpenings + " / " + ((row.selfPlay.openingDiversity ?? 0) * 100).toFixed(1) + "%"]] : []),
      ...(Number.isInteger(row.selfPlay?.duplicatePositions) ? [["重复中后盘局面",
        row.selfPlay.duplicatePositions + " / " + ((row.selfPlay.repeatedPositionRate ?? 0) * 100).toFixed(1) + "%"]] : []),
      ...(Number.isFinite(row.selfPlay?.selfPlayPolicyEntropy) ? [["自对弈策略熵（nat）",
        show(row.selfPlay.selfPlayPolicyEntropy, 3)]] : []),
      ...(Number.isInteger(diag.tacticalSamples) ? [["额外战术样本", diag.tacticalSamples]] : []),
      ["晋级得分率", Number.isFinite(row.gateScoreRate) ? percent(row.gateScoreRate) : "—"],
      ...(diag.simulationVisits ? [["模拟搜索 / 评级搜索", diag.simulationVisits + " / " + diag.gateVisits]] : []),
      ...(diag.peakAllocatedMiB ? [["PyTorch 显存峰值", show(diag.peakAllocatedMiB, 1) + " MiB"]] : []),
    ]));
    if (!row.selfPlay?.bySize) return;
    const split = make("div", "", "report-table-wrap");
    const breakdown = make("table", "", "report-table");
    const header = breakdown.createTHead().insertRow();
    for (const label of ["棋盘", "黑胜 / 白胜 / 和", "平均手数", "新局面", "独立 / 重复", "对上一版 · 胜和负"]) {
      header.append(make("th", label));
    }
    const rows = breakdown.createTBody();
    const sizes = new Set([...Object.keys(row.selfPlay.bySize), ...Object.keys(diag.gateBySize || {})]);
    for (const size of [...sizes].sort((a, b) => a - b)) {
      const game = row.selfPlay.bySize[size];
      const wdl = diag.gateBySize?.[size];
      const tr = rows.insertRow();
      for (const value of [size + " 路", game ? [game.blackWins, game.whiteWins, game.draws].join(" / ") : "—",
        game?.averagePlies ?? "—", game?.positions ?? "—",
        game ? (game.uniqueGames ?? "—") + " / " + (game.duplicateGames ?? "—") : "—",
        wdl ? recordText(wdl) : "—"]) {
        tr.insertCell().textContent = value;
      }
    }
    split.append(breakdown);
    host.append(split);
  }

  function renderReport() {
    drawLeaders();
    const retainedRoundOf = report => {
      const explicit = report?.weights?.length
        ? report.weights.at(-1).round
        : report?.checkpointRound ?? report?.learner?.checkpointRound;
      if (Number.isInteger(explicit)) return explicit;
      return (report?.metrics || []).findLast?.(row => row.accepted === true)?.round || 0;
    };
    byId("draft-review").hidden = !data?.pending;
    if (data?.pending) {
      const selected = retainedRoundOf(data);
      const retained = selected
        ? `保留第 ${selected} 轮 · ${scoreText(ratingOf(data, selected))}`
        : `保留起始模型 · ${seedLabel(data)}` +
          (Number.isInteger(data.seedRating) ? ` · ${scoreText(data.seedRating)}` : "");
      setText(byId("draft-summary"), "待提交 " + data.runId.slice(0, 6) + " · "
        + data.metrics.length + " 轮 · " + retained);
      setText(byId("draft-notice"), actionError || (selected
        ? (data.profileId === continuousId
          ? "保留末轮 EMA、晋级冠军、完整断点和日志。末轮 EMA 可单独评级。"
          : "只保存最强权重和完整训练记录。")
        : "没有新权重晋级，成绩已回滚并保留起始模型；提交只记录实验。") + "退出程序会放弃未提交结果。");
      byId("draft-submit").disabled = byId("draft-discard").disabled = actionPending;
      byId("draft-preview").hidden = runChoice === "live" && !byId("report-runs").hidden;
    }
    const hasLive = Boolean(data?.rounds);
    const active = ["running", "stopping"].includes(data?.phase);
    const runs = sizedRuns();
    const liveRecord = data?.runId && runs.find(run => run.id === data.runId);
    const options = hasLive && (!liveRecord || active)
      ? [["live", active ? "当前任务（实时）" : "本次任务"]] : [];
    for (const run of runs) {
      const result = { finished: "已完成", cancelled: "已停止", failed: "未完成" }[run.status] || "任务结果";
      options.push([run.id, run.kind === "upload" ? run.label + " · " + formatTime(run.finishedAt) : [run.id.slice(0, 6), formatTime(run.finishedAt), result].filter(Boolean).join(" · ")]);
    }
    if (runChoice === "live" && liveRecord && !active) runChoice = liveRecord.id;
    const key = JSON.stringify(options);
    if (optionsKey !== key) {
      optionsKey = key;
      reportSelect.replaceChildren(...(options.length ? options : [["", "暂无训练任务"]]).map(([value, label]) => {
        const option = make("option", label);
        option.value = value;
        return option;
      }));
    }
    if (!options.some(([id]) => id === runChoice)) runChoice = options[0]?.[0] ?? "";
    reportSelect.disabled = !options.length;
    reportSelect.value = runChoice;
    const live = runChoice === "live";
    const report = live ? data : runs.find(run => run.id === runChoice);
    const uploaded = report?.kind === "upload";
    const phase = report?.status ?? report?.phase;
    const message = uploaded ? "已导入本机权重 · " + report.label : report ? (phases[phase] || "任务结果") + (report.reportError ? " · 结果记录未能写入磁盘" : "")
      + (historyFailed ? " · 历史结果暂时不可用" : "")
      : historyFailed ? "暂时读不到已保存的结果，正在重试。"
      : historyLoaded ? "还没有训练结果。开始自对弈训练后，这里会跟进本次任务。" : "正在读取训练结果…";
    setText(byId("run-report-state"), message);

    const metrics = report?.metrics || [];
    byId("run-report-metrics").hidden = !metrics.length;
    const files = byId("run-report-files");
    const summary = byId("run-report-summary");
    const reportSizes = report ? runSizes(report) : [];
    const gamesBySize = report ? gamesBySizeText(report.gamesBySize,
      uploaded || reportSizes.length > 1 ? 0 : report.games, reportSizes[0]) : "";
    const reportDevice = report?.learner?.device || metrics.at(-1)?.device
      || metrics.findLast?.(row => row.diagnostics?.device)?.diagnostics?.device || "";
    const reportCompute = report?.compute
      || (report?.location === "remote" ? "远程主机" : report?.location === "local" ? "本机" : "");
    const reportComputeLabel = reportCompute || reportDevice
      ? qixiComputeLabel(reportCompute, reportDevice, report?.location) : "未记录";
    const fields = !report ? [] : [
      ["各尺寸局数", gamesBySize],
      ["起始模型", uploaded ? null : seedLabel(report)],
      ["计算设备", uploaded ? null : reportComputeLabel],
      ["开始时间", formatTime(report.startedAt)],
      ["结束时间", formatTime(report.finishedAt)],
      ["权重（保留）", report.weights ? report.weights.at(-1)?.filename : report.checkpoint && (report.pending || ["running", "stopping"].includes(report.phase)
        ? "临时权重" : report.checkpoint)],
      ["结果记录（本机）", report.manifest],
    ].filter(([, value]) => value);
    if (fields.some(([label]) => label.startsWith("权重")) && !report.pending && !["running", "stopping"].includes(report.phase)) {
      const remote = report.location === "remote" || String(report.checkpoint || "").startsWith("远程：");
      fields.splice(fields.findIndex(([label]) => label.startsWith("权重")), 0,
        ["权重保存位置", remote ? "远程主机 · " + report.compute : "当前棋习目录"]);
    }
    const continuousReport = report?.profileId === continuousId;
    const initial = continuousReport ? report.seedRating : metrics[0]?.startRating;
    const retainedRound = report ? retainedRoundOf(report) : 0;
    const current = report && (uploaded ? ratingOf(report, 1)
      : retainedRound ? ratingOf(report, retainedRound)
        : report.seedRating ?? initial ?? null);
    const best = report && metrics.filter(row => row.accepted !== false && ratingOf(report, row.round) != null)
      .sort((a, b) => ratingOf(report, b.round) - ratingOf(report, a.round))[0];
    const tiedBest = best && metrics.filter(m => m.accepted !== false && ratingOf(report, m.round) === ratingOf(report, best.round));
    const latest = metrics.findLast(row => row.accepted !== false);
    const first = metrics.length ? ratingOf(report, 1) : null;
    const base = initial ?? first;
    const change = base != null && current != null ? current - base : null;
    const legacy = report && base == null && metrics.length && metrics.every(row => row.match && !row.reference);
    const totals = uploaded ? [["导入模型", report.label], ["综合 Elo", scoreText(current)],
      ["文件轮次", report.sourceRound], ["训练范围", runRange(report)]] : report ? [
      ["保留模型", retainedRound
        ? window.qixiWeightName(report, retainedRound)
        : "起始模型 · " + seedLabel(report)],
      [continuousReport ? "末轮 EMA 评级" : "综合 Elo", scoreText(continuousReport ? (retainedRound ? current : null) : current ?? report.seedRating)],
      ["完成轮数", metrics.length + " / " + report.rounds],
      ["总轮数", report.rounds],
      ["总局数", report.games],
      ["总样本", report.samples],
      ["耗时", report.elapsed + " 秒"],
      ["训练范围", runRange(report)],
      ["计算设备", reportComputeLabel],
      ["起始 Elo", initial ?? (first != null ? "未记录" : "—")],
      [legacy ? "旧版相对变化" : initial == null && first != null ? "较第 1 轮" : "较起点", change == null ? legacy ? signed(metrics.at(-1).elo - 1500) + " 分" : "—"
        : change === 0 ? "持平" : signed(change) + " Elo"],
      ...(continuousReport ? [["晋级冠军", latest?.champion ? "第 " + latest.champion + " 轮" : "起始模型"],
        ["冠军盲测 · 胜 / 和 / 负", latest?.blindWdl ? recordText(latest.blindWdl) : "未完成"]] : []),
      ["本次最佳", best ? (tiedBest.length > 1 ? tiedBest.length + " 轮并列" : "第 " + best.round + " 轮") + " · " + ratingOf(report, best.round) : "—"],
    ] : [];
    setText(byId("run-report-title"), uploaded ? "导入记录" : report ? "训练 " + (report.id || report.runId || "").slice(0, 6) : "训练记录");
    const summaryData = JSON.stringify([totals, fields]);
    if (summaryKey !== summaryData) {
      summaryKey = summaryData;
      summary.replaceChildren(...(report ? [metricTiles(totals)] : []));
      byId("run-storage").hidden = !fields.length;
      files.replaceChildren(...fields.flatMap(([name, value]) => [make("dt", name), make("dd", value)]));
    }

    const choice = live ? (data.runId || "live") : runChoice;
    if (choice !== lastChoice) {
      lastChoice = choice;
      roundPin = 0;
    }
    const rounds = metrics.map(entry => entry.round);
    if (roundPin && !rounds.includes(roundPin)) roundPin = 0;
    const roundKey = JSON.stringify(rounds);
    if (roundsKey !== roundKey) {
      roundsKey = roundKey;
      const latestRound = rounds.at(-1);
      reportRound.replaceChildren(...[[0, latestRound ? "跟随最新 · 第 " + latestRound + " 轮" : "跟随最新"],
        ...rounds.map(i => [i, `第 ${i} 轮`])].map(([i, label]) => {
        const option = make("option", label);
        option.value = String(i);
        return option;
      }));
    }
    reportRound.value = String(roundPin);
    const latestButton = byId("run-report-latest");
    if (latestButton) latestButton.hidden = !roundPin;
    const selected = roundPin || rounds.at(-1);
    renderTables(selected);
    drawGrowth(report, selected);
    drawMetrics(metrics, byId("run-report-losses"), selected);
    onReports?.(runs, runChoice, selected);
  }

  let historyKey;
  function renderHistory() {
    const host = byId("room-history-list");
    const runs = sizedRuns();
    const key = JSON.stringify([historyLoaded, historyFailed, runs]);
    if (key === historyKey) return;
    historyKey = key;
    if (!runs.length) {
      host.textContent = historyFailed ? "暂时无法读取训练历史。" : historyLoaded ? "尚无已保存的任务。" : "正在读取训练历史…";
      return;
    }
    const list = make("ul", "", "room-history-list");
    for (const run of runs) {
      const item = make("li");
      const button = make("button", formatTime(run.finishedAt) || run.id, "glass-control dashboard-jump");
      button.type = "button";
      button.dataset.roomRun = run.id;
      const last = run.metrics.at(-1);
      const score = run.weights?.at(-1)?.benchmark;
      let detail = run.kind === "upload" ? `导入 · ${run.label} · 第 ${run.sourceRound} 轮`
        : `${phases[run.status]} · ${run.completedRounds}/${run.rounds} 轮 · ${run.samples} 个局面`;
      if (run.profileId === continuousId && !run.label) {
        detail += " · 连续混训 · " + (last?.champion ? "冠军第 "+last.champion+" 轮" : "冠军为起点")
          + (run.checkpoint ? " · 末轮 EMA" : "");
      }
      detail = runRange(run) + " · " + detail;
      if (!run.label) detail += " · " + seedLabel(run);
      const rating = run.weights?.at(-1)?.rating ?? ratingOf(run, run.completedRounds);
      if (rating != null) detail += " · " + scoreText(rating);
      if (last?.match) detail += " · 对上一版胜率 " + percent(last.winRate);
      if (score) detail += " · 对内置得分率 " + percent(score.scoreRate);
      item.append(button, make("span", detail));
      list.append(item);
    }
    host.replaceChildren(list);
  }

  reportSelect.addEventListener("change", () => {
    runChoice = reportSelect.value;
    roundPin = 0;
    lastChoice = undefined;
    renderReport();
  });
  reportRound.addEventListener("change", () => {
    roundPin = Number(reportRound.value) || 0;
    renderReport();
  });
  byId("run-report-latest").addEventListener("click", () => {
    roundPin = 0;
    renderReport();
  });

  function render() {
    const starting = actionPending && pendingAction === "start";
    renderSeeds();
    if (previewRequested && data && !remote && data.phase === "idle") {
      previewRequested = false;
      continuous.checked = true;
      chooseContinuous();
    }
    if (data?.pending || ["running","stopping"].includes(data?.phase)) {
      continuous.checked = data.profileId === continuousId;
    }
    const preview = continuous.checked && !remote && data?.phase === "idle";
    const selected = preview && models().find(m => (m.seedKey ?? m.key) === seed.value && seed.value);
    const view = preview ? {...data, profileId:continuousId, rounds:Number(rounds.value),
      seedName:selected?.name, seedRating:selected?.rating} : data;
    const isContinuous = view?.profileId === continuousId;
    byId("classic-samples").hidden = isContinuous;
    renderLearning(view);
    const phaseLabels = { idle: "待启动", running: "训练中", stopping: "正在停止",
      cancelled: "已停止", finished: "已完成", failed: "未完成" };
    setText(byId("room-gomoku-title"), "五子棋 · 9～15 路混训");
    const activeRound = data?.phase === "running" && Number(data?.rounds)
      ? " · 第 " + (Number(data.round) || 1) + " / " + data.rounds + " 轮" : "";
    setText(byId("room-gomoku-state"), data?.pending ? "待提交" : starting ? "启动中"
      : (phaseLabels[data?.phase] || "等待数据") + activeRound);
    onSnapshot?.(view);
    if (screen === "history") renderHistory();
    if (screen === "evaluation") onReports?.(sizedRuns(), null);
    const running = data?.phase === "running" || data?.phase === "stopping";
    start.textContent = starting ? "正在启动…" : "开始训练";
    if (running && data.rounds) rounds.value = String(data.rounds);
    start.setAttribute("aria-busy", String(starting));
    start.disabled = !data || running || actionPending || Boolean(data?.pending);
    byId("review-draft").hidden = !data?.pending;
    const stopping = actionPending && pendingAction === "stop";
    stop.textContent = stopping ? "正在停止…" : "停止";
    stop.setAttribute("aria-busy", String(stopping));
    stop.disabled = data?.phase !== "running" || actionPending;
    rounds.disabled = running || actionPending || Boolean(data?.pending);
    continuous.disabled = rounds.disabled || remote;
    simulation.disabled = rounds.disabled || remote || continuous.checked;
    seed.disabled = start.disabled || (remote && !remoteSeedable);
    seed.title = remote && !remoteSeedable
      ? "SSH 别名连接无法上传起始模型，请改用密码连接或从零训练。"
      : "";
    renderSeeds();
    if ((running || data?.pending) && data?.seed) {
      const model = models().find(m => m.file === data.seed || m.sources?.some(src => src.file === data.seed));
      if (model?.seedKey) seed.value = model.seedKey;
    }
    if (running && data.seed === "round-00200.pt") seed.value = "builtin:200";
    for (const id of ["ranking-action-status"]) {
      const node = byId(id);
      if (!node) continue;
      setText(node, actionError);
      node.hidden = !actionError;
    }
    if (screen === "report") renderReport();
    const stageMessages = {
      samples: "自对弈已完成，正在生成训练样本",
      update: "自对弈已完成，正在更新网络",
      save: "正在保存检查点",
      evaluate: "自对弈已完成，正在评估模型并保存检查点",
    };
    const learnInfo = data?.learning || {};
    const stage = learnInfo.stage;
    const updateMessage = isContinuous ? stageLabels[stage] : stage === "update" && Number(learnInfo.epochs) > 0 && Number(learnInfo.batches) > 0
      ? `正在更新网络 · 第 ${learnInfo.epoch || 1} / ${learnInfo.epochs} epoch · ${learnInfo.batch || 0} / ${learnInfo.batches} 批`
      : stageMessages[stage];
    const pendingMessage = pendingAction === "start" ? "正在启动训练，等待训练服务响应…"
      : pendingAction === "stop" ? "正在停止训练…" : "";
    const message = actionError || data?.error || data?.reportError || pendingMessage || (data?.pending ? "训练结果待提交" :
      stage === "transfer" ? "正在接收远程权重" :
      data?.phase === "running" && updateMessage ? "第 " + (data.round || 1) + " 轮 · " + updateMessage :
      data?.phase === "running" && stageLabels[stage] ? "第 " + (data.round || 1) + " 轮 · " + stageLabels[stage] :
      phases[data?.phase]) || "正在连接训练服务…";
    if (status.textContent !== message) status.textContent = message;
    const failure = actionError || data?.error || data?.reportError || "";
    const alert = byId("training-error");
    if (alert.textContent !== failure) alert.textContent = failure;
    alert.hidden = !failure;
    if (!data) return;
    const completed = data.metrics.length;
    const totalRounds = Number(data.rounds) || 0;
    const roundIndex = Number(data.round) || Math.min(totalRounds, completed + 1);
    const learn = data.learning || {};
    const gameTotal = Number(learn.gameTotal) || 0;
    const inRound = Number(data.completedInRound) || 0;
    const roundShare = gameTotal ? Math.min(1, inRound / gameTotal) : 0;
    progress.max = totalRounds || 1;
    progress.value = isContinuous ? completed : totalRounds
      ? Math.max(0, Math.min(totalRounds, roundIndex - 1 + roundShare)) : completed;
    if (totalRounds) {
      const bySize = gamesBySizeText(data.gamesBySize);
      const parts = [
        "第 " + roundIndex + " / " + totalRounds + " 轮",
        data.profileId === continuousId ? (totalRounds < 5 ? "连续混训 · 本次不触发晋级评测" : "连续混训 · 每 5 轮换色评测") : "",
        data.simulationVisits ? "模拟 · 每手 " + data.simulationVisits + " 次搜索" : "",
        gameTotal ? "本轮 " + inRound + " / " + gameTotal + " 局" : "本轮 " + inRound + " 局",
        "累计 " + (data.games || 0) + " 局",
        (data.samples || 0) + " 个训练局面",
        stageLabels[stage] ? "阶段 " + stageLabels[stage] : "",
        data.boardSize ? "当前观察 " + snapshotSize(data) + " 路 · 第 " + (data.ply || 0) + " 手" : "",
        bySize ? "各区 " + bySize : "",
        "范围 " + runRange(data),
        (data.elapsed || 0) + " 秒",
        qixiComputeLabel(data.compute || "本机", qixiSnapshotDevice(data), data.location),
      ];
      details.textContent = parts.filter(Boolean).join(" · ");
    } else {
      details.textContent = continuous.checked
        ? "连续混训 · 从所选权重新开训练，每轮 300 局，回放 20 轮，每 5 轮换色评测，满 100 轮追加 500 局盲测。"
        : "五子棋使用同一份全卷积权重进行 9～15 路混合自对弈，开始后按当前观察棋局显示动态棋盘。";
    }
    checkpoint.hidden = !data.checkpoint || data.pending || running;
    checkpoint.textContent = data.checkpoint ? `最新权重（未启用）：${data.checkpoint}` : "";
    const evaluation = liveEvaluation(data);
    const evaluationSummary = evaluation ? evaluationText(evaluation) : null;
    if (evaluation) {
      boardTitle.textContent = "模型评估棋盘";
      boardNote.textContent = `${evaluationSummary.title} · ${evaluationSummary.meta} · ${evaluationSummary.counts}`;
    } else {
      boardTitle.textContent = "自对弈棋盘";
      boardNote.textContent = isContinuous && !data.gameId ? "等待自对弈，以下为空棋盘。" : defaultBoardNote;
    }
    const boardLabel = evaluation
      ? `${snapshotSize(data)} 路五子棋模型评估棋盘，${evaluationSummary.title}，第 ${evaluation.game.ply} 手`
      : "";
    drawBoard(
      data.board,
      data.last,
      evaluation ? null : data.learning?.example,
      snapshotSize(data),
      data.gameId,
      board,
      boardLabel,
    );
    renderRoomEvaluation(view);
    drawMetrics(data.metrics);
  }

  function schedule(delay = 550) {
    clearTimeout(timer);
    if (screen && !actionPending) timer = setTimeout(refresh, delay);
  }

  async function refresh() {
    const observed = ++sequence;
    try {
      const next = await api("/api/training");
      if (observed !== sequence) return;
      data = next;
      if (next.builtins) builtins = next.builtins;
      if (next.models) catalog = next.models;
      render();
      if (["room", "report", "history", "evaluation"].includes(screen) && Date.now() - historyAt >= 1200) {
        historyAt = Date.now();
        try {
          const history = await api("/api/training-reports");
          if (observed !== sequence) return;
          savedRuns = history.runs;
          renderSeeds();
          historyLoaded = true;
          historyFailed = false;
        } catch {
          if (observed !== sequence) return;
          historyFailed = true;
        }
        if (screen === "report") renderReport();
        if (screen === "history") renderHistory();
        if (screen === "evaluation") onReports?.(sizedRuns(), null);
      }
    } catch {
      if (observed === sequence) {
        status.textContent = "无法连接训练服务，正在重试…";
        if (screen === "report" && !historyLoaded) setText(byId("run-report-state"), status.textContent);
      }
    } finally {
      if (observed === sequence) schedule();
    }
  }

  async function act(payload) {
    if (actionPending) return;
    ++sequence;
    actionPending = true;
    pendingAction = payload.action;
    actionError = "";
    render();
    try {
      data = await api("/api/training", payload);
      if (payload.action === "start") {
        runChoice = "live";
        roundPin = 0;
        lastChoice = undefined;
      }
      if (["submit", "discard"].includes(payload.action)) {
        historyAt = 0;
        runChoice = payload.action === "submit" ? payload.runId : "";
        roundPin = 0;
        lastChoice = undefined;
        reportPanel("report-runs");
      }
    } catch (error) {
      actionError = error.message || "操作未完成";
    } finally {
      if (["deleteModel", "deleteRun"].includes(payload.action)) historyAt = 0;
      actionPending = false;
      pendingAction = "";
      render();
      schedule(0);
    }
  }

  start.addEventListener("click", () => {
    if (!rounds.reportValidity()) return;
    const [key, number] = seed.value.split(":");
    const source = key === "builtin" ? { builtin: Number(number) }
      : key === "custom" ? { custom: seed.value.slice(key.length + 1) }
      : key ? { runId: key, round: Number(number) } : {};
    const profileId = !remote && continuous.checked ? continuousId : "gomoku-mixed-v1";
    const mode = profileId !== continuousId && !remote && simulation.checked ? { simulation: true } : {};
    act({ action: "start", rounds: Number(rounds.value), profileId, ...source, ...mode });
  });
  stop.addEventListener("click", () => act({ action: "stop" }));
  return {
    show(view) {
      if (screen === view) return;
      screen = view;
      ++sequence;
      if (["room", "report", "history", "evaluation"].includes(screen)) historyAt = 0;
      if (screen === "report") renderReport();
      if (screen === "history") renderHistory();
      if (screen === "evaluation") onReports?.(sizedRuns(), null);
      schedule(0);
    },
    openCurrentReport() {
      reportPanel("report-runs");
      const activeNow = ["running", "stopping"].includes(data?.phase);
      const saved = savedRuns.find(run => run.id === data?.runId);
      runChoice = (!activeNow && saved?.id) || (data?.rounds ? "live" : "");
      roundPin = 0;
      lastChoice = runChoice === "live" ? (data?.runId || "live") : runChoice;
      renderReport();
    },
    showEvaluation() { reportPanel("report-models"); },
    setRemote(value, kind) {
      const seedable = Boolean(value && kind === "password");
      if (remote === value && remoteSeedable === seedable) return;
      remote = value;
      rounds.max = remote ? "20" : "100";
      byId("simulation-label").hidden = remote;
      byId("continuous-label").hidden = remote;
      if (remote) continuous.checked = false;
      simulation.disabled = remote || rounds.disabled;
      remoteSeedable = seedable;
      renderSeeds();
      seed.disabled = !data || Boolean(data?.pending) || actionPending || (remote && !remoteSeedable)
        || ["running", "stopping"].includes(data?.phase);
      seed.title = remote && !remoteSeedable
        ? "SSH 别名连接无法上传起始模型，请改用密码连接或从零训练。"
        : "";
    },
    setSeed(id, round) {
      renderSeeds();
      if (remote && !remoteSeedable) return;
      seed.value = id + ":" + round;
      seed.focus();
      seed.scrollIntoView({ block: "center" });
    },
    rememberUpload(run) {
      ++sequence;
      savedRuns = [run, ...savedRuns.filter(item => item.id !== run.id)];
      runChoice = run.id;
      roundPin = 0;
      lastChoice = undefined;
      render();
      if ((!remote || remoteSeedable) && !seed.disabled) seed.value = run.id + ":1";
      schedule(0);
    },
    selectSavedRun(id, round) {
      reportPanel("report-runs");
      runChoice = id;
      roundPin = Number(round) || 0;
      lastChoice = id === "live" ? (data?.runId || "live") : id;
      renderReport();
    },
  };
};
