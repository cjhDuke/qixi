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
let stateText;
let draft;
let setupTrigger;
let notice;
let reportVisible = false;
let pending = false;
let requestVersion = 0;
let connectionLost = false;
let recentRowsText;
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

function closeRecordLibrary(onClose) {
  const dialog = byId("glass-record-library-dialog");
  const isOpen = dialog?.open;
  recordLibraryOpen = false;
  recordLibraryError = "";
  if (isOpen) dialog.addEventListener("close", onClose, { once: true });
  render();
  if (!isOpen) requestAnimationFrame(onClose);
}

function showOpenedGame() {
  reportVisible = false;
  closeRecordLibrary(() => {
    window.scrollTo(0, 0);
    byId("board").focus({ preventScroll: true });
  });
}

function openSetup(trigger) {
  if (!state || pending) return;
  const { game: type, side, opponent } = state;
  const options = currentOpponents(type);
  draft = { type, side, opponent: options.includes(opponent) ? opponent : options[0] };
  setupTrigger = trigger;
  render();
}

function changeType(type) {
  if (!draft) return;
  const options = currentOpponents(type);
  draft = {
    ...draft,
    type,
    opponent: options.includes(draft.opponent) ? draft.opponent : options[0],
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
  const { type, side, opponent } = draft;
  if (await runAction("newGame", { game: type, side, opponent })) {
    draft = undefined;
    reportVisible = false;
    render();
  }
}

const actions = {
  play(trigger) {
    const origin = trigger?.getBoundingClientRect();
    if (reportVisible) {
      reportVisible = false;
      render(origin);
    } else {
      runAction("play", {}, origin);
    }
  },
  report(trigger) {
    reportVisible = true;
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
  closeDeleteBranch() { branchDeleteTarget = null; branchDeleteError = ""; render(); requestAnimationFrame(() => byId("branch-list")?.closest("details")?.querySelector("summary")?.focus()); },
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
      if (!branchDeleteError) {
        branchDeleteTarget = null;
        requestAnimationFrame(() => byId("branch-list")?.closest("details")?.querySelector("summary")?.focus());
      }
    } catch {
      branchDeleteError = "分支删除未完成，请检查后端连接并重试。";
    } finally { pending = false; render(); }
  },
  refreshRecentRecords: () => runAction("refreshRecentRecords"),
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
  closeNotice() {
    notice = undefined;
    render();
  },
};

const lessonList = byId("lessons");
const branchList = byId("branch-list");
let lessonSignature;
let branchSignature;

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

function renderBranches() {
  const signature = JSON.stringify(state.branches);
  if (signature !== branchSignature) {
    branchSignature = signature;
    branchList.replaceChildren(...state.branches.map(({ index, ply }) => {
      const row = document.createElement("button");
      const wrapper = document.createElement("div");
      wrapper.className = "branch-row-wrap";
      row.type = "button";
      row.className = "glass-control branch-row";
      row.dataset.index = index;
      row.textContent = "分支 " + (index + 1) + " · 第 " + ply + " 手";
      row.addEventListener("click", () => runAction("branch", { index }));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "glass-control branch-delete-button";
      remove.textContent = "删除";
      remove.setAttribute("aria-label", `删除分支 ${index + 1}，第 ${ply} 手`);
      remove.addEventListener("click", () => actions.confirmDeleteBranch(index));
      wrapper.append(row, remove);
      return wrapper;
    }));
  }
  for (const wrapper of branchList.children) {
    const row = wrapper.querySelector(".branch-row");
    row.setAttribute("aria-pressed", String(Number(row.dataset.index) === state.activeBranch));
  }
  byId("branch-empty").hidden = state.branches.length !== 0;
}

function render(origin) {
  const mode = state?.mode || "play";
  const reviewing = mode !== "play";
  const practice = state?.practice || null;
  const route = reportVisible ? "report" : reviewing ? "review" : "play";
  const desk = byId("desk");
  const report = byId("report-view");
  const page = reportVisible ? report : desk;
  const pane = byId(reviewing ? "review" : "coach");
  const revealingPage = page.hidden;
  const reveal = revealingPage ? page : !reportVisible && pane.hidden ? pane : null;
  desk.hidden = reportVisible;
  report.hidden = !reportVisible;
  byId("glass-main-actions").hidden = reportVisible;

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
    byId("board-tools").hidden = mode === "practice" || (!state.canPass && !state.canScore && !state.canResume);
    for (const [id, enabled] of [["pass", state.canPass], ["score", state.canScore], ["resume", state.canResume]]) {
      byId(id).hidden = !enabled;
    }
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
    byId("analyze").disabled = !state.canAnalyze;
    updateText(byId("coach-message"), state.notes || "落子前可向教练获取提示。");
    updateText(byId("summary-game"), gameLabels[state.game]);
    updateText(byId("summary-opponent"), state.opponent);
    updateText(byId("summary-side"), state.side);
    byId("side-stone").classList.toggle("light", state.side === "执白");
    renderLessons();
    renderBranches();
    renderRecentRecords();
    boardView.render(state);
  }

  window.renderQixiGlass({
    route, draft, setupTrigger, notice,
    recordLibraryOpen, recordLibraryInstance, recordLibraryTrigger, recordLibrary, recordLibraryFilters,
    recordLibraryError, recordLibraryBusy, branchDeleteTarget, branchDeleteError, pending,
    canPrevious: Boolean(state?.canPrevious),
    canNext: Boolean(state?.canNext),
    canRestart: Boolean(state && !state.ended && state.mode === "review"),
    canCompare: mode === "branch",
    practice,
    canPass: Boolean(state?.canPass),
    reviewActionsHidden: mode === "practice",
    hintLabel: state?.hintLabel || "获取提示",
    hintDisabled: !state || state.hintDisabled || mode === "practice",
    continueRecordId: state?.continueRecordId,
  }, actions);
  if (origin && reveal) {
    window.qixiAnimateReveal(reveal, origin, { kind: revealingPage ? "page" : "inline" });
  }
}

function renderRecentRecords() {
  const records = state.recentRecords || [];
  const nextRowsText = JSON.stringify(records);
  if (recentRowsText !== nextRowsText) {
    recentRowsText = nextRowsText;
    const games = { go: "围棋", gomoku: "五子棋" };
    const statuses = { playing: "进行中", scoring: "待数子", finished: "已结束" };
    byId("recent-record-list").replaceChildren(...records.map(record => {
      const row = document.createElement("li");
      row.className = "recent-record-row";
      const details = document.createElement("div");
      details.className = "recent-record-details";
      const title = document.createElement("strong");
      title.textContent = record.title || `${games[record.game]} · ${record.size} 路`;
      const meta = document.createElement("span");
      meta.textContent = `${record.title ? `${games[record.game]} · ${record.size} 路 · ` : ""}${record.moves} 手 · ${statuses[record.status]}`;
      details.append(title, meta);
      if (record.availability !== "ready") {
        const availability = document.createElement("span");
        availability.className = "glass-chip recent-record-availability";
        availability.textContent = record.availability === "legacy" ? "旧版权重" : "原引擎或权重不可用";
        details.append(availability);
      }
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button compact glass-control";
      const canResume = record.availability === "ready" && record.status === "playing";
      button.textContent = record.status === "scoring" ? "继续数子" : (canResume ? "续下" : "打开复盘");
      button.setAttribute("aria-label", `${button.textContent} · ${title.textContent} · ${meta.textContent}`);
      button.addEventListener("click", () => openRecentRecord(record.id));
      row.append(details, button);
      return row;
    }));
  }
  byId("recent-records-empty").hidden = records.length !== 0;
  updateText(byId("recent-records-warning"), state.recentRecordsWarning || "");
  byId("recent-records-warning").hidden = !state.recentRecordsWarning;
  updateText(byId("recent-record-error"), state.recentRecordError || "");
  byId("recent-record-error").hidden = !state.recentRecordError;
}

function haveOriginalMoves() {
  return state.total > 0;
}

for (const [id, action] of [["pass", "pass"], ["score", "score"], ["resume", "resume"], ["analyze", "analyze"]]) {
  byId(id).addEventListener("click", () => runAction(action));
}
byId("refresh-recent-records").addEventListener("click", actions.refreshRecentRecords);
byId("open-record-library").addEventListener("click", event => openRecordLibrary(event.currentTarget));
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
