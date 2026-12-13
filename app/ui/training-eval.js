"use strict";

window.createQixiTrainingEvaluation = function createQixiTrainingEvaluation(api, actions) {
  const byId = id => document.getElementById(id);
  const panel = byId("checkpoint-eval");
  const choose = byId("checkpoint-eval-run");
  const upload = byId("checkpoint-upload");
  let round;
  const train = byId("checkpoint-train");
  const start = byId("checkpoint-eval-start");
  const stop = byId("checkpoint-eval-stop");
  const play = byId("checkpoint-eval-play");
  const report = byId("checkpoint-eval-report");
  const path = "/api/training-evaluation";
  let location, saved = [], selected = "", statusData, busy = false, busyAction = "", playing = false;
  let seq = 0, timer, error = "", optionsKey, resultKey;
  const phases = {
    idle: "",
    running: "正在运行换色对局…",
    stopping: "正在停止评估…",
    cancelled: "评估已停止，未保存不完整的结果。",
    finished: "",
    failed: "模型评估未完成。",
  };
  const labels = { win: "胜", draw: "和", loss: "负" };
  const selectedRun = () => saved.find(run => run.id === selected);
  const selectedWeight = run => run?.weights?.find(w => w.round === round);
  const archive = () => round === (selectedRun()?.checkpointRound ?? selectedRun()?.completedRounds) ? undefined : round;
  const canUse = run => Boolean(selectedWeight(run) && run?.checkpoint && run.location === "local" && run.completedRounds > 0
    && ["finished", "cancelled"].includes(run.status));
  const runSizes = run => Array.isArray(run?.trainingSizes) && run.trainingSizes.length
    ? run.trainingSizes.map(Number).filter(size => size >= 9 && size <= 15)
    : [Number(run?.boardSize) || 9];
  function sizesLabel(sizes) {
    const list = [...new Set((Array.isArray(sizes) ? sizes : []).map(Number)
      .filter(size => size >= 9 && size <= 15))].sort((left, right) => left - right);
    const use = list.length ? list : [9];
    if (use.length === 1) return use[0] + " 路";
    const contiguous = use.every((size, index) => !index || size === use[index - 1] + 1);
    if (contiguous && use[0] === 9 && use.at(-1) === 15) return "9～15 路";
    if (contiguous) return use[0] + "～" + use.at(-1) + " 路";
    return use.map(size => size + " 路").join("、");
  }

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
    byId("checkpoint-details").hidden = !state?.results?.length;
    if (!state || state.status === "idle") return;
    const score = state.scoreRate == null ? "—" : (state.scoreRate * 100).toFixed(1) + "%";
    const randomScore = state.randomScoreRate == null ? "—" : (state.randomScoreRate * 100).toFixed(1) + "%";
    const ranges = Array.isArray(state.trainingSizes) && state.trainingSizes.length
      ? state.trainingSizes : runSizes(selectedRun());
    for (const [label,value] of [
      ["训练范围", sizesLabel(ranges)],
      ["比较基准", state.baseline], ["完成对局", state.games + " / " + state.totalGames],
      ["对内置200", state.wins + " 胜 · " + state.draws + " 和 · " + state.losses + " 负"],
      ["内置200得分率", score],
      ["对随机落子", state.randomWins + " 胜 · " + state.randomDraws + " 和 · " + state.randomLosses + " 负"],
      ["随机基准得分率", randomScore], ["评估 Elo", state.rating ?? (state.saved ? "旧版评估" : "—")],
      ["用时", state.elapsed + " 秒"],
    ]) {
      const tile = el("div");
      tile.append(el("dt", label), el("dd", String(value)));
      tiles.append(tile);
    }
    const drawGames = (title, games) => {
      if (!games?.length) return;
      host.append(el("h3", title));
      const table = el("table");
      table.className = "report-table";
      const header = el("tr");
      for (const column of ["开局", "棋盘", "新权重执色", "结果", "对局手数"]) {
        const th = el("th", column);
        th.scope = "col";
        header.append(th);
      }
      const head = el("thead");
      head.append(header);
      const body = el("tbody");
      for (const row of games) {
        const tr = el("tr");
        for (const text of [row.opening, row.size ? row.size + " 路" : "—",
          row.side === "black" ? "黑" : "白", labels[row.result], row.plies]) {
          tr.append(el("td", String(text)));
        }
        body.append(tr);
      }
      table.append(head, body);
      host.append(table);
    };
    drawGames("对内置第 200 轮", state.results);
    drawGames("对随机落子基准", state.randomResults);
  }

  function render() {
    if (!location) return;
    const choices = saved.filter(run => run.status !== "failed").flatMap(run => (run.weights || []).slice().reverse().map(w =>
      [run.id + ":" + w.round, window.qixiWeightName(run, w.round)]));
    const key = JSON.stringify(choices);
    if (key !== optionsKey) {
      optionsKey = key;
      choose.replaceChildren(...[["", "暂无选中的已保存任务"], ...choices].map(([id, text]) => {
        const option = el("option", text);
        option.value = id;
        return option;
      }));
    }
    choose.value = selected ? selected + ":" + round : "";
    choose.disabled = !choices.length || busy || playing;
    byId("checkpoint-eval-picker").hidden = location !== "room";
    const run = selectedRun();
    upload.disabled = busy || playing;
    const state = statusData?.runId === selected ? statusData : null;
    const working = ["running", "stopping"].includes(state?.status);
    const allowed = canUse(run);
    start.disabled = !allowed || busy || playing || working;
    train.hidden = !allowed;
    train.disabled = start.disabled || byId("training-seed").disabled;
    train.title = train.disabled ? "请在本机训练空闲时设置起始模型" : "";
    stop.hidden = !working;
    stop.disabled = busy || state?.status === "stopping";
    play.disabled = !allowed || busy || playing;
    play.textContent = playing ? "正在验证并导入…" : "用此模型对弈";
    report.hidden = location !== "room" || !run;
    const weight = selectedWeight(run);
    const rating = state?.rating ?? weight?.rating;
    const metric = run?.metrics?.[round - 1];
    const initial = run?.metrics?.[0]?.startRating;
    const delta = rating != null && initial != null ? rating - initial : null;
    const summary = allowed ? [
      location === "report" ? window.qixiWeightName(run, round) : "",
      sizesLabel(runSizes(run)),
      rating == null ? "待评估" : rating + " Elo",
      delta == null ? "" : "较起点 " + (delta > 0 ? "+" : "") + delta,
      metric?.match ? "对上一版胜率 " + (metric.winRate * 100).toFixed(0) + "%" : "",
    ].filter(Boolean).join("　·　") : run?.location === "remote" ? "请取回 SSH 权重后导入。"
      : run ? "所选轮次没有可用的本机权重。" : "完成训练或导入 .pt 后即可评估。";
    setText("checkpoint-eval-source", summary);
    const submitting = busyAction === "start";
    start.textContent = submitting ? "正在提交评估…" : rating == null ? "评估 Elo" : "重新评估 Elo";
    start.setAttribute("aria-busy", String(submitting));
    stop.textContent = busyAction === "stop" ? "正在停止…" : "停止评估";
    const busyMessage = busyAction === "start" ? "正在提交模型评估，等待评估服务响应…"
      : busyAction === "stop" ? "正在停止评估…"
      : busyAction === "upload" ? "正在导入权重…"
      : "";
    drawResult(allowed ? state : null);
    const message = busyMessage || (allowed && state?.error) || (allowed && state?.ratingAdjustmentReason)
      || (allowed && state ? phases[state.status] : "");
    setText("checkpoint-eval-status", error || message || "");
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
      const data = await api(path + "?runId=" + encodeURIComponent(id) + (archive() ? "&round=" + round : ""));
      if (seq !== revision) return;
      statusData = data;
      render();
    } catch {
      if (seq === revision && !statusData) setText("checkpoint-eval-status", "暂时读不到评估记录，正在重试。");
    } finally {
      if (seq === revision) schedule();
    }
  }

  function select(id, index) {
    const run = saved.find(r => r.id === id);
    const next = index ?? run?.weights?.at(-1)?.round;
    if (id === selected && round === next) return;
    round = next;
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
    busyAction = action;
    error = "";
    const runId = selected, index = round;
    render();
    try {
      const data = await api(path, { action, runId, round: archive() });
      if (selected === runId && round === index) statusData = data;
    } catch (err) {
      if (selected === runId && round === index) error = err.message;
    } finally {
      busy = false;
      busyAction = "";
      render();
      schedule(0);
    }
  }

  upload.addEventListener("click", async () => {
    if (busy || playing) return;
    busy = true;
    busyAction = "upload";
    ++seq;
    error = "";
    render();
    try {
      const response = await api("/api/action", { action: "uploadTrainingWeight", args: {} });
      if (response.uploadError) throw new Error(response.uploadError);
      if (response.uploadedRun) {
        const run = response.uploadedRun;
        actions.uploaded(run);
        select(run.id, 1);
      }
    } catch (err) {
      error = err.message;
    } finally {
      busy = false;
      busyAction = "";
      render();
      schedule(0);
    }
  });
  train.addEventListener("click", () => actions.setSeed(selected, round, train));
  start.addEventListener("click", () => evaluate("start"));
  stop.addEventListener("click", () => evaluate("stop"));
  choose.addEventListener("change", () => {
    const [id, index] = choose.value.split(":");
    select(id, Number(index));
    render();
  });
  report.addEventListener("click", event => { if (selectedRun()) actions.openReport(selected, event.currentTarget, round); });
  play.addEventListener("click", async event => {
    if (playing || busy || !canUse(selectedRun())) return;
    const trigger = event.currentTarget;
    playing = true;
    error = "";
    ++seq;
    render();
    try {
      await actions.preparePlay(selected, trigger, archive());
    } catch (err) {
      error = err.message;
    } finally {
      playing = false;
      render();
      schedule(0);
    }
  });

  return {
    update(runs, runId, index) {
      saved = runs;
      if (runId != null) select(saved.some(run => run.id === runId) ? runId : "", index);
      else if (!selectedRun()) select(location === "room" ? saved.find(run => run.weights?.length)?.id || "" : "");
      render();
    },
    async evaluateModel(runId, index) {
      select(runId, index);
      render();
      byId("checkpoint-eval-status").scrollIntoView({ block: "center" });
      await evaluate("start");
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
