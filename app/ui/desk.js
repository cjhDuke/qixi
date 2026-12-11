"use strict";

const byId = id => document.getElementById(id);
const session = document.querySelector('meta[name="qixi-session"]')?.content;
const boardView = window.createQixiBoard(byId("board"), point => {
  if (state?.mode === "review") {
    const index = (state.variationReview?.options || []).findIndex(item => item.point === point);
    if (index >= 0) {
      clearVariationHover();
      runAction("selectVariation", { index });
    }
    return;
  }
  runAction("place", { point });
}, point => setVariationHover("board", point));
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
let immersive = false;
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
let variationHover = null;

function variationContext(next) {
  if (next?.mode !== "review") return "";
  const data = next.variationReview;
  return JSON.stringify([next.game, next.size, next.moves, next.turn, next.board,
    data?.busy, data?.canAnalyze, data?.count, data?.options]);
}

function clearVariationHover() {
  variationHover = null;
  boardView.resetHover();
}

// 键盘或点击固定后，若指针仍停在另一候选上，应立即显示新固定的变化。
function settleVariationHover(options) {
  if (variationHover?.source !== "board") return;
  const option = (options || []).find(item => item.point === variationHover.point);
  if (!option) clearVariationHover();
}

function updateText(element, value) {
  const text = String(value ?? "");
  if (element.textContent !== text) element.textContent = text;
}

function renderImmersive() {
  const enabled = state?.mode === "play" && mainView === "play";
  if (!enabled) immersive = false;
  const button = byId("immersive-toggle");
  button.hidden = !enabled;
  button.setAttribute("aria-pressed", String(immersive));
  updateText(button, immersive ? "退出沉浸" : "进入沉浸");
  byId("desk").classList.toggle("immersive", immersive);
  byId("side-rail").hidden = immersive;
}

byId("immersive-toggle").addEventListener("click", () => {
  if (state?.mode !== "play" || mainView !== "play") return;
  immersive = !immersive;
  renderImmersive();
});

function applyState(next, origin) {
  const text = JSON.stringify(next);
  if (stateText === text && !connectionLost) return;
  if (variationContext(next) !== variationContext(state)) clearVariationHover();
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
    const next = await api("/api/action", { action, args });
    settleVariationHover(next.variationReview?.options);
    applyState(next, origin);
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
  clearVariationHover();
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
  const { type, side, opponent } = draft;
  if (await runAction("newGame", { game: type, side, opponent })) {
    draft = undefined;
    mainView = "play";
    render();
  }
}

const trainingView = window.createQixiTraining(api);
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
    clearVariationHover();
    mainView = "training";
    render(trigger?.getBoundingClientRect());
  },
  contribute(trigger) {
    clearVariationHover();
    mainView = "contribute";
    render(trigger?.getBoundingClientRect());
  },
  report(trigger) {
    clearVariationHover();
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
    if (state?.mode === "practice") return false;
    return runAction("jump", { ply });
  },
  closeNotice() {
    notice = undefined;
    render();
  },
};

const lessonList = byId("lessons");
let lessonSignature;
const variationList = byId("variation-list");
let variationSignature;

byId("variation-analyze").addEventListener("click", () => {
  clearVariationHover();
  runAction("analyzeVariations");
});
byId("variation-reset").addEventListener("click", () => {
  clearVariationHover();
  runAction("selectVariation", { index: null });
});
byId("variation-count").addEventListener("change", async event => {
  const count = Number(event.currentTarget.value);
  clearVariationHover();
  renderVariationDisplay();
  await runAction("setVariationCount", { count });
  // 若动作被拒绝或另一个动作正在等待，则恢复后端的实际数值。
  if (state) renderVariations();
});

function activeVariation() {
  const data = state?.mode === "review" && mainView === "play" ? state.variationReview : null;
  const options = data?.options || [];
  const index = variationHover == null ? -1 : options.findIndex(item => item.point === variationHover.point);
  const hovered = index >= 0 && options[index].preview ? options[index] : null;
  const preview = hovered?.preview || data?.preview || null;
  const activeIndex = hovered ? index : preview ? data.selected : null;
  return { data, options, hovered, preview, activeIndex };
}

// 复盘统一按黑方视角显示胜率；后端已给出 blackWinrate，旧快照按行棋方换算兜底。
function variationBlackRate(data, item) {
  if (typeof item.blackWinrate === "number") return item.blackWinrate;
  if (typeof item.winrate !== "number") return null;
  return data?.color === 1 ? item.winrate : 1 - item.winrate;
}

function setVariationHover(source, point) {
  if (point == null && variationHover?.source !== source) return;
  const data = state?.mode === "review" && mainView === "play" ? state.variationReview : null;
  const option = point == null ? null : (data?.options || []).find(item => item.point === point);
  const next = option?.preview ? { source, point } : null;
  if (variationHover?.source === next?.source && variationHover?.point === next?.point) return;
  variationHover = next;
  renderVariationDisplay();
}

function renderVariationBoard() {
  if (!state) return;
  const { data, options, preview, activeIndex, hovered } = activeVariation();
  // 悬停时只看当前这条变化，避免其他胜率点混在编号棋谱上。
  const reviewCandidates = hovered ? [] : options.filter(item => Number.isInteger(item.point) && item.point >= 0)
    .map(item => ({ point: item.point, winrate: variationBlackRate(data, item),
      active: item === options[activeIndex] }));
  boardView.render(preview
    ? { ...state, board: preview.board, last: null, marks: [], dead: [], pv: [],
      movePoints: preview.movePoints, showMoveNumbers: true, showHeatmap: false,
      reviewCandidates, variationPreview: true }
    : { ...state, pv: options.length ? [] : state.pv, marks: options.length ? [] : state.marks,
      showMoveNumbers, showHeatmap: options.length ? false : showHeatmap,
      candidates: options.length ? [] : state.candidates, reviewCandidates, variationPreview: false });
}

// 指针移动只刷新棋盘和变化文案，不重绘 React 控件、不访问后端。
function renderVariationDisplay() {
  if (!state) return;
  const { data, options, hovered, preview } = activeVariation();
  if (data) {
    const status = data.busy ? "正在分析当前局面…"
      : hovered ? `悬停预览 ${hovered.label}：仅显示该变化，点击可固定。`
        : preview ? "已固定变化：悬停其他选点可预览，移开后恢复。"
          : options.length ? "棋盘数字为黑方估计胜率；悬停预览，点击固定。"
            : data.canAnalyze ? "分析当前局面，查看推荐选点和变化。" : "当前局面无法分析，请检查棋局状态和模型开关。";
    updateText(byId("variation-status"), status);
    byId("variation-sequence").hidden = !preview;
    byId("variation-reset").hidden = !data.preview;
    if (preview) updateText(byId("variation-sequence"), "变化手数：" + preview.sequence.map((name, i) => `${i + 1}. ${name}`).join("  "));
  }
  renderVariationBoard();
}

function renderVariations() {
  const data = state.variationReview;
  byId("variation-review").hidden = state.mode !== "review";
  if (!data) return;
  if (variationHover && !(data.options || []).some(item => item.point === variationHover.point)) {
    clearVariationHover();
  }
  byId("variation-analyze").disabled = !data.canAnalyze || pending;
  const count = byId("variation-count");
  count.value = String(data.count ?? 6);
  count.disabled = pending || state.busy;
  updateText(byId("variation-count-status"), data.options.length < (data.count ?? 6)
    ? `当前 ${data.options.length} 个` : "");
  const signature = JSON.stringify([data.color, data.options]);
  if (signature !== variationSignature) {
    variationSignature = signature;
    variationList.replaceChildren(...data.options.map((item, index) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "lesson glass-control";
      row.dataset.index = index;
      const name = document.createElement("span");
      name.textContent = item.label;
      const value = document.createElement("span");
      const rate = variationBlackRate(data, item);
      value.textContent = rate == null ? "胜率暂无" : `黑胜率 ${(rate * 100).toFixed(1)}%`;
      row.append(name, value);
      row.addEventListener("pointerenter", event => {
        if (event.pointerType !== "touch") setVariationHover("list", item.point);
      });
      row.addEventListener("pointerleave", () => setVariationHover("list", null));
      row.addEventListener("focus", () => {
        if (row.matches(":focus-visible")) setVariationHover("list", item.point);
      });
      row.addEventListener("blur", () => setVariationHover("list", null));
      row.addEventListener("click", async () => {
        // 列表选择固定变化；指针若还停在同一行，不能继续用悬停遮住固定结果。
        clearVariationHover();
        await runAction("selectVariation", { index });
      });
      return row;
    }));
  }
  for (const row of variationList.children) {
    row.disabled = pending || state.busy;
    row.setAttribute("aria-pressed", String(Number(row.dataset.index) === data.selected));
  }
}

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

function render(origin) {
  const mode = state?.mode || "play";
  const reviewing = mode !== "play";
  const practice = state?.practice || null;
  const route = mainView === "play" && reviewing ? "review" : mainView;
  const pages = { play: byId("desk"), training: byId("training-view"), contribute: byId("contribution-view"), report: byId("report-view") };
  const page = pages[mainView];
  const pane = byId(reviewing ? "review" : "coach");
  renderImmersive();
  const revealingPage = page.hidden;
  const reveal = revealingPage ? page : mainView === "play" && pane.hidden ? pane : null;
  for (const [name, element] of Object.entries(pages)) element.hidden = name !== mainView;
  byId("glass-main-actions").hidden = mainView !== "play";
  byId("glass-analysis-shortcut").hidden = mainView !== "play";
  if (session) trainingView.show(mainView === "training");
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
    renderVariations();
    byId("branch-empty").hidden = state.branches.length !== 0;
    renderRecentRecordMessages();
    renderWinrateChart("winrate-chart-play", reviewing ? [] : state.curve, state.moves, false, state.total);
    renderWinrateChart("winrate-chart-review", reviewing ? state.curve : [], state.moves, true, state.total);
    renderVariationDisplay();
  }

  window.renderQixiGlass({
    route, draft, setupTrigger, notice, modelDebugOpen, modelDebugTrigger,
    modelDebug: state?.modelDebug, modelDebugBusy: Boolean(state?.busy),
    analysisShortcut: state?.analysisShortcut,
    cloudTraining: state?.cloudTraining, remoteCompute: state?.remoteCompute,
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

function renderWinrateChart(containerId, curve, currentPly, interactive, totalPly) {
  const container = byId(containerId);
  if (!container) return;
  const known = (Array.isArray(curve) ? curve : []).filter(pt => pt && Number.isFinite(pt.ply)
    && Number.isFinite(pt.winrate));
  // 复盘即使没有分析结果也保留空图，等待胜率点逐步补入。
  const placeholder = Boolean(interactive && state?.mode !== "play" && state?.mode !== "practice");
  if ((known.length === 0 && !placeholder) || state?.mode === "practice") {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const scrub = Boolean(interactive && !state?.busy);
  container.dataset.clickable = scrub ? "true" : "false";
  container.dataset.empty = known.length ? "false" : "true";

  const width = 280;
  const height = 60;
  const padY = 4;
  const spanY = height - padY * 2;
  // 手数包含停着、排除恢复标记；复盘固定黑方，对局显示刚落子一方。
  const showBlack = interactive || currentPly === 0 || currentPly % 2 === 1;
  const sideName = showBlack ? "黑" : "白";
  const curveColor = showBlack ? "#2e2b27" : "#a9583e";
  const maxPly = Math.max(Number(totalPly) || 0, ...known.map(pt => pt.ply), 1);
  const points = known.slice().sort((a, b) => a.ply - b.ply).map(pt => {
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
  const firstX = points.length ? points[0].x : 0;
  const lastX = points.length ? points[points.length - 1].x : 0;
  const areaD = `${pathD} L ${lastX} ${height} L ${firstX} ${height} Z`;

  const curPt = points.find(pt => pt.ply === currentPly);
  const percentage = curPt ? `${Math.round(curPt.winrate * 100)}%` : "—";

  const head = document.createElement("div");
  head.className = "winrate-chart-head";
  const labelSpan = document.createElement("span");
  labelSpan.textContent = interactive
    ? (state?.busy ? "黑方胜率 · 分析中…"
      : points.length ? "黑方胜率 · 点击或拖动跳转" : "黑方胜率 · 等待分析")
    : "实时胜率";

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

  if (interactive && points.length < maxPly) {
    for (const pt of points) {
      const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);
      dot.setAttribute("r", "1.6");
      dot.setAttribute("fill", curveColor);
      dot.setAttribute("fill-opacity", "0.7");
      svg.append(dot);
    }
  }

  if (curPt || interactive) {
    const guideX = curPt ? curPt.x
      : (Math.min(Math.max(currentPly, 0), maxPly) / maxPly) * width;
    const vline = document.createElementNS("http://www.w3.org/2000/svg", "line");
    vline.setAttribute("x1", guideX); vline.setAttribute("y1", "0");
    vline.setAttribute("x2", guideX); vline.setAttribute("y2", height);
    vline.setAttribute("stroke", "#8d817366");
    vline.setAttribute("stroke-dasharray", "2 2");
    svg.append(vline);
  }

  if (curPt) {
    const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    marker.setAttribute("cx", curPt.x); marker.setAttribute("cy", curPt.y);
    marker.setAttribute("r", showBlack ? "3.5" : "3");
    marker.setAttribute("fill", showBlack ? "#2e2b27" : "#fffdfa");
    marker.setAttribute("stroke", showBlack ? "#fff" : "#a9583e");
    marker.setAttribute("stroke-width", showBlack ? "1.4" : "1.6");
    svg.append(marker);
  }

  bindWinrateScrub(container, maxPly, scrub, svg);
  container.replaceChildren(head, svg);
}

// 复盘曲线支持点击和拖动跳转；渲染换图时把监听留在稳定的容器上。
function bindWinrateScrub(container, maxPly, enabled, svg) {
  const chart = container._qixiChart || (container._qixiChart = {
    bound: false, dragging: false, sending: false, queued: null, lastSent: null,
    maxPly: 1, enabled: false, svg: null,
  });
  chart.enabled = Boolean(enabled);
  chart.maxPly = Math.max(1, Number(maxPly) || 1);
  chart.svg = svg;
  const plyAt = event => {
    const rect = (chart.svg || container).getBoundingClientRect();
    if (!rect.width) return 0;
    const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    return Math.round(ratio * chart.maxPly);
  };
  const flush = () => {
    if (chart.sending) return;
    chart.sending = true;
    Promise.resolve().then(async () => {
      try {
        while (chart.queued != null) {
          const ply = chart.queued;
          chart.queued = null;
          if (ply === chart.lastSent) continue;
          chart.lastSent = ply;
          await actions.jump(ply);
        }
      } finally {
        chart.sending = false;
      }
    });
  };
  const request = ply => {
    chart.queued = ply;
    flush();
  };
  if (chart.bound) return;
  chart.bound = true;
  container.addEventListener("pointerdown", event => {
    if (!chart.enabled || event.button > 0) return;
    const rect = chart.svg?.getBoundingClientRect();
    if (rect && Number.isFinite(rect.top) && Number.isFinite(rect.bottom)
        && (event.clientY < rect.top || event.clientY > rect.bottom)) return;
    chart.dragging = true;
    chart.lastSent = null;
    if (container.setPointerCapture && event.pointerId != null) {
      try { container.setPointerCapture(event.pointerId); } catch {}
    }
    request(plyAt(event));
    event.preventDefault();
  });
  container.addEventListener("pointermove", event => {
    if (!chart.enabled || !chart.dragging) return;
    request(plyAt(event));
    event.preventDefault();
  });
  const finish = event => {
    if (!chart.dragging) return;
    chart.dragging = false;
    if (container.releasePointerCapture && event.pointerId != null) {
      try { container.releasePointerCapture(event.pointerId); } catch {}
    }
    if (event.type === "pointerup" && chart.enabled) request(plyAt(event));
  };
  container.addEventListener("pointerup", finish);
  container.addEventListener("pointercancel", finish);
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
