"use strict";

const byId = id => document.getElementById(id);
const session = document.querySelector('meta[name="qixi-session"]')?.content;
const boardView = window.createQixiBoard(byId("board"), point => runAction("place", { point }));
const gameNames = { go19: "围棋", go9: "围棋", gomoku: "9 路五子棋", gomoku15: "15 路五子棋" };
const gameLabels = { go19: "19 路围棋", go9: "9 路围棋", gomoku: "9 路五子棋", gomoku15: "15 路五子棋" };
const gameRules = {
  go19: "面积计分 · 白贴 7.5 点",
  go9: "面积计分 · 白贴 7.5 点",
  gomoku: "9 × 9 自由规则 · 五连及以上获胜",
  gomoku15: "15 × 15 自由规则 · 五连及以上获胜",
};

let state;
let showMoveNumbers = false;
let showHeatmap = false;
let stateText;
let draft;
let setupTrigger;
let modelDebugOpen = false;
let modelDebugTrigger;
let notice;
let mainView = "play";
let trainingMode = "gomoku";
let pending = false;
let requestVersion = 0;
let connectionLost = false;
let recordLibrary = null;
let recordLibraryError = "";
let recordLibraryBusy = false;
let recordLibraryTrigger;
let recordLibraryFilters = { game: "all", status: "all" };
let recordLibraryOpen = false;
let recordLibraryInstance = 0;
let branchDeleteError = "";
let branchDeleteTarget = null;

function updateText(element, value) {
  const text = String(value ?? "");
  if (element.textContent !== text) element.textContent = text;
}

function applyState(next, origin) {
  const text = JSON.stringify(next);
  if (stateText === text && !connectionLost) return;
  state = next;
  stateText = text;
  connectionLost = false;
  if (draft) {
    const options = currentOpponents(draft.type);
    if (!options.includes(draft.opponent)) draft.opponent = options[0];
  }
  render(origin);
}

async function api(endpoint, payload) {
  const response = await fetch(endpoint, {
    method: payload ? "POST" : "GET",
    headers: { "X-Qixi-Session": session, ...(payload && { "Content-Type": "application/json" }) },
    cache: "no-store",
    ...(payload && { body: JSON.stringify(payload) }),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "桌面服务暂时无法完成该操作。");
  return body;
}

async function refresh() {
  const observed = requestVersion;
  try {
    if (!pending) {
      const next = await api("/api/state");
      if (!pending && observed === requestVersion) applyState(next);
    }
  } catch {
    if (observed === requestVersion && !pending) {
      connectionLost = true;
      updateText(byId("turn-label"), "正在连接本机对局服务…");
    }
  } finally {
    setTimeout(refresh, state?.busy ? 190 : 650);
  }
}

async function runAction(action, args = {}, origin) {
  if (!state || pending || !session) return false;
  pending = true;
  requestVersion += 1;
  try {
    applyState(await api("/api/action", { action, args }), origin);
    return true;
  } catch (error) {
    notice = { title: "操作未完成", text: error.message };
    render();
    return false;
  } finally {
    pending = false;
    render();
  }
}

async function runLibraryAction(action, args = {}) {
  if (!state || pending || !session) return false;
  const managing = action === "renameRecord" || action === "deleteRecord";
  pending = recordLibraryBusy = true;
  recordLibraryError = "";
  requestVersion += 1;
  render();
  try {
    const { recordLibrary: library, recordOpened, recordOpenError, recordManageError: manageError, ...snapshot } =
      await api("/api/action", { action, args });
    if (library) recordLibrary = library;
    applyState(snapshot);
    if (action === "openRecord") {
      if (recordOpened) showOpenedGame();
      else recordLibraryError = recordOpenError;
    } else if (action === "openRecentRecord") {
      if (snapshot.recentRecordError) {
        recordLibraryError = snapshot.recentRecordError;
      } else {
        showOpenedGame();
      }
    }
    return manageError || true;
  } catch {
    if (!managing) recordLibraryError = "棋谱操作未完成，请重试。";
    return false;
  } finally {
    pending = recordLibraryBusy = false;
    render();
  }
}

function openRecordLibrary(trigger) {
  if (!state || pending) return;
  recordLibraryTrigger = trigger;
  recordLibraryError = "";
  recordLibraryOpen = true;
  // A previous native dialog may still be dispatching its final close event.
  recordLibraryInstance += 1;
  runLibraryAction("listRecords");
}

async function openRecentRecord(id) {
  if (recordLibraryOpen) return runLibraryAction("openRecentRecord", { id });
  if (await runAction("openRecentRecord", { id })) {
    if (state.recentRecordError) byId("recent-records-title").focus();
    else showOpenedGame();
  }
}

function currentOpponents(type) {
  return state?.opponents[type] || [];
}

function afterDialogClose(id, callback) {
  const dialog = byId(id);
  if (dialog?.open) dialog.addEventListener("close", callback, { once: true });
  else requestAnimationFrame(callback);
}

function closeRecordLibrary(onClose) {
  recordLibraryOpen = false;
  recordLibraryError = "";
  afterDialogClose("glass-record-library-dialog", onClose);
  render();
}

function showOpenedGame() {
  mainView = "play";
  closeRecordLibrary(() => {
    window.scrollTo(0, 0);
    byId("board").focus({ preventScroll: true });
  });
}

function openSetup(trigger) {
  if (!state || pending) return;
  const { game: type, side, opponent } = state;
  const options = currentOpponents(type);
  draft = { type, side, opponent: preferredOpponent(type, opponent, options) };
  setupTrigger = trigger;
  render();
}

async function prepareTrainingPlay(runId, trigger) {
  if (!state || pending || !session) throw new Error("正在处理其他操作，请稍候。");
  const from = mainView;
  pending = true;
  requestVersion += 1;
  render();
  try {
    const { trainingWeight, trainingWeightError, ...snapshot } = await api("/api/action", {
      action: "importTrainingWeight", args: { runId },
    });
    applyState(snapshot);
    if (!trainingWeight) throw new Error(trainingWeightError || "未能导入该训练权重。");
    if (mainView === from && !trigger.closest("[hidden]")) {
      draft = { type: "gomoku", side: snapshot.side === "执白" ? "执白" : "执黑",
        opponent: trainingWeight, trainingOpponent: trainingWeight };
      setupTrigger = trigger;
    }
  } finally {
    pending = false;
    render();
  }
}

function preferredOpponent(type, current, options = currentOpponents(type)) {
  const game = type === "go19" || type === "go9" ? "go" : "gomoku";
  const preferred = state?.modelDebug?.weights?.[game];
  if (preferred && options.includes(preferred)) return preferred;
  return options.includes(current) ? current : options[0];
}

function changeType(type) {
  if (!draft) return;
  const options = currentOpponents(type);
  draft = {
    ...draft,
    type,
    opponent: preferredOpponent(type, draft.opponent, options),
  };
  render();
}

function changeSetting(patch) {
  if (!draft) return;
  draft = { ...draft, ...patch };
  render();
}

async function startGame() {
  if (!draft) return;
  const { type, side, opponent, trainingOpponent } = draft;
  const args = { game: type, side, opponent };
  if (opponent === trainingOpponent && (type === "gomoku" || type === "gomoku15")) args.followChosen = true;
  if (await runAction("newGame", args)) {
    draft = undefined;
    mainView = "play";
    render();
  }
}

const trainingRoom = window.QixiTrainingRoom.create(document, api);
const evaluationView = window.createQixiTrainingEvaluation(api, {
  preparePlay: prepareTrainingPlay,
  openReport(id, trigger) {
    trainingView.selectSavedRun(id);
    actions.report(trigger);
    byId("report-open-training").focus({ preventScroll: true });
  },
});
const trainingView = window.createQixiTraining(api, snapshot => {
  trainingRoom.gomoku(snapshot);
  if (mainView === "training") trainingRoom.render("gomoku", roomSelection.gomoku);
}, (runs, id) => evaluationView.update(runs, id));
const computeDialog = byId("compute-dialog");
const computeForm = byId("compute-form");
const computeKeys = ["play", "training", "contribution"];
const computeAliases = () => Object.fromEntries(computeKeys.map(role => [role, computeForm.elements.namedItem(role).value.trim()]));
let computeRevision = 0;

function openCompute() {
  if (!state || computeDialog.open) return;
  for (const role of computeKeys) computeForm.elements.namedItem(role).value = state.remoteCompute?.[role] || "";
  byId("compute-error").hidden = true;
  byId("compute-check-result").hidden = true;
  computeDialog.showModal();
}

byId("compute-open").addEventListener("click", openCompute);
byId("training-room-compute").addEventListener("click", openCompute);
byId("compute-cancel").addEventListener("click", () => computeDialog.close());
computeForm.addEventListener("input", () => {
  computeRevision += 1;
  byId("compute-check-result").hidden = true;
});
byId("compute-check").addEventListener("click", async event => {
  const button = event.currentTarget;
  const aliases = [...new Set(Object.values(computeAliases()).filter(Boolean))];
  const preview = byId("compute-check-result");
  const version = ++computeRevision;
  preview.hidden = false;
  if (!aliases.length) {
    updateText(preview, "未填 SSH 别名，三个任务都使用本机。");
    return;
  }
  button.disabled = true;
  updateText(preview, "正在检查 SSH 和远程环境…");
  try {
    const messages = await Promise.all(aliases.map(async alias => {
      try {
        const status = await api("/api/compute-check", { alias });
        const capabilities = [["analysis", "围棋"], ["gomoku", "五子棋"], ["training", "自对弈训练"], ["contribution", "贡献"]]
          .filter(([key]) => status[key]).map(([, label]) => label);
        return `${alias}：${capabilities.join("、") || "没有可用任务"}；PyTorch CUDA ${status.cuda ? "可用" : "未检测到"}`;
      } catch (error) {
        return `${alias}：${error.message}`;
      }
    }));
    if (version === computeRevision && computeDialog.open) updateText(preview, messages.join("\n"));
  } finally {
    button.disabled = false;
  }
});
computeForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (pending || !session) return;
  const args = computeAliases();
  const submit = computeForm.querySelector('button[type="submit"]');
  const errorBox = byId("compute-error");
  errorBox.hidden = true;
  submit.disabled = pending = true;
  requestVersion += 1;
  try {
    applyState(await api("/api/action", { action: "setRemoteCompute", args }));
    computeDialog.close();
  } catch (error) {
    updateText(errorBox, error.message);
    errorBox.hidden = false;
  } finally {
    submit.disabled = pending = false;
    render();
  }
});

const actions = {
  openCompute,
  play(trigger) {
    const origin = trigger?.getBoundingClientRect();
    if (mainView !== "play") {
      mainView = "play";
      render(origin);
    } else {
      runAction("play", {}, origin);
    }
  },
  training(trigger) {
    mainView = trainingMode === "go" ? "contribute" : "training";
    render(trigger?.getBoundingClientRect());
  },
  report(trigger) {
    mainView = "report";
    render(trigger?.getBoundingClientRect());
  },
  review: trigger => runAction("review", {}, trigger?.getBoundingClientRect()),
  previous: () => runAction("previous"),
  next: () => runAction("next"),
  hint: () => runAction("hint"),
  restart: () => runAction("restart"),
  compare: () => runAction("compare"),
  pass: () => runAction("pass"),
  practiceStep: () => runAction("practiceStep"),
  practiceReset: () => runAction("practiceReset"),
  practiceExit: () => runAction("practiceExit"),
  practiceSave: () => runAction("practiceSave"),
  practiceLine: line => runAction("practiceLine", { line }),
  openRecordLibrary,
  openRecentRecord,
  manageRecord: (kind, record, title) => runLibraryAction(kind === "rename" ? "renameRecord" : "deleteRecord",
    kind === "rename" ? { id: record.id, revision: record.revision, title } : { id: record.id, revision: record.revision }),
  confirmDeleteBranch(index) {
    const branch = state?.branches?.find(item => item.index === index);
    if (!branch || state.branchRevision == null) return;
    branchDeleteError = "";
    branchDeleteTarget = { index, revision: state.branchRevision, ply: branch.ply };
    render();
  },
  closeDeleteBranch() {
    if (!branchDeleteTarget) return;
    branchDeleteTarget = null;
    branchDeleteError = "";
    afterDialogClose("glass-branch-delete-dialog", () => byId("branch-list").closest("details").querySelector("summary").focus());
    render();
  },
  async deleteBranch() {
    if (!branchDeleteTarget || pending) return;
    const target = branchDeleteTarget;
    pending = true;
    requestVersion += 1;
    branchDeleteError = "";
    render();
    try {
      const { branchDeleteError: deleteError, ...snapshot } = await api("/api/action", { action: "deleteBranch", args: { index: target.index, revision: target.revision } });
      branchDeleteError = deleteError || "";
      applyState(snapshot);
      if (!branchDeleteError) actions.closeDeleteBranch();
    } catch {
      branchDeleteError = "分支删除未完成，请检查后端连接并重试。";
    } finally { pending = false; render(); }
  },
  refreshRecentRecords: () => runAction("refreshRecentRecords"),
  analyze: () => runAction("analyze"),
  score: () => runAction("score"),
  resume: () => runAction("resume"),
  branch: index => runAction("branch", { index }),
  closeRecordLibrary() {
    const trigger = recordLibraryTrigger;
    closeRecordLibrary(() => trigger?.focus({ preventScroll: true }));
  },
  changeRecordLibraryFilter(key, value) {
    recordLibraryFilters = { ...recordLibraryFilters, [key]: value };
    render();
  },
  refreshRecordLibrary: () => runLibraryAction("listRecords"),
  openExternalRecord: () => runLibraryAction("openRecord"),
  importModels: () => runAction("importModels"),
  toggleModelAnalysis: () => runAction("toggleModelAnalysis"),
  openModelDebug(trigger) {
    if (!state || pending) return;
    modelDebugTrigger = trigger;
    modelDebugOpen = true;
    render();
  },
  closeModelDebug() {
    modelDebugOpen = false;
    afterDialogClose("glass-model-debug-dialog", () => modelDebugTrigger?.focus({ preventScroll: true }));
    render();
  },
  saveModelDebug: (settings, weights, analysis) => runAction("setModelDebug", { settings, weights, analysis }),
  importModelWeight: game => runAction("importModelWeight", { game }),
  installCloudEngine: () => runAction("installCloudEngine"),
  selectCloudEngine: () => runAction("selectCloudEngine"),
  startCloudTraining: (username, password, games, backend, device) => runAction("startCloudTraining", { username, password, games, backend, device }),
  stopCloudTraining: () => runAction("stopCloudTraining"),
  forceStopCloudTraining: () => runAction("forceStopCloudTraining"),
  openSetup,
  closeSetup() {
    draft = undefined;
    render();
  },
  startGame,
  changeType,
  changeSetting,
  opponents: currentOpponents,
  rules: type => gameRules[type],
  toggleMoveNumbers() {
    showMoveNumbers = !showMoveNumbers;
    render();
  },
  toggleHeatmap() {
    showHeatmap = !showHeatmap;
    render();
  },
  jump(ply) {
    if (state?.mode === "practice") return;
    runAction("jump", { ply });
  },
  closeNotice() {
    notice = undefined;
    render();
  },
};

const lessonList = byId("lessons");
let lessonSignature;

function renderLessons() {
  const signature = JSON.stringify(state.lessons);
  if (signature !== lessonSignature) {
    lessonSignature = signature;
    lessonList.replaceChildren(...state.lessons.map(({ index, ply }) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "lesson glass-control";
      row.dataset.index = index;
      const title = document.createElement("span");
      title.textContent = "第 " + ply + " 手";
      row.append(title);
      row.addEventListener("click", async () => {
        if (await runAction("lesson", { index }) && row.isConnected) {
          row.classList.remove("lesson-rebound");
          // A second activation of the same row starts a fresh CSS animation.
          void row.offsetWidth;
          row.classList.add("lesson-rebound");
        }
      });
      row.addEventListener("animationend", () => row.classList.remove("lesson-rebound"));
      return row;
    }));
  }
  for (const row of lessonList.children) {
    row.setAttribute("aria-pressed", String(Number(row.dataset.index) === state.selectedLesson));
  }
}

const roomModeButtons = [...document.querySelectorAll("[data-room-mode]")];
const roomTabs = byId("training-room-tabs");
const roomPanes = window.QixiTrainingRoom.tabs;
const roomSelection = { go: "overview", gomoku: "overview" };
let renderedRoomMode;

function selectRoomPane(key, focus = false) {
  roomSelection[trainingMode] = key;
  render();
  if (focus) byId("room-" + trainingMode + "-tab-" + key)?.focus({ preventScroll: true });
}

function renderRoomTabs() {
  const mode = trainingMode;
  const panes = roomPanes[mode];
  if (renderedRoomMode !== mode) {
    renderedRoomMode = mode;
    const previous = document.activeElement;
    const keepFocus = roomTabs.contains(previous);
    updateText(byId("training-sidebar-title"), mode === "go" ? "围棋 / 贡献阶段" : "五子棋 / 训练阶段");
    roomTabs.replaceChildren(...panes.map(([key, title, target], index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.id = "room-" + mode + "-tab-" + key;
      button.setAttribute("role", "tab");
      button.setAttribute("aria-controls", target);
      const numeral = document.createElement("span");
      numeral.className = "training-tab-number";
      numeral.textContent = String(index + 1).padStart(2, "0");
      numeral.setAttribute("aria-hidden", "true");
      const body = document.createElement("span");
      const label = document.createElement("strong");
      label.textContent = title;
      button.setAttribute("aria-label", title);
      body.append(label);
      button.append(numeral, body);
      button.addEventListener("click", () => selectRoomPane(key));
      button.addEventListener("keydown", event => {
        let next;
        switch (event.key) {
          case "ArrowUp": case "ArrowLeft": next = (index + panes.length - 1) % panes.length; break;
          case "ArrowDown": case "ArrowRight": next = (index + 1) % panes.length; break;
          case "Home": next = 0; break;
          case "End": next = panes.length - 1; break;
          default: return;
        }
        event.preventDefault();
        selectRoomPane(panes[next][0], true);
      });
      return button;
    }));
    if (keepFocus) byId("room-" + mode + "-tab-" + roomSelection[mode])?.focus({ preventScroll: true });
  }
  for (const [key] of panes) {
    const button = byId("room-" + mode + "-tab-" + key);
    const selected = roomSelection[mode] === key;
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
  }
  const selected = roomSelection[mode];
  for (const [key, target] of [["overview", "room-live-overview"], ["compute", "room-compute-pane"]]) {
    const panel = byId(target);
    panel.hidden = selected !== key;
    panel.setAttribute("aria-labelledby", "room-" + mode + "-tab-" + key);
  }
  byId("training-overview").hidden = roomSelection.gomoku !== "overview";
  for (const [key, , target] of roomPanes.gomoku) {
    if (key !== "overview" && key !== "compute") byId(target).hidden = mode !== "gomoku" || roomSelection.gomoku !== key;
  }
}
for (const button of roomModeButtons) button.addEventListener("click", () => {
  if (trainingMode === button.dataset.roomMode) return;
  trainingMode = button.dataset.roomMode;
  actions.training();
});

byId("training-room-control").addEventListener("click", () => {
  selectRoomPane("overview");
  const control = byId("training-control-title");
  control.scrollIntoView({ block: "center" });
  control.focus({ preventScroll: true });
});
byId("room-open-evaluation").addEventListener("click", event => {
  trainingView.showEvaluation();
  actions.report(event.currentTarget);
  byId("report-open-training").focus({ preventScroll: true });
});
byId("room-history-list").addEventListener("click", event => {
  const choice = event.target.closest("[data-room-run]");
  if (!choice) return;
  trainingView.selectSavedRun(choice.dataset.roomRun);
  actions.report(choice);
  byId("report-open-training").focus({ preventScroll: true });
});
byId("training-open-report").addEventListener("click", event => {
  trainingView.openCurrentReport();
  actions.report(event.currentTarget);
  byId("report-open-training").focus({ preventScroll: true });
});
byId("report-open-training").addEventListener("click", event => {
  actions.training(event.currentTarget);
  byId("training-open-report").focus({ preventScroll: true });
});

function render(origin) {
  const mode = state?.mode || "play";
  const reviewing = mode !== "play";
  const practice = state?.practice || null;
  const route = mainView === "play" && reviewing ? "review" : mainView;
  const inRoom = mainView === "training" || mainView === "contribute";
  const pageName = inRoom ? "room" : mainView;
  const pages = { play: byId("desk"), room: byId("training-room"), report: byId("report-view") };
  const page = pages[pageName];
  const pane = byId(reviewing ? "review" : "coach");
  const revealingPage = page.hidden;
  const reveal = revealingPage ? page : mainView === "play" && pane.hidden ? pane : null;
  for (const [name, element] of Object.entries(pages)) element.hidden = name !== pageName;
  byId("training-room-control").hidden = trainingMode !== "gomoku";
  byId("training-view").hidden = trainingMode !== "gomoku";
  byId("contribution-view").hidden = trainingMode !== "go";
  for (const button of roomModeButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.roomMode === trainingMode));
  }
  renderRoomTabs();
  const cloudPhase = state?.cloudTraining?.phase;
  const cloudLabels = { idle: "待启动", installing: "安装中", starting: "准备中", running: "贡献中", stopping: "正在停止", stopped: "已停止", failed: "未完成", error: "未完成" };
  updateText(byId("room-go-state"), cloudLabels[cloudPhase] || (cloudPhase ? "待启动" : "等待数据"));
  byId("glass-main-actions").hidden = mainView !== "play";
  byId("glass-analysis-shortcut").hidden = mainView !== "play";
  const roomTab = inRoom && trainingMode === "gomoku" ? roomSelection.gomoku : null;
  if (session) {
    evaluationView.show(mainView === "report" ? "report" : roomTab === "evaluation" ? "room" : null);
    trainingView.show(inRoom
      ? ["history", "evaluation"].includes(roomTab) ? roomTab : "room"
      : mainView === "report" ? "report" : null);
    trainingRoom.monitor(inRoom && roomSelection[trainingMode] === "compute");
  }
  if (inRoom) {
    trainingRoom.go(state?.cloudTraining);
    trainingRoom.configured("go", state?.remoteCompute?.contribution);
    trainingRoom.configured("gomoku", state?.remoteCompute?.training);
    trainingRoom.render(trainingMode, roomSelection[trainingMode]);
  }
  const trainHost = state?.remoteCompute?.training;
  updateText(byId("training-compute"), trainHost ? `下次训练：远程 · ${trainHost}` : "下次训练：本机 CPU");
  const playHost = state?.remoteCompute?.play;
  updateText(byId("compute-open"), playHost && mainView === "play" ? `远程算力 · ${playHost}` : "远程算力");

  if (state) {
    const coachContent = byId("coach-content");
    const coachHost = byId(reviewing ? "review-hint" : "coach");
    if (coachContent.parentElement !== coachHost) coachHost.append(coachContent);
    byId("coach").hidden = reviewing;
    byId("review").hidden = !reviewing;
    byId("review-empty").hidden = haveOriginalMoves();
    byId("review-content").hidden = !haveOriginalMoves() && state.branches.length === 0;
    updateText(byId("screen-title"), mode === "practice" ? "关键手练习" : mode === "branch" ? "重下分支" : reviewing ? "棋谱复盘" : gameNames[state.game] + "对局");
    const modeLabel = byId("mode-label");
    modeLabel.hidden = mode === "play";
    updateText(modeLabel, mode === "practice" ? "关键手练习" : mode === "branch" ? "重下分支" : "原局回放");
    updateText(byId("turn-label"), state.status);
    byId("turn-stone").hidden = reviewing || state.ended;
    byId("turn-stone").classList.toggle("light", state.turn === -1);
    updateText(byId("move-number"), state.moves ? "第 " + state.moves + " 手" : "等待首手");
    byId("last-move").hidden = !state.lastLabel;
    byId("move-separator").hidden = !state.lastLabel;
    updateText(byId("last-move"), state.lastLabel ? "末手 " + state.lastLabel : "");
    byId("board-tools").hidden = mode === "practice" || (!state.moves && !state.canPass && !state.canScore && !state.canResume && !state.candidates?.length);
    updateText(byId("review-step"), state.moves + " / " + state.total);
    byId("review-nav").hidden = mode === "practice";
    byId("practice-panel").hidden = !practice;
    byId("review-coach").hidden = Boolean(practice);
    byId("review-extras").hidden = Boolean(practice);
    const lineNames = { trial: "我的走法", actual: "实战", reference: "参考变化" };
    if (practice) {
      updateText(byId("practice-line"), "当前线路 · " + lineNames[practice.line]);
      updateText(byId("practice-instruction"), state.busy ? "正在分析应手…" : state.notes);
    }
    updateText(byId("coach-message"), state.notes || "落子前可向教练获取提示。");
    updateText(byId("summary-game"), gameLabels[state.game]);
    updateText(byId("summary-opponent"), state.opponent);
    updateText(byId("summary-side"), state.side);
    byId("side-stone").classList.toggle("light", state.side === "执白");
    renderLessons();
    byId("branch-empty").hidden = state.branches.length !== 0;
    renderRecentRecordMessages();
    renderWinrateChart("winrate-chart-play", reviewing ? [] : state.curve, state.moves, false);
    renderWinrateChart("winrate-chart-review", reviewing ? state.curve : [], state.moves, true);
    boardView.render({ ...state, showMoveNumbers, showHeatmap });
  }

  window.renderQixiGlass({
    route, draft, setupTrigger, notice, modelDebugOpen, modelDebugTrigger,
    modelDebug: state?.modelDebug, modelDebugBusy: Boolean(state?.busy),
    analysisShortcut: state?.analysisShortcut,
    cloudTraining: state?.cloudTraining, remoteCompute: state?.remoteCompute,
    trainingRoomPane: roomSelection.go,
    recordLibraryOpen, recordLibraryInstance, recordLibraryTrigger, recordLibrary, recordLibraryFilters,
    recordLibraryError, recordLibraryBusy, branchDeleteTarget, branchDeleteError, pending,
    canPrevious: Boolean(state?.canPrevious),
    canNext: Boolean(state?.canNext),
    canRestart: Boolean(state && !state.ended && state.mode === "review"),
    canCompare: mode === "branch",
    practice,
    canPass: Boolean(state?.canPass),
    canScore: Boolean(state?.canScore),
    canResume: Boolean(state?.canResume),
    canAnalyze: Boolean(state?.canAnalyze),
    branches: state?.branches || [],
    activeBranch: state?.activeBranch,
    recentRecords: state?.recentRecords || [],
    reviewActionsHidden: mode === "practice",
    hintLabel: state?.hintLabel || "获取提示",
    hintDisabled: !state || state.hintDisabled || mode === "practice",
    continueRecordId: state?.continueRecordId,
    showMoveNumbers,
    showHeatmap,
    hasMoves: Boolean(state?.moves),
    hasCandidates: Boolean(state?.candidates?.length),
  }, actions);
  if (origin && reveal) {
    window.qixiAnimateReveal(reveal, origin, { kind: revealingPage ? "page" : "inline" });
  }
}

function renderRecentRecordMessages() {
  byId("recent-records-empty").hidden = Boolean(state.recentRecords?.length);
  updateText(byId("recent-records-warning"), state.recentRecordsWarning || "");
  byId("recent-records-warning").hidden = !state.recentRecordsWarning;
  updateText(byId("recent-record-error"), state.recentRecordError || "");
  byId("recent-record-error").hidden = !state.recentRecordError;
}

function haveOriginalMoves() {
  return state.total > 0;
}

function renderWinrateChart(containerId, curve, currentPly, interactive) {
  const container = byId(containerId);
  if (!container) return;
  if (!Array.isArray(curve) || curve.length === 0 || state?.mode === "practice") {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  container.dataset.clickable = interactive ? "true" : "false";

  const width = 280;
  const height = 60;
  const padY = 4;
  const spanY = height - padY * 2;
  // 手数包含停着、排除恢复标记；尚未落子时默认显示黑方。
  const showBlack = currentPly === 0 || currentPly % 2 === 1;
  const sideName = showBlack ? "黑" : "白";
  const curveColor = showBlack ? "#2e2b27" : "#a9583e";
  const maxPly = Math.max(...curve.map(pt => pt.ply), 1);
  const points = curve.map(pt => {
    const black = Math.min(1, Math.max(0, pt.winrate));
    const winrate = showBlack ? black : 1 - black;
    const x = (pt.ply / maxPly) * width;
    return {
      x,
      y: padY + (1 - winrate) * spanY,
      ply: pt.ply,
      winrate,
    };
  });

  const pathD = points.map((pt, i) => (i === 0 ? `M ${pt.x} ${pt.y}` : `L ${pt.x} ${pt.y}`)).join(" ");
  const firstX = points[0].x;
  const lastX = points[points.length - 1].x;
  const areaD = `${pathD} L ${lastX} ${height} L ${firstX} ${height} Z`;

  const curPt = points.find(pt => pt.ply === currentPly);
  const percentage = curPt ? `${Math.round(curPt.winrate * 100)}%` : "—";

  const head = document.createElement("div");
  head.className = "winrate-chart-head";
  const labelSpan = document.createElement("span");
  labelSpan.textContent = interactive ? "胜率 · 点击跳转" : "实时胜率";

  const legend = document.createElement("span");
  legend.className = "winrate-legend";

  const sideItem = document.createElement("span");
  sideItem.className = "winrate-side";
  const sideDot = document.createElement("i");
  sideDot.className = `winrate-dot ${showBlack ? "black" : "white"}`;
  const sideText = document.createElement("strong");
  sideText.textContent = `${sideName} ${percentage}`;
  sideItem.append(sideDot, sideText);

  legend.append(sideItem);
  head.append(labelSpan, legend);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
  const grad = document.createElementNS("http://www.w3.org/2000/svg", "linearGradient");
  grad.id = "winrate-grad-" + containerId;
  grad.setAttribute("x1", "0"); grad.setAttribute("y1", "0"); grad.setAttribute("x2", "0"); grad.setAttribute("y2", "1");
  const stop1 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
  stop1.setAttribute("offset", "0%"); stop1.setAttribute("stop-color", curveColor); stop1.setAttribute("stop-opacity", "0.14");
  const stop2 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
  stop2.setAttribute("offset", "100%"); stop2.setAttribute("stop-color", curveColor); stop2.setAttribute("stop-opacity", "0.01");
  grad.append(stop1, stop2);
  defs.append(grad);
  svg.append(defs);

  if (points.length >= 2) {
    const area = document.createElementNS("http://www.w3.org/2000/svg", "path");
    area.setAttribute("d", areaD);
    area.setAttribute("fill", `url(#winrate-grad-${containerId})`);
    svg.append(area);
  }

  const midline = document.createElementNS("http://www.w3.org/2000/svg", "line");
  midline.setAttribute("x1", "0"); midline.setAttribute("y1", height / 2);
  midline.setAttribute("x2", width); midline.setAttribute("y2", height / 2);
  midline.setAttribute("stroke", "#8d817344");
  midline.setAttribute("stroke-dasharray", "3 3");
  svg.append(midline);

  if (points.length >= 2) {
    const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
    line.setAttribute("d", pathD);
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", curveColor);
    line.setAttribute("stroke-width", showBlack ? "2" : "1.75");
    svg.append(line);
  }

  if (interactive && Array.isArray(state?.lessons)) {
    const lessonPlys = new Set(state.lessons.map(item => item.ply));
    for (const pt of points) {
      if (!lessonPlys.has(pt.ply)) continue;
      const mark = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      mark.setAttribute("cx", pt.x); mark.setAttribute("cy", pt.y);
      mark.setAttribute("r", "3");
      mark.setAttribute("fill", "#c53e25");
      mark.setAttribute("stroke", "#fff");
      mark.setAttribute("stroke-width", "1.2");
      svg.append(mark);
    }
  }

  if (curPt) {
    const vline = document.createElementNS("http://www.w3.org/2000/svg", "line");
    vline.setAttribute("x1", curPt.x); vline.setAttribute("y1", "0");
    vline.setAttribute("x2", curPt.x); vline.setAttribute("y2", height);
    vline.setAttribute("stroke", "#8d817366");
    vline.setAttribute("stroke-dasharray", "2 2");
    svg.append(vline);

    const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    marker.setAttribute("cx", curPt.x); marker.setAttribute("cy", curPt.y);
    marker.setAttribute("r", showBlack ? "3.5" : "3");
    marker.setAttribute("fill", showBlack ? "#2e2b27" : "#fffdfa");
    marker.setAttribute("stroke", showBlack ? "#fff" : "#a9583e");
    marker.setAttribute("stroke-width", showBlack ? "1.4" : "1.6");
    svg.append(marker);
  }

  if (interactive) {
    svg.style.cursor = "pointer";
    svg.addEventListener("click", event => {
      const rect = svg.getBoundingClientRect();
      const clickX = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)) * width;
      let nearest = points[0];
      let minDist = Infinity;
      for (const pt of points) {
        const dist = Math.abs(pt.x - clickX);
        if (dist < minDist) {
          minDist = dist;
          nearest = pt;
        }
      }
      if (nearest) actions.jump(nearest.ply);
    });
  }

  container.replaceChildren(head, svg);
}

document.querySelector(".brand").addEventListener("click", event => {
  event.preventDefault();
  actions.play(event.currentTarget);
});

if (session) {
  refresh();
} else {
  updateText(byId("turn-label"), "请从「启动棋习」打开正式应用。");
}
render();
