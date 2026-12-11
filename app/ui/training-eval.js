"use strict";

window.createQixiTrainingEvaluation = function createQixiTrainingEvaluation(api, actions) {
  const byId = id => document.getElementById(id);
  const panel = byId("checkpoint-eval");
  const choose = byId("checkpoint-eval-run");
  const start = byId("checkpoint-eval-start");
  const stop = byId("checkpoint-eval-stop");
  const play = byId("checkpoint-eval-play");
  const report = byId("checkpoint-eval-report");
  const path = "/api/training-evaluation";
  let location, saved = [], selected = "", statusData, busy = false, playing = false;
  let seq = 0, timer, error = "", optionsKey, resultKey;
  const phases = {
    idle: "尚未评估，不影响手动选择此权重。",
    running: "正在运行换色对局…",
    stopping: "正在停止评估…",
    cancelled: "评估已停止，未保存不完整的结果。",
    finished: "评估完成。",
    failed: "模型评估未完成。",
  };
  const labels = { win: "胜", draw: "和", loss: "负" };
  const selectedRun = () => saved.find(run => run.id === selected);
  const canUse = run => Boolean(run?.checkpoint && run.location === "local" && run.completedRounds > 0
    && ["finished", "cancelled"].includes(run.status));

  function el(tag, text) {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function setText(id, text) {
    const node = byId(id);
    if (node.textContent !== text) node.textContent = text;
  }

  function drawResult(state) {
    const key = JSON.stringify(state);
    if (key === resultKey) return;
    resultKey = key;
    const tiles = byId("checkpoint-eval-results");
    const host = byId("checkpoint-eval-games");
    tiles.replaceChildren();
    host.replaceChildren();
    if (!state || state.status === "idle") return;
    const score = state.scoreRate == null ? "—" : (state.scoreRate * 100).toFixed(1) + "%";
    for (const [label,value] of [
      ["比较基准", state.baseline], ["完成对局", state.games + " / " + state.totalGames],
      ["新权重战绩", state.wins + " 胜 · " + state.draws + " 和 · " + state.losses + " 负"],
      ["得分率", score], ["每手搜索访问", state.visitsPerMove], ["用时", state.elapsed + " 秒"],
    ]) {
      const tile = el("div");
      tile.append(el("dt", label), el("dd", String(value)));
      tiles.append(tile);
    }
    if (!state.results.length) return;
    const table = el("table");
    table.className = "report-table";
    const header = el("tr");
    for (const column of ["开局", "新权重执色", "结果", "对局手数"]) {
      const th = el("th", column);
      th.scope = "col";
      header.append(th);
    }
    const head = el("thead");
    head.append(header);
    const body = el("tbody");
    for (const row of state.results) {
      const tr = el("tr");
      for (const text of [row.opening, row.side === "black" ? "黑" : "白", labels[row.result], row.plies]) {
        tr.append(el("td", String(text)));
      }
      body.append(tr);
    }
    table.append(head, body);
    host.append(table);
  }

  function render() {
    if (!location) return;
    const choices = saved.map(run => {
      const stamp = new Date(run.finishedAt);
      const title = Number.isFinite(stamp.valueOf()) ? stamp.toLocaleString("zh-CN", { hour12: false }) : run.id;
      return [run.id, title + " · " + run.completedRounds + " 轮"];
    });
    const key = JSON.stringify(choices);
    if (key !== optionsKey) {
      optionsKey = key;
      choose.replaceChildren(...[["", "暂无选中的已保存任务"], ...choices].map(([id, text]) => {
        const option = el("option", text);
        option.value = id;
        return option;
      }));
    }
    choose.value = selected;
    choose.disabled = !choices.length || busy || playing;
    byId("checkpoint-eval-picker").hidden = location !== "room";
    const run = selectedRun();
    const state = statusData?.runId === selected ? statusData : null;
    const working = ["running", "stopping"].includes(state?.status);
    const allowed = canUse(run);
    start.disabled = !allowed || busy || playing || working;
    stop.hidden = !working;
    stop.disabled = busy || state?.status === "stopping";
    play.disabled = !allowed || busy || playing;
    play.textContent = playing ? "正在验证并导入…" : "用此权重开新局";
    report.hidden = location !== "room" || !run;
    if (!run) {
      setText("checkpoint-eval-source", "训练结束并保存本机权重后，可在这里评估或开新局。");
    } else if (run.location === "remote") {
      setText("checkpoint-eval-source", "权重保留在 SSH 主机，请先取回 .pt，再从对弈的「模型调试」导入。本机不会自动复制远程权重。");
    } else if (!allowed) {
      setText("checkpoint-eval-source", "这份训练报告没有可用的已保存权重。");
    } else {
      setText("checkpoint-eval-source", "权重：" + run.checkpoint + "。打开开局设置不会改动当前棋局。");
    }
    let message = allowed ? (state ? phases[state.status] : "正在读取评估记录…") : "";
    if (state?.saved && allowed) message += " 结果已保存到 app/runs/local-training/" + selected + "-evaluation.json。";
    setText("checkpoint-eval-status", error || (allowed && state?.error) || message || "");
    drawResult(allowed ? state : null);
  }

  function schedule(delay = 750) {
    clearTimeout(timer);
    if (location && !busy && !playing && canUse(selectedRun())) timer = setTimeout(refresh, delay);
  }

  async function refresh() {
    if (panel.closest("[hidden]")) return schedule();
    const revision = ++seq;
    const id = selected;
    try {
      const data = await api(path + "?runId=" + encodeURIComponent(id));
      if (seq !== revision) return;
      statusData = data;
      render();
    } catch {
      if (seq === revision && !statusData) setText("checkpoint-eval-status", "暂时读不到评估记录，正在重试。");
    } finally {
      if (seq === revision) schedule();
    }
  }

  function select(id) {
    if (id === selected) return;
    selected = id;
    statusData = undefined;
    error = "";
    ++seq;
    schedule(0);
  }

  async function evaluate(action) {
    if (busy || playing || !canUse(selectedRun())) return;
    ++seq;
    busy = true;
    error = "";
    const runId = selected;
    render();
    try {
      const data = await api(path, { action, runId });
      if (selected === runId) statusData = data;
    } catch (err) {
      if (selected === runId) error = err.message;
    } finally {
      busy = false;
      render();
      schedule(0);
    }
  }

  start.addEventListener("click", () => evaluate("start"));
  stop.addEventListener("click", () => evaluate("stop"));
  choose.addEventListener("change", () => { select(choose.value); actions.selectReport?.(selected); render(); });
  report.addEventListener("click", event => { if (selectedRun()) actions.openReport(selected, event.currentTarget); });
  play.addEventListener("click", async event => {
    if (playing || busy || !canUse(selectedRun())) return;
    const trigger = event.currentTarget;
    playing = true;
    error = "";
    ++seq;
    render();
    try {
      await actions.preparePlay(selected, trigger);
    } catch (err) {
      error = err.message;
    } finally {
      playing = false;
      render();
      schedule(0);
    }
  });

  return {
    update(runs, runId) {
      saved = runs;
      if (runId != null) select(saved.some(run => run.id === runId) ? runId : "");
      else if (!selectedRun()) select(location === "room" ? saved[0]?.id || "" : "");
      render();
    },
    show(next) {
      if (next === location) return;
      location = next;
      ++seq;
      panel.hidden = !next;
      if (next) byId(next === "room" ? "room-eval-mount" : "report-eval-mount").append(panel);
      render();
      schedule(0);
    },
  };
};
