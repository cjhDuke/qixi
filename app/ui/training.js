"use strict";

window.createQixiTraining = function createQixiTraining(api, onSnapshot, onReports) {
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
  let screen, timer, sequence = 0, actionPending = false, data;
  let savedRuns = [], historyLoaded = false, historyFailed = false, historyAt = 0;
  const reportSelect = byId("run-report-select");
  const reportRound = byId("run-report-round");
  let runChoice = "", optionsKey, roundsKey, summaryKey, lastChoice;
  const chartKeys = new WeakMap();
  let boardKey, actionError = "";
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

  function drawBoard(stones, last, trace) {
    const key = JSON.stringify([stones, last, trace]);
    if (boardKey === key) return;
    boardKey = key;
    const view = svg("svg", { viewBox: "-8 -8 252 252", role: "img", "aria-label": "9 路五子棋自对弈棋盘及 MCTS 候选访问热度" });
    for (let i = 0; i < 9; i++) {
      const p = 18 + 26 * i;
      view.append(svg("path", { d: `M18 ${p}H226 M${p} 18V226`, fill: "none", stroke: "currentColor", "stroke-width": 1 }));

      const col = svg("text", { x: p, y: 4, "text-anchor": "middle", fill: "currentColor", "font-size": 9 });
      col.textContent = "ABCDEFGHI"[i];
      const row = svg("text", { x: 1, y: p + 3, "text-anchor": "middle", fill: "currentColor", "font-size": 9 });
      row.textContent = i + 1;
      view.append(col, row);
    }
    if (trace?.move === last) {
      for (const candidate of trace.candidates) {
        if (candidate.move === last || !candidate.visits || stones[candidate.move]) continue;
        const cx = 18 + 26 * (candidate.move % 9), cy = 18 + 26 * Math.floor(candidate.move / 9);
        const share = candidate.visits / trace.visits;
        const circle = svg("circle", { cx, cy, r: 5 + 7 * Math.sqrt(share), fill: "#a9583e",
          "fill-opacity": 0.25 + 0.55 * share, stroke: "#844329", "stroke-width": 1 });
        const title = svg("title");
        title.textContent = `MCTS 访问 ${candidate.visits} 次（${(share * 100).toFixed(1)}%）`;
        circle.append(title);
        view.append(circle);
        const count = svg("text", { x: cx, y: cy + 3, "text-anchor": "middle", fill: "#2d1b13",
          "font-size": 8, "font-weight": 700 });
        count.textContent = candidate.visits;
        view.append(count);
      }
    }
    stones.forEach((side, index) => {
      if (!side) return;
      const cx = 18 + 26 * (index % 9), cy = 18 + 26 * Math.floor(index / 9);
      view.append(svg("circle", { cx, cy, r: 11, fill: side === 1 ? "#28221e" : "#fff9ec", stroke: "#59493b" }));
      if (index === last) view.append(svg("circle", { cx, cy, r: 3, fill: side === 1 ? "#fff9ec" : "#28221e" }));
    });
    board.replaceChildren(view);
  }

  function drawMetrics(metrics, container = losses, round) {
    const key = JSON.stringify([metrics, round]);
    if (chartKeys.get(container) === key) return;
    chartKeys.set(container, key);
    if (container === losses) empty.hidden = metrics.length !== 0;
    container.replaceChildren();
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

  function renderLearning(data) {
    const run = data?.learning;
    const key = JSON.stringify([run, data?.phase, data?.rounds]);
    if (key === learningKey) return;
    learningKey = key;
    const update = byId("training-update");
    const search = byId("training-trace");
    update.replaceChildren(make("h2", "样本与网络更新", "report-panel-title"));
    search.replaceChildren(make("h2", "本轮搜索快照", "report-panel-title"));
    if (!run?.batches) update.append(make("p", "自对弈生成样本后，这里显示实际批次进度和价值目标。", "dashboard-note"));
    if (!run?.example) search.append(make("p", "开始自对弈后，这里显示第一局的真实候选点。", "dashboard-note"));
    if (!run) return;
    if (run.batches) {
      const batchText = `已更新 ${run.batch} / ${run.batches} 批`;
      const meter = make("progress");
      meter.max = run.batches;
      meter.value = run.batch;
      meter.setAttribute("aria-label", batchText);
      const group = make("div", "", "rl-meter");
      group.append(make("span", batchText), meter);
      update.append(group);
    }
    if (run.targets) {
      const [loss, draw, win] = run.targets;
      update.append(make("p", `本轮价值目标分布：+1 胜 ${win} · 0 和 ${draw} · −1 负 ${loss}（按每个局面的待走方统计）`, "rl-targets"));
    }
    const trace = run.example;
    if (!trace) return;
    const side = trace.turn === 1 ? "黑" : "白";
    const coord = move => "ABCDEFGHI"[move % 9] + (1 + Math.floor(move / 9));
    const pct = value => (100 * value).toFixed(1) + "%";
    const signed = value => value > 0 ? "+" + value : String(value).replace("-", "−");
    const card = make("div", "", "rl-example");
    card.append(make("h3", `第 1 局 · 第 ${trace.ply} 手 · ${side}下 ${coord(trace.move)}`));
    card.append(make("p", `搜索价值 ${signed(Number(trace.value.toFixed(2)))}（${side}方视角，−1 到 +1） · 终局价值目标 ${trace.target === null ? "待定" : signed(trace.target)}`));
    const table = make("table", "", "rl-candidates");
    const captionRow = make("caption", `候选点（最多 5 个） · 总访问 ${trace.visits} 次`);
    const head = make("thead");
    const headings = make("tr");
    ["落点", "搜索先验", "访问次数", "策略目标"].forEach(name => {
      const heading = make("th", name);
      heading.scope = "col";
      headings.append(heading);
    });
    head.append(headings);
    const body = make("tbody");
    trace.candidates.forEach(candidate => {
      const row = make("tr");
      const chosen = candidate.move === trace.move;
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
    card.append(table, make("p", "棋盘棕色圆点是未落子候选的访问热度；数字是访问次数。搜索先验含探索噪声（网络策略 75%、噪声 25%）。策略目标取访问比例，自对弈按这个比例抽样落子。", "rl-caption"));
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

  function renderReport() {
    const hasLive = Boolean(data?.rounds);
    const active = ["running", "stopping"].includes(data?.phase);
    const liveRecord = data?.runId && savedRuns.find(run => run.id === data.runId);
    const options = hasLive && !liveRecord ? [["live", active ? "当前任务（实时）" : "本次任务"]] : [];
    for (const run of savedRuns) {
      const result = { finished: "已完成", cancelled: "已停止", failed: "未完成" }[run.status] || "任务结果";
      options.push([run.id, [formatTime(run.finishedAt), result, run.compute].filter(Boolean).join(" · ")]);
    }
    if (runChoice === "live" && liveRecord) runChoice = liveRecord.id;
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
    const report = live ? data : savedRuns.find(run => run.id === runChoice);
    onReports?.(savedRuns, runChoice);
    const phase = report?.status ?? report?.phase;
    const message = report ? (phases[phase] || "任务结果") + (report.reportError ? " · 结果记录未能写入磁盘" : "")
      + (historyFailed ? " · 历史结果暂时不可用" : "")
      : historyFailed ? "暂时读不到已保存的结果，正在重试。"
      : historyLoaded ? "还没有训练结果。开始自对弈训练后，这里会跟进本次任务。" : "正在读取训练结果…";
    setText(byId("run-report-state"), message);

    const metrics = report?.metrics || [];
    byId("run-report-metrics").hidden = !metrics.length;
    const files = byId("run-report-files");
    const summary = byId("run-report-summary");
    const fields = !report ? [] : [
      ["计算位置", report.compute || "本机"],
      ["开始时间", formatTime(report.startedAt)],
      ["结束时间", formatTime(report.finishedAt)],
      ["权重（未自动启用）", report.checkpoint],
      ["结果记录（本机）", report.manifest],
    ].filter(([, value]) => value);
    if (report?.checkpoint) {
      const remote = report.location === "remote" || report.checkpoint.startsWith("远程：");
      fields.splice(fields.findIndex(([label]) => label.startsWith("权重")), 0,
        ["权重保存位置", remote ? "远程主机 · " + report.compute : "当前棋习目录"]);
    }
    const totals = report ? [
      ["已完成轮次", `${report.completedRounds ?? metrics.length} / ${report.rounds}`],
      ["自对弈局数", report.games], ["训练局面", report.samples], ["用时", report.elapsed + " 秒"],
    ] : [];
    const summaryData = JSON.stringify([totals, fields]);
    if (summaryKey !== summaryData) {
      summaryKey = summaryData;
      summary.replaceChildren(...(report ? [metricTiles(totals)] : []));
      files.hidden = !fields.length;
      files.replaceChildren(...fields.flatMap(([name, value]) => [make("dt", name), make("dd", value)]));
    }

    const choice = live ? (data.runId || "live") : runChoice;
    let round = choice === lastChoice ? Number(reportRound.value) : 0;
    lastChoice = choice;
    const rounds = metrics.map(entry => entry.round);
    const roundKey = JSON.stringify(rounds);
    if (roundsKey !== roundKey) {
      roundsKey = roundKey;
      reportRound.replaceChildren(...[[0, "跟随最新"], ...rounds.map(i => [i, `第 ${i} 轮`])].map(([i, label]) => {
        const option = make("option", label);
        option.value = String(i);
        return option;
      }));
    }
    if (!rounds.includes(round)) round = 0;
    reportRound.value = String(round);
    drawMetrics(metrics, byId("run-report-losses"), round || metrics.at(-1)?.round);
  }

  let historyKey;
  function renderHistory() {
    const host = byId("room-history-list");
    const key = JSON.stringify([historyLoaded, historyFailed, savedRuns]);
    if (key === historyKey) return;
    historyKey = key;
    if (!savedRuns.length) {
      host.textContent = historyFailed ? "暂时无法读取训练历史。" : historyLoaded ? "尚无已保存的任务。" : "正在读取训练历史…";
      return;
    }
    const list = make("ul", "", "room-history-list");
    for (const run of savedRuns) {
      const item = make("li");
      const button = make("button", formatTime(run.finishedAt) || run.id, "glass-control dashboard-jump");
      button.type = "button";
      button.dataset.roomRun = run.id;
      item.append(button, make("span", `${phases[run.status]} · ${run.completedRounds}/${run.rounds} 轮 · ${run.samples} 个局面`));
      list.append(item);
    }
    host.replaceChildren(list);
  }

  reportSelect.addEventListener("change", () => { runChoice = reportSelect.value; renderReport(); });
  reportRound.addEventListener("change", renderReport);

  function render() {
    renderLearning(data);
    const phaseLabels = { idle: "待启动", running: "训练中", stopping: "正在停止",
      cancelled: "已停止", finished: "已完成", failed: "未完成" };
    setText(byId("room-gomoku-state"), phaseLabels[data?.phase] || "等待数据");
    onSnapshot?.(data);
    if (screen === "report") renderReport();
    if (screen === "history") renderHistory();
    if (screen === "evaluation") onReports?.(savedRuns, null);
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
    drawBoard(data.board, data.last, data.learning?.example);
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
      render();
      if (["report", "history", "evaluation"].includes(screen) && Date.now() - historyAt >= 1200) {
        historyAt = Date.now();
        try {
          const history = await api("/api/training-reports");
          if (observed !== sequence) return;
          savedRuns = history.runs;
          historyLoaded = true;
          historyFailed = false;
        } catch {
          if (observed !== sequence) return;
          historyFailed = true;
        }
        if (screen === "report") renderReport();
        if (screen === "history") renderHistory();
        if (screen === "evaluation") onReports?.(savedRuns, null);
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
  return {
    show(view) {
      if (screen === view) return;
      screen = view;
      ++sequence;
      if (["report", "history", "evaluation"].includes(screen)) historyAt = 0;
      if (screen === "report") renderReport();
      if (screen === "history") renderHistory();
      if (screen === "evaluation") onReports?.(savedRuns, null);
      schedule(0);
    },
    openCurrentReport() {
      reportPanel("report-runs");
      runChoice = savedRuns.find(run => run.id === data?.runId)?.id || (data?.rounds ? "live" : "");
      renderReport();
    },
    showEvaluation() { reportPanel("report-models"); },
    selectSavedRun(id) {
      reportPanel("report-runs");
      runChoice = id;
      renderReport();
    },
  };
};
