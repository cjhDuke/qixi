"use strict";

const byId = id => document.getElementById(id);
const session = document.querySelector('meta[name="qixi-session"]')?.content;
const boardView = window.createQixiBoard(byId("board"), point => {
  if (state?.mode === "review") clearVariationView();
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
let lastTrackedGameId = null;
let mistakeBookOpen = false;
let mistakeBookInstance = 0;
let mistakeBookTrigger = null;
let mistakeBookBusy = false;
let mistakeBookError = "";
let mistakes = [];
let mistakeFilters = { game: "all", status: "all" };
let mistakeFeedback = "";
let puzzleBankOpen = false;
let puzzleBankInstance = 0;
let puzzleBankTrigger = null;
let puzzleBankBusy = false;
let puzzleBankError = "";
let puzzleBankFeedback = "";
let puzzles = [];
let puzzleFilters = { game: "all", difficulty: "all", status: "all" };
const BOARD_STYLE_ORDER = [
  { key: "kaya", label: "本榧金纹" },
  { key: "rosewood", label: "古韵红木" },
  { key: "porcelain", label: "青花釉瓷" },
  { key: "marble", label: "鎏金汉白玉" },
  { key: "lacquer", label: "大漆描金" },
];
let boardStyle = "kaya";

function loadBoardStyle() {
  document.documentElement.dataset.theme = "light";
  try {
    const saved = localStorage.getItem("qixi.boardStyle");
    if (BOARD_STYLE_ORDER.some(item => item.key === saved)) boardStyle = saved;
  } catch {}
}

function setBoardStyle(nextKey) {
  if (!BOARD_STYLE_ORDER.some(item => item.key === nextKey)) return;
  boardStyle = nextKey;
  try {
    localStorage.setItem("qixi.boardStyle", boardStyle);
  } catch {}
  render();
}

function currentBoardStyleLabel() {
  return (BOARD_STYLE_ORDER.find(item => item.key === boardStyle) || BOARD_STYLE_ORDER[0]).label;
}

loadBoardStyle();

const LIVE_WINRATE_STORAGE_KEY = "qixi.showLiveWinrate";
let showLiveWinrate = true;

function loadLiveWinrateVisibility() {
  try {
    const saved = localStorage.getItem(LIVE_WINRATE_STORAGE_KEY);
    if (saved !== null) showLiveWinrate = saved !== "false";
  } catch {}
}

function renderLiveWinrateVisibility() {
  const panel = byId("live-winrate-panel");
  const chart = byId("winrate-chart-play");
  const button = byId("winrate-visibility-toggle");
  if (!panel || !chart || !button) return;
  panel.hidden = state?.mode !== "play";
  chart.hidden = !showLiveWinrate;
  button.setAttribute("aria-pressed", String(showLiveWinrate));
  button.setAttribute("aria-label", showLiveWinrate ? "隐藏实时胜率" : "显示实时胜率");
  updateText(button, showLiveWinrate ? "隐藏胜率" : "显示胜率");
}

function setLiveWinrateVisible(visible) {
  showLiveWinrate = Boolean(visible);
  try {
    localStorage.setItem(LIVE_WINRATE_STORAGE_KEY, String(showLiveWinrate));
  } catch {}
  renderLiveWinrateVisibility();
  render();
}

loadLiveWinrateVisibility();
byId("winrate-visibility-toggle")?.addEventListener("click", () => {
  setLiveWinrateVisible(!showLiveWinrate);
});

let variationHover = null;
let variationPinned = null;

function variationContext(next) {
  if (next?.mode !== "review") return "";
  return JSON.stringify([next.game, next.size, next.moves, next.turn, next.board]);
}

function clearVariationView() {
  variationHover = null;
  variationPinned = null;
  boardView.resetHover();
}

function clearVariationHoverPoint() {
  variationHover = null;
  boardView.resetHover();
}

// 键盘或点击固定后，若指针仍停在另一候选上，应立即显示新固定的变化。
function settleVariationHover(options) {
  if (variationHover?.source !== "board") return;
  const option = (options || []).find(item => item.point === variationHover.point);
  if (!option) clearVariationHoverPoint();
}

function syncVariationPinned(data) {
  const selected = Number.isInteger(data?.selected) ? data.options?.[data.selected] : null;
  if (!selected?.preview) {
    variationPinned = null;
  } else if (variationPinned?.point !== selected.point) {
    variationPinned = {
      source: "pinned", point: selected.point, preview: selected.preview, step: null, wheelDelta: 0,
    };
  }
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
  // Track move / capture / game over sounds
  const sound = typeof window === "undefined" ? null : window.QixiSound;
  if (state && next && sound) {
    const prevGameId = state.recordId || `${state.game}:${state.size}:${state.opponent}:${state.side}`;
    const nextGameId = next.recordId || `${next.game}:${next.size}:${next.opponent}:${next.side}`;
    const sameGame = prevGameId === nextGameId && lastTrackedGameId === nextGameId;
    if (sameGame) {
      const prevBoard = Array.isArray(state.board) ? state.board : [];
      const nextBoard = Array.isArray(next.board) ? next.board : [];
      const prevMoves = state.moves ?? 0;
      const nextMoves = next.moves ?? 0;
      if (prevBoard.length === nextBoard.length && nextBoard.length > 0 && nextMoves > prevMoves) {
        let addedCount = 0;
        let removedCount = 0;
        for (let i = 0; i < nextBoard.length; i++) {
          const p = prevBoard[i];
          const n = nextBoard[i];
          if (p && !n) removedCount++;
          if (!p && n) addedCount++;
        }
        if (removedCount > 0 && addedCount > 0) {
          sound.playCapture();
        } else if (addedCount > 0) {
          sound.playStone();
        }
      }
      if (!state.ended && next.ended) {
        setTimeout(() => {
          sound.playGameOver();
        }, 160);
      }
      if (next.status && next.status !== state.status
          && /禁手|不能落子|自杀|重复历史/.test(next.status)) {
        sound.playInvalid();
      }
    }
    lastTrackedGameId = nextGameId;
  } else if (next) {
    lastTrackedGameId = next.recordId || `${next.game}:${next.size}:${next.opponent}:${next.side}`;
  }

  if (variationContext(next) !== variationContext(state)) clearVariationView();
  state = next;
  syncVariationPinned(next.variationReview);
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
  if (!response.ok) {
    const error = new Error(body.error || "桌面服务暂时无法完成该操作。");
    error.details = body;
    throw error;
  }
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
    if (action === "place" && window.QixiSound) {
      window.QixiSound.playInvalid();
    }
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

async function runMistakeAction(action, args = {}) {
  mistakeBookBusy = true;
  mistakeBookError = "";
  render();
  try {
    const { mistakes: list, mistakeMessage, ...snapshot } = await api("/api/action", { action, args });
    if (list) mistakes = list;
    if (mistakeMessage) mistakeFeedback = mistakeMessage;
    applyState(snapshot);
    return true;
  } catch {
    mistakeBookError = "错题操作未完成，请重试。";
    return false;
  } finally {
    mistakeBookBusy = false;
    render();
  }
}

async function refreshMistakes() {
  await runMistakeAction("listMistakes", {});
}

function openMistakeBook(trigger) {
  mistakeBookTrigger = trigger || null;
  mistakeBookInstance += 1;
  mistakeBookOpen = true;
  mistakeBookError = "";
  render();
  refreshMistakes();
}

function closeMistakeBook(open) {
  if (open === false || arguments.length === 0) {
    mistakeBookOpen = false;
    render();
  }
}

function changeMistakeFilter(field, value) {
  mistakeFilters = { ...mistakeFilters, [field]: value };
  render();
}

async function setAutoCollectMistakes(enabled) {
  await runMistakeAction("setAutoCollectMistakes", { enabled: Boolean(enabled) });
}

async function startMistake(id) {
  if (await runAction("startMistake", { id })) {
    if (state?.mode === "practice") {
      mistakeBookOpen = false;
      mainView = "play";
      render();
      window.scrollTo(0, 0);
      byId("board")?.focus?.({ preventScroll: true });
    } else {
      mistakeBookError = state?.status || "无法开始该错题练习。";
      render();
    }
  }
}

async function resetMistake(id) {
  await runMistakeAction("resetMistake", { id });
}

async function deleteMistake(id) {
  await runMistakeAction("deleteMistake", { id });
}

async function addLessonMistake(index) {
  mistakeFeedback = "";
  await runMistakeAction("addLessonMistake", { index });
}

async function addCurrentMistake() {
  mistakeFeedback = "";
  await runMistakeAction("addCurrentMistake", {});
}

async function addPuzzleMistake() {
  if (!state || pending || !session) return false;
  pending = true;
  requestVersion += 1;
  try {
    const { mistakeAdded: _added, mistakeMessage: _msg, ...snapshot } = await api("/api/action", { action: "addPuzzleMistake", args: {} });
    applyState(snapshot);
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

async function runPuzzleAction(action, args = {}) {
  puzzleBankBusy = true;
  puzzleBankError = "";
  render();
  try {
    const { puzzles: list, ...snapshot } = await api("/api/action", { action, args });
    if (list) puzzles = list;
    applyState(snapshot);
    return true;
  } catch {
    puzzleBankError = "残局题库操作未完成，请重试。";
    return false;
  } finally {
    puzzleBankBusy = false;
    render();
  }
}

async function refreshPuzzles() {
  puzzleBankFeedback = "";
  await runPuzzleAction("listPuzzles", {});
}

async function importPuzzles() {
  if (puzzleBankBusy || pending || !session) return false;
  puzzleBankBusy = true;
  pending = true;
  requestVersion += 1;
  puzzleBankError = "";
  puzzleBankFeedback = "";
  render();
  try {
    const { puzzles: list, cancelled, imported, skipped, ...snapshot } = await api("/api/action", { action: "importPuzzles", args: {} });
    if (list) puzzles = list;
    applyState(snapshot);
    if (!cancelled) {
      const importedCount = Number(imported || 0);
      const skippedCount = Number(skipped || 0);
      puzzleBankFeedback = skippedCount > 0
        ? `已导入 ${importedCount} 道题，跳过 ${skippedCount} 道`
        : `已导入 ${importedCount} 道题`;
    }
    return true;
  } catch {
    puzzleBankError = "导入题包失败，请检查文件格式或内容。";
    return false;
  } finally {
    pending = false;
    puzzleBankBusy = false;
    render();
  }
}

async function exportPuzzles() {
  if (puzzleBankBusy || pending || !session) return false;
  puzzleBankBusy = true;
  pending = true;
  requestVersion += 1;
  puzzleBankError = "";
  puzzleBankFeedback = "";
  render();
  try {
    const { cancelled, count, path: _exportPath, ...snapshot } = await api("/api/action", { action: "exportPuzzles", args: {} });
    applyState(snapshot);
    if (!cancelled) {
      puzzleBankFeedback = `已导出 ${Number(count || 0)} 道题`;
    }
    return true;
  } catch {
    puzzleBankError = "导出题包未完成，请重试。";
    return false;
  } finally {
    pending = false;
    puzzleBankBusy = false;
    render();
  }
}

async function deleteCustomPuzzle(id) {
  puzzleBankFeedback = "";
  await runPuzzleAction("deleteCustomPuzzle", { id });
}

function openPuzzleBank(trigger) {
  puzzleBankTrigger = trigger || null;
  puzzleBankInstance += 1;
  puzzleBankOpen = true;
  puzzleBankError = "";
  puzzleBankFeedback = "";
  render();
  refreshPuzzles();
}

function closePuzzleBank(open) {
  if (open === false || arguments.length === 0) {
    puzzleBankOpen = false;
    render();
  }
}

function changePuzzleFilter(field, value) {
  puzzleFilters = { ...puzzleFilters, [field]: value };
  render();
}

async function startPuzzle(id) {
  if (await runAction("startPuzzle", { id })) {
    puzzleBankOpen = false;
    mainView = "play";
    render();
    window.scrollTo(0, 0);
    byId("board")?.focus?.({ preventScroll: true });
  }
}

const puzzleHint = () => runAction("puzzleHint");
const puzzleSolution = () => runAction("puzzleSolution");
const puzzleNext = () => runAction("puzzleNext");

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
  if (recordLibraryOpen) return runLibraryAction("openRecentRecord", { id, review: true });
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
  clearVariationView();
  mainView = "play";
  closeRecordLibrary(() => {
    window.scrollTo(0, 0);
    byId("board").focus({ preventScroll: true });
  });
}

function openSetup(trigger) {
  if (!state || pending) return;
  const { game: type, side, opponent, forbidden, undoLimit } = state;
  const options = currentOpponents(type);
  const mode = forbidden === "both" ? "both" : (forbidden === "black" || forbidden === true ? "black" : "off");
  const limit = [0, 3, 5].includes(undoLimit) ? undoLimit : 3;
  draft = { type, side, opponent: preferredOpponent(type, opponent, options), forbidden: mode, undoLimit: limit };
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
  const { type, side, opponent, forbidden, undoLimit, trainingOpponent } = draft;
  const args = { game: type, side, opponent, forbidden, undoLimit: undoLimit ?? 3 };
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
const analysisBackendNames = {
  cuda128: "CUDA 12.8 / cuDNN 9.8.0",
  cuda125: "CUDA 12.5 / cuDNN 8.9.7",
  cuda121: "CUDA 12.1 / cuDNN 8.9.7",
  cuda121partial: "CUDA 12.1（已补装运行库）",
  cuda128partial: "CUDA 12.8（已补装运行库）",
  cuda121managed: "CUDA 12.1（独立运行库）",
  cuda128managed: "CUDA 12.8（独立运行库）",
  opencl: "OpenCL",
};
const computeAliases = () => Object.fromEntries(computeKeys.map(role => [role, computeForm.elements.namedItem(role).value.trim()]));
let computeRevision = 0;
let computeAliasRevision = 0;
let computeFingerprint = "";
let previousFingerprint = "";
let preparedCompute = null;
let computeInstalling = false;
let activeComputeConnect = null;
let lastDirectCompute = null;
let computeBackendTouched = { contribution: false, gomoku: false };

function selectedComputeChecks() {
  const play = computeForm.elements.namedItem("role-play").checked;
  return {
    analysis: play && computeForm.elements.namedItem("check-analysis").checked,
    gomoku: play && computeForm.elements.namedItem("check-gomoku").checked,
    training: computeForm.elements.namedItem("role-training").checked,
    contribution: computeForm.elements.namedItem("role-contribution").checked,
  };
}

function checksMatch(status, checks) {
  return !status?.checked || Object.entries(checks).every(([key, selected]) => status.checked[key] === selected);
}

function computeSelectionIssue(checks) {
  if (computeForm.elements.namedItem("role-play").checked && !checks.analysis && !checks.gomoku) {
    return "请选择至少一种需要准备的对局棋种。";
  }
  return Object.values(checks).some(Boolean) ? "" : "请选择至少一个需要检查的任务或棋种。";
}

function computeReady(status, checks) {
  if (!status || computeSelectionIssue(checks) || status.requirements?.python === false) return false;
  if (!status.checked) return true;
  return checksMatch(status, checks)
    && Object.entries(checks).every(([key, selected]) => !selected || status[key] === true);
}

function missingComputeComponents(status, checks) {
  const requirements = status?.requirements;
  if (!requirements) return [];
  if (requirements.python === false) return ["python"];
  const components = [];
  if (checks.analysis && (requirements.analysisEngine === false || requirements.analysisRun === false)) components.push("analysis");
  if (checks.analysis && requirements.goModel === false) components.push("model");
  if (checks.contribution && requirements.contributionEngine === false) components.push("contribution");
  if ((checks.gomoku || checks.training) && requirements.torch === false) components.push("gomoku");
  return components;
}

function cancelDirectConnect() {
  if (!activeComputeConnect) return;
  const progressId = activeComputeConnect;
  activeComputeConnect = null;
  api("/api/compute-connect-cancel", { progressId }).catch(() => {});
}

function setupBusy(busy) {
  computeInstalling = busy;
  for (const id of ["compute-install-python", "compute-install-analysis", "compute-install-model", "compute-install-contribution",
    "compute-install-gomoku", "compute-prepare-all", "compute-recheck", "compute-connect", "compute-check"]) byId(id).disabled = busy;
  for (const name of ["role-play", "role-training", "role-contribution", "check-analysis", "check-gomoku"]) {
    computeForm.elements.namedItem(name).disabled = busy;
  }
  byId("compute-apply-direct").disabled = busy || !preparedCompute
    || !computeReady(lastDirectCompute?.capabilities, selectedComputeChecks());
}

function invalidateAliasCheck(disabled = false) {
  computeAliasRevision += 1;
  byId("compute-check").disabled = disabled;
}

function showDirectCompute(result) {
  const status = result.capabilities;
  const requirements = status.requirements;
  const analysisBackend = computeForm.elements.namedItem("analysis-backend");
  if (analysisBackend && !analysisBackend.value) analysisBackend.value = "auto";
  const checks = selectedComputeChecks();
  const play = computeForm.elements.namedItem("role-play").checked;
  byId("compute-play-games").hidden = !play;
  byId("compute-play-note").hidden = !play;
  const labels = [["analysis", "围棋"], ["gomoku", "五子棋"],
    ["training", "自对弈训练"], ["contribution", "官方贡献"]];
  const lines = labels.filter(([key]) => checks[key]).map(([key, label]) => {
    const detail = status.checked && !status.checked[key] ? "尚未检查"
      : status.details?.[key] || (status[key] ? "可用" : "缺少远程依赖");
    const backend = key === "analysis" && status.analysis ? requirements?.analysisActiveBackend : "";
    const backendLabel = backend ? `（${analysisBackendNames[backend] || backend}${backend === "opencl" ? "，速度可能较慢" : ""}）` : "";
    return `${label}：${detail}${backendLabel}`;
  });
  lastDirectCompute = result;
  preparedCompute = result.sessionId;
  computeForm.elements.namedItem("password").value = "";
  byId("compute-fingerprint").hidden = true;
  byId("compute-apply-direct").disabled = computeInstalling || !computeReady(status, checks);
  const preview = byId("compute-check-result");
  preview.hidden = false;
  const gpuVersion = status.cuda && (status.cudaVersion || status.cudnnVersion || status.hipVersion)
    ? status.hipVersion ? `（ROCm ${status.hipVersion}）`
      : `（CUDA ${status.cudaVersion || "未知"}${status.cudnnVersion ? ` / cuDNN ${status.cudnnVersion}` : ""}）`
    : "";
  const gpuState = requirements?.torch === false ? "尚未安装"
    : status.cuda ? (requirements?.torchRun === false ? "已检测到，运算未通过" : "可用")
      : "未检测到（五子棋将使用 CPU）";
  const gpu = checks.gomoku || checks.training ? [`PyTorch GPU：${gpuState}${gpuVersion}`] : [];
  const disk = Number.isFinite(status.diskFreeBytes)
    ? [`服务器可用空间：${(status.diskFreeBytes / (1024 ** 3)).toFixed(1)} GiB`] : [];
  const ready = computeSelectionIssue(checks) || (status.checked && !computeReady(status, checks)
    ? "所选项目尚未全部通过检查，请先处理缺失项或调整选择。" : "选择需要的任务后点击“使用这台主机”。");
  updateText(preview, [`已连接 ${result.host}（Python ${status.python || "未检测到"}）`, ...lines, ...gpu, ...disk, ready].join("\n"));
  byId("compute-setup").hidden = !requirements;
  if (!requirements) return;
  const pythonMissing = requirements.python === false;
  byId("compute-setup-python").hidden = !pythonMissing;
  byId("compute-setup-analysis").hidden = pythonMissing || !checks.analysis
    || (requirements.analysisEngine !== false && requirements.analysisRun !== false);
  byId("compute-setup-model").hidden = pythonMissing || !checks.analysis || requirements.goModel !== false;
  byId("compute-setup-contribution").hidden = pythonMissing || !checks.contribution || requirements.contributionEngine !== false;
  byId("compute-setup-gomoku").hidden = pythonMissing || !(checks.gomoku || checks.training)
    || (requirements.torch !== false && requirements.torchRun !== false && status.cuda);
  byId("compute-prepare-all").hidden = Boolean(computeSelectionIssue(checks))
    || !missingComputeComponents(status, checks).length || !checksMatch(status, checks);
  updateText(byId("compute-install-analysis"), requirements.analysisInstalled ? "下载其他版本" : "下载并安装");
  updateText(byId("compute-install-contribution"), requirements.contributionInstalled ? "下载其他版本" : "下载并安装");
  if (!computeBackendTouched.contribution && ["nvidia", "amd", "intel"].includes(status.gpuVendor)) {
    computeForm.elements.namedItem("katago-backend").value = status.gpuVendor === "nvidia" ? "cuda"
      : status.gpuVendor === "amd" ? "rocm" : "opencl";
  }
  if (!computeBackendTouched.gomoku && ["nvidia", "amd"].includes(status.gpuVendor)) {
    computeForm.elements.namedItem("torch-backend").value = status.gpuVendor === "nvidia" ? "cuda" : "rocm";
  }
  const notes = [];
  if (pythonMissing) notes.push("未在棋习环境、PATH 或常见 Conda 路径找到 Python 3.10+；"
    + "可点击安装独立 Python，之后继续安装其他组件。服务器需要 Linux x86_64 和 tar。 ");
  if (checks.analysis && requirements.goModel === false) notes.push("默认围棋模型可从本机同步；本机缺失时会下载。 ");
  if (checks.analysis && (requirements.analysisEngine === false || requirements.analysisRun === false)) {
    const backend = requirements.analysisBackend;
    if (backend?.endsWith("managed")) {
      notes.push(`未匹配到原生 CUDA 组合。可选装 ${analysisBackendNames[backend]}，下载前会询问。 `);
    } else if (backend === "opencl") {
      notes.push("已检测到 OpenCL GPU；安装后会验证推理，首次调优可能需要几分钟。 ");
    } else if (backend) {
      notes.push(`已选择 ${analysisBackendNames[backend] || backend}；安装后会验证推理。 `);
      if (requirements.analysisManagedBackend) notes.push("若运行失败，将询问是否下载约 1–1.4 GB 的独立运行库。 ");
    } else {
      notes.push("未检测到可以自动准备的 GPU 后端，请检查服务器显卡驱动。 ");
    }
  }
  if (checks.contribution && requirements.memfd === false) notes.push("服务器缺少 Linux memfd 支持，暂不能运行官方贡献。 ");
  if (checks.contribution && requirements.contributionEngine === false) notes.push(requirements.contributionInstalled
    ? "引擎已下载，请先处理上面的运行库提示；需要切换后端时可下载其他版本。 "
    : "显卡驱动与 OpenCL/CUDA/ROCm 运行库需要服务器预先具备。 ");
  if (status.gpuVendor && missingComputeComponents(status, checks).some(item => ["gomoku", "contribution"].includes(item))) {
    notes.push("已按检测到的显卡推荐安装版本，请核对服务器驱动；安装后会再次检查。 ");
  }
  byId("compute-setup-note").hidden = !notes.length;
  updateText(byId("compute-setup-note"), notes.join(""));
}

function resetDirectCompute() {
  computeFingerprint = previousFingerprint = "";
  preparedCompute = null;
  lastDirectCompute = null;
  computeBackendTouched = { contribution: false, gomoku: false };
  setupBusy(false);
  computeForm.elements.namedItem("password").value = "";
  byId("compute-fingerprint").hidden = true;
  byId("compute-setup").hidden = true;
  byId("compute-install-status").hidden = true;
  byId("compute-apply-direct").disabled = true;
  byId("compute-connect").textContent = "连接并检查";
  const analysisBackend = computeForm.elements.namedItem("analysis-backend");
  if (analysisBackend) analysisBackend.value = "auto";
}

let computeTrigger = null;
let computeClosing = false;
let cancelComputeReveal = null;

function setComputeRevealAttr(name, value) {
  if (!computeDialog?.dataset) return;
  if (value === null) delete computeDialog.dataset[name];
  else computeDialog.dataset[name] = value;
}

function openCompute(event) {
  if (!state || computeDialog.open) return;
  const candidate = event?.currentTarget && typeof event.currentTarget.getBoundingClientRect === "function"
    ? event.currentTarget
    : byId("compute-open");
  computeTrigger = candidate && typeof candidate.getBoundingClientRect === "function" ? candidate : null;
  computeClosing = false;
  setComputeRevealAttr("qixiRevealLanded", null);
  setComputeRevealAttr("qixiRevealing", null);
  for (const role of computeKeys) computeForm.elements.namedItem(role).value =
    state.remoteComputeType?.[role] === "alias" ? state.remoteCompute?.[role] || "" : "";
  resetDirectCompute();
  byId("compute-error").hidden = true;
  byId("compute-check-result").hidden = true;
  byId("compute-play-games").hidden = !computeForm.elements.namedItem("role-play").checked;
  byId("compute-play-note").hidden = byId("compute-play-games").hidden;
  computeDialog.showModal();
  const animate = typeof window !== "undefined" ? window.qixiAnimateReveal : null;
  const card = computeDialog.querySelector?.(".compute-dialog-card");
  const scrim = computeDialog.querySelector?.(".lg-dialog-scrim") || null;
  if (typeof animate === "function" && card) {
    setComputeRevealAttr("qixiRevealing", "");
    cancelComputeReveal?.();
    const runReveal = () => {
      if (!computeDialog.open) return;
      const rect = computeTrigger?.getBoundingClientRect?.() || null;
      try {
        cancelComputeReveal = animate(card, rect, {
          kind: "modal",
          closing: false,
          scrim,
          onFinish: () => {
            cancelComputeReveal = null;
            setComputeRevealAttr("qixiRevealing", null);
            setComputeRevealAttr("qixiRevealLanded", "");
          },
        });
      } catch {
        setComputeRevealAttr("qixiRevealing", null);
        setComputeRevealAttr("qixiRevealLanded", "");
      }
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(runReveal);
    else runReveal();
  } else {
    setComputeRevealAttr("qixiRevealLanded", "");
  }
}

function closeComputeDialog() {
  if (!computeDialog.open) return;
  const animate = typeof window !== "undefined" ? window.qixiAnimateReveal : null;
  const card = computeDialog.querySelector?.(".compute-dialog-card");
  const scrim = computeDialog.querySelector?.(".lg-dialog-scrim") || null;
  const rect = computeTrigger?.getBoundingClientRect?.() || null;
  const reduced = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (typeof animate === "function" && card && rect?.width && rect?.height && !reduced && !computeClosing) {
    computeClosing = true;
    setComputeRevealAttr("qixiRevealing", "");
    cancelComputeReveal?.();
    card.inert = true;
    try {
      cancelComputeReveal = animate(card, rect, {
        kind: "modal",
        closing: true,
        scrim,
        onFinish: () => {
          cancelComputeReveal = null;
          card.inert = false;
          setComputeRevealAttr("qixiRevealing", null);
          setComputeRevealAttr("qixiRevealLanded", null);
          computeClosing = false;
          if (computeDialog.open) computeDialog.close();
        },
      });
      return;
    } catch {
      card.inert = false;
      computeClosing = false;
    }
  }
  setComputeRevealAttr("qixiRevealing", null);
  setComputeRevealAttr("qixiRevealLanded", null);
  computeDialog.close();
}

byId("compute-open").addEventListener("click", openCompute);
byId("training-room-compute").addEventListener("click", openCompute);
byId("compute-cancel").addEventListener("click", closeComputeDialog);
computeDialog.querySelector?.(".lg-dialog-scrim")?.addEventListener("click", closeComputeDialog);
computeDialog.addEventListener("cancel", event => {
  event.preventDefault();
  closeComputeDialog();
});
computeDialog.addEventListener("close", () => {
  cancelComputeReveal?.();
  cancelComputeReveal = null;
  const card = computeDialog.querySelector?.(".compute-dialog-card");
  if (card) card.inert = false;
  setComputeRevealAttr("qixiRevealing", null);
  setComputeRevealAttr("qixiRevealLanded", null);
  computeClosing = false;
  computeRevision += 1;
  invalidateAliasCheck();
  cancelDirectConnect();
  resetDirectCompute();
});
computeForm.addEventListener("keydown", event => {
  if (event.key === "Enter" && ["command", "password"].includes(event.target.name)) {
    event.preventDefault();
    byId("compute-connect").click();
  }
});
computeForm.addEventListener("input", async event => {
  if (event.target.name?.startsWith("role-") || event.target.name?.startsWith("check-")) {
    if (lastDirectCompute && preparedCompute) {
      invalidateAliasCheck(Boolean(activeComputeConnect) || computeInstalling);
      showDirectCompute(lastDirectCompute);
      if (lastDirectCompute.capabilities?.checked && !computeSelectionIssue(selectedComputeChecks())) {
        await refreshDirectCompute();
      }
    } else {
      byId("compute-play-games").hidden = !computeForm.elements.namedItem("role-play").checked;
      byId("compute-play-note").hidden = byId("compute-play-games").hidden;
    }
    return;
  }
  if (["katago-backend", "torch-backend"].includes(event.target.name)) {
    computeBackendTouched[event.target.name === "katago-backend" ? "contribution" : "gomoku"] = true;
    return;
  }
  if (["play", "training", "contribution"].includes(event.target.name)) {
    invalidateAliasCheck(Boolean(activeComputeConnect) || computeInstalling);
    if (!activeComputeConnect && !computeInstalling && !preparedCompute) byId("compute-check-result").hidden = true;
    return;
  }
  if (["command", "password"].includes(event.target.name)) {
    computeRevision += 1;
    cancelDirectConnect();
    invalidateAliasCheck();
    setupBusy(false);
    byId("compute-check-result").hidden = true;
    byId("compute-error").hidden = true;
    byId("compute-install-status").hidden = true;
    computeFingerprint = previousFingerprint = "";
    preparedCompute = null;
    lastDirectCompute = null;
    byId("compute-fingerprint").hidden = true;
    byId("compute-setup").hidden = true;
    byId("compute-apply-direct").disabled = true;
    byId("compute-connect").textContent = "连接并检查";
  }
});
byId("compute-connect").addEventListener("click", async event => {
  const button = event.currentTarget;
  const command = computeForm.elements.namedItem("command").value.trim();
  const password = computeForm.elements.namedItem("password").value;
  const preview = byId("compute-check-result");
  const errorBox = byId("compute-error");
  errorBox.hidden = true;
  preview.hidden = false;
  preparedCompute = null;
  lastDirectCompute = null;
  byId("compute-setup").hidden = true;
  byId("compute-install-status").hidden = true;
  byId("compute-apply-direct").disabled = true;
  if (!command || !password) { updateText(preview, "请填写 SSH 命令和登录密码。"); return; }
  const checks = selectedComputeChecks();
  if (computeSelectionIssue(checks)) { updateText(preview, computeSelectionIssue(checks)); return; }
  if (previousFingerprint && !window.confirm(
    `已通过服务商核实这台主机的新指纹吗？\n${command}\n新指纹 ${computeFingerprint}\n确认后将发送登录密码，登录成功才更新记录。`)) {
    updateText(preview, "已取消连接，原指纹已保留。");
    return;
  }
  const version = ++computeRevision;
  invalidateAliasCheck(true);
  button.disabled = true;
  const progressId = crypto.randomUUID().replaceAll("-", "");
  activeComputeConnect = progressId;
  let polling = false;
  const timer = setInterval(async () => {
    if (polling || activeComputeConnect !== progressId || version !== computeRevision || !computeDialog.open) return;
    polling = true;
    try {
      const status = await api("/api/compute-connect-progress", { progressId });
      if (activeComputeConnect === progressId && version === computeRevision && computeDialog.open) updateText(preview, status.message);
    } catch {} finally { polling = false; }
  }, 800);
  updateText(preview, "正在建立 SSH 连接…");
  try {
    const result = await api("/api/compute-connect", { command, password, fingerprint: computeFingerprint, progressId, checks,
      ...(previousFingerprint ? { previousFingerprint } : {}) });
    if (version !== computeRevision || !computeDialog.open) return;
    computeFingerprint = previousFingerprint = "";
    button.textContent = "连接并检查";
    showDirectCompute(result);
    if (!checksMatch(result.capabilities, selectedComputeChecks())) await refreshDirectCompute();
  } catch (error) {
    if (version !== computeRevision || !computeDialog.open) return;
    if (error.details?.fingerprint) {
      computeFingerprint = error.details.fingerprint;
      previousFingerprint = error.details.previousFingerprint || "";
      updateText(byId("compute-key-title"), previousFingerprint ? "SSH 主机指纹已变化，已暂停连接" : "首次连接，请核对服务器指纹");
      byId("compute-old-key").hidden = !previousFingerprint;
      updateText(byId("compute-old-key"), "原指纹 " + previousFingerprint);
      updateText(byId("compute-fingerprint-value"), (previousFingerprint ? "新指纹 " : "") + computeFingerprint);
      byId("compute-fingerprint").hidden = false;
      button.textContent = previousFingerprint ? "已核对，更新指纹并连接" : "已核对指纹，继续连接";
      updateText(preview, previousFingerprint ? "更换实例或重装系统可能导致指纹变化。请先向服务商核实新指纹，未核实请勿继续。"
        : "请核对上方指纹，确认一致后再继续连接。");
    } else {
      updateText(errorBox, error.message);
      errorBox.hidden = false;
      preview.hidden = true;
    }
  } finally {
    clearInterval(timer);
    if (activeComputeConnect === progressId) activeComputeConnect = null;
    if (version === computeRevision) {
      button.disabled = false;
      byId("compute-check").disabled = false;
    }
  }
});
function computeInstallVariant(component) {
  if (component === "analysis") {
    const selected = computeForm.elements.namedItem("analysis-backend")?.value || "auto";
    const recommended = lastDirectCompute?.capabilities?.requirements?.analysisBackend || "";
    const variant = selected === "auto" ? recommended : selected;
    if (!variant) {
      const error = new Error("没有检测到可自动准备的围棋 GPU 后端，请检查服务器显卡驱动；暂时不使用围棋可取消围棋准备。");
      error.code = "analysis_backend_unresolved";
      throw error;
    }
    return variant;
  }
  if (component === "contribution") return computeForm.elements.namedItem("katago-backend").value;
  if (component === "gomoku") return computeForm.elements.namedItem("torch-backend").value;
  return "";
}

function nextAnalysisAttempt(attempted) {
  const preferred = computeInstallVariant("analysis");
  const automatic = (computeForm.elements.namedItem("analysis-backend")?.value || "auto") === "auto";
  const requirements = lastDirectCompute?.capabilities?.requirements;
  const candidates = automatic ? [preferred, requirements?.analysisManagedBackend,
    requirements?.analysisOpenclGpu ? "opencl" : ""] : [preferred];
  return candidates.find(candidate => candidate && !attempted.has(candidate)) || "";
}

async function installComputeComponent(component, version, progress, variantOverride = "") {
  const variant = variantOverride || computeInstallVariant(component);
  const job = await api("/api/compute-install", { sessionId: preparedCompute, component, variant });
  while (version === computeRevision && computeDialog.open) {
    const status = await api("/api/compute-install-status", { jobId: job.jobId });
    if (version !== computeRevision || !computeDialog.open) return false;
    updateText(progress, status.message);
    if (status.state === "finished") {
      showDirectCompute(status.result);
      return true;
    }
    if (status.state === "failed") {
      if (status.result?.sessionId) {
        preparedCompute = status.result.sessionId;
        if (lastDirectCompute) lastDirectCompute = { ...lastDirectCompute, sessionId: preparedCompute };
      }
      throw new Error(status.message);
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  return false;
}

async function installCompute(component = null) {
  if (!preparedCompute || computeInstalling) return;
  const checks = selectedComputeChecks();
  if (computeSelectionIssue(checks) || !checksMatch(lastDirectCompute?.capabilities, checks)) {
    updateText(byId("compute-error"), "所选任务尚未完成检查，请先重新检查。");
    byId("compute-error").hidden = false;
    return;
  }
  const progress = byId("compute-install-status");
  const errorBox = byId("compute-error");
  const version = ++computeRevision;
  invalidateAliasCheck(true);
  errorBox.hidden = true;
  progress.hidden = false;
  setupBusy(true);
  updateText(progress, "正在准备下载安装…");
  try {
    const attempted = new Set();
    const attemptedAnalysis = new Set();
    let completedAny = false;
    for (;;) {
      const missing = component ? [component] : missingComputeComponents(lastDirectCompute?.capabilities, checks);
      let next = missing[0];
      let blockedAnalysis = null;
      if (!component && next === "analysis") {
        try {
          computeInstallVariant(next);
        } catch (error) {
          if (error.code !== "analysis_backend_unresolved") throw error;
          blockedAnalysis = error;
          next = missing.find(item => item !== "analysis");
        }
      }
      if (!next) {
        if (blockedAnalysis) {
          updateText(progress, completedAny ? "其他可准备的缺失项已处理；围棋分析引擎尚未安装。" : "未开始下载：没有可自动准备的围棋后端。");
          updateText(errorBox, blockedAnalysis.message);
          errorBox.hidden = false;
        } else {
          updateText(progress, "所需安装项已处理，并已重新检查。");
        }
        break;
      }
      let variant = "";
      if (next === "analysis") {
        variant = nextAnalysisAttempt(attemptedAnalysis);
        if (!variant) throw new Error("围棋引擎安装后仍未通过检查，请查看上方结果。");
        if (attemptedAnalysis.size) {
          updateText(progress, `前一个围棋后端未通过检查，正在尝试 ${analysisBackendNames[variant] || variant}…`);
        }
        const automatic = computeForm.elements.namedItem("analysis-backend").value === "auto";
        if (automatic && (variant.endsWith("managed") || variant === "opencl")) {
          const reason = attemptedAnalysis.size ? "上一个围棋方案未通过检查。" : "服务器运行库未匹配到官方 CUDA 组合。";
          const download = variant === "opencl" ? "OpenCL 分析引擎（约 36 MB）"
            : variant === "cuda121managed" ? "CUDA 12.1 + cuDNN 8.9.7 独立环境（约 1.18 GB）"
              : "CUDA 12.8 + cuDNN 9.8.0 独立环境（约 1.42 GB）";
          if (!window.confirm(`${reason}\n是否下载并安装 ${download}？\n仅用于围棋分析，不修改系统环境。取消将停止本次准备。`)) {
            updateText(progress, "已取消后续下载。已完成的组件会保留。");
            return;
          }
        }
        attemptedAnalysis.add(variant);
      } else {
        if (attempted.has(next)) throw new Error("安装后该组件仍未通过检查，请查看上方结果并处理运行环境。");
        attempted.add(next);
      }
      try {
        if (!await installComputeComponent(next, version, progress, variant)) return;
      } catch (error) {
        if (next !== "analysis" || version !== computeRevision || !computeDialog.open
            || !nextAnalysisAttempt(attemptedAnalysis)) throw error;
        updateText(progress, "围棋后端准备失败，正在尝试其他可用方案…");
        continue;
      }
      completedAny = true;
      if (component) {
        const requirements = lastDirectCompute?.capabilities?.requirements;
        const analysisFailed = component === "analysis"
          && (requirements?.analysisEngine === false || requirements?.analysisRun === false);
        if (!analysisFailed) return;
        if (!nextAnalysisAttempt(attemptedAnalysis)) throw new Error("围棋引擎安装后仍未通过检查，请查看上方结果。");
      }
    }
  } catch (error) {
    if (version === computeRevision && computeDialog.open) {
      updateText(progress, error.code === "analysis_backend_unresolved" ? "未开始下载。" : "准备未完成，请查看下方提示。");
      updateText(errorBox, error.message);
      errorBox.hidden = false;
    }
  } finally {
    if (version === computeRevision && computeDialog.open) setupBusy(false);
  }
}

for (const [id, component] of [
  ["compute-install-python", "python"], ["compute-install-analysis", "analysis"],
  ["compute-install-model", "model"], ["compute-install-contribution", "contribution"],
  ["compute-install-gomoku", "gomoku"],
]) byId(id).addEventListener("click", () => installCompute(component));
byId("compute-prepare-all").addEventListener("click", () => installCompute());

async function refreshDirectCompute() {
  if (!preparedCompute || computeInstalling) return;
  const checks = selectedComputeChecks();
  if (computeSelectionIssue(checks)) {
    showDirectCompute(lastDirectCompute);
    return;
  }
  const version = ++computeRevision;
  invalidateAliasCheck(true);
  const progress = byId("compute-install-status");
  const errorBox = byId("compute-error");
  errorBox.hidden = true;
  progress.hidden = false;
  setupBusy(true);
  updateText(progress, checks.analysis ? "正在重新检查所选任务；OpenCL 首次调优可能需要几分钟…" : "正在重新检查所选任务…");
  try {
    const result = await api("/api/compute-refresh", { sessionId: preparedCompute, checks });
    if (version !== computeRevision || !computeDialog.open) return;
    showDirectCompute(result);
    updateText(progress, "检查完成。");
  } catch (error) {
    if (version === computeRevision && computeDialog.open) {
      updateText(errorBox, error.message);
      errorBox.hidden = false;
    }
  } finally {
    if (version === computeRevision && computeDialog.open) setupBusy(false);
  }
}
byId("compute-recheck").addEventListener("click", refreshDirectCompute);

byId("compute-apply-direct").addEventListener("click", async event => {
  if (!preparedCompute || pending) return;
  const roles = Object.fromEntries(computeKeys.map(role => [role, computeForm.elements.namedItem(`role-${role}`).checked]));
  const errorBox = byId("compute-error");
  if (!Object.values(roles).some(Boolean)) { updateText(errorBox, "请选择至少一个任务。"); errorBox.hidden = false; return; }
  if (roles.play && state?.busy) { updateText(errorBox, "请等当前 AI 任务结束，再切换对局算力。"); errorBox.hidden = false; return; }
  const button = event.currentTarget;
  button.disabled = pending = true;
  requestVersion += 1;
  try {
    applyState(await api("/api/action", { action: "setRemotePasswordCompute", args: { sessionId: preparedCompute, roles } }));
    computeDialog.close();
  } catch (error) {
    updateText(errorBox, error.message === "invalid_action" ? "连接已过期或对局正忙，请重新连接后重试。" : error.message);
    errorBox.hidden = false;
    button.disabled = false;
  } finally { pending = false; render(); }
});
byId("compute-local").addEventListener("click", async event => {
  if (pending) return;
  const button = event.currentTarget;
  const errorBox = byId("compute-error");
  button.disabled = pending = true;
  requestVersion += 1;
  try {
    applyState(await api("/api/action", { action: "setRemoteCompute", args: { play: "", training: "", contribution: "" } }));
    computeDialog.close();
  } catch {
    updateText(errorBox, "切换失败；请等待当前 AI 任务结束后重试。");
    errorBox.hidden = false;
  } finally { button.disabled = pending = false; render(); }
});
byId("compute-check").addEventListener("click", async event => {
  const button = event.currentTarget;
  if (button.disabled) return;
  const aliases = [...new Set(Object.values(computeAliases()).filter(Boolean))];
  const preview = byId("compute-check-result");
  const version = ++computeAliasRevision;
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
    if (version === computeAliasRevision && computeDialog.open) updateText(preview, messages.join("\n"));
  } finally {
    if (version === computeAliasRevision) button.disabled = false;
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
    clearVariationView();
    mainView = trainingMode === "go" ? "contribute" : "training";
    render(trigger?.getBoundingClientRect());
  },
  report(trigger) {
    clearVariationView();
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
  openMistakeBook,
  closeMistakeBook,
  refreshMistakes,
  changeMistakeFilter,
  setAutoCollectMistakes,
  startMistake,
  resetMistake,
  deleteMistake,
  addCurrentMistake,
  addPuzzleMistake,
  openPuzzleBank,
  closePuzzleBank,
  refreshPuzzles,
  importPuzzles,
  exportPuzzles,
  deleteCustomPuzzle,
  changePuzzleFilter,
  startPuzzle,
  puzzleHint,
  puzzleSolution,
  puzzleNext,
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
  openExternalRecord: () => runLibraryAction("openRecord", { review: true }),
  exportSgf: () => runAction("exportSgf"),
  undo: () => runAction("undo"),
  setBoardStyle,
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
  rules: type => {
    if (type.startsWith("gomoku") && draft?.forbidden) {
      return type === "gomoku15" ? "15 × 15 连珠规则 · 禁手生效" : "9 × 9 连珠规则 · 禁手生效";
    }
    return gameRules[type];
  },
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
  first() {
    if (state?.mode === "practice" || !state?.total) return;
    runAction("jump", { ply: 0 });
  },
  last() {
    if (state?.mode === "practice" || !state?.total) return;
    runAction("jump", { ply: state.total });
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

byId("review-trial-undo").addEventListener("click", () => {
  clearVariationView();
  runAction("undoReviewTrial");
});
byId("review-trial-reset").addEventListener("click", () => {
  clearVariationView();
  runAction("resetReviewTrial");
});
byId("variation-analyze").addEventListener("click", () => {
  clearVariationView();
  runAction("analyzeVariations");
});
byId("continuous-analysis").addEventListener("click", () => {
  clearVariationView();
  runAction("setContinuousAnalysis", { enabled: !Boolean(state?.continuousAnalysis?.enabled) });
});
byId("variation-reset").addEventListener("click", () => {
  clearVariationView();
  runAction("selectVariation", { index: null });
});
byId("variation-count").addEventListener("change", async event => {
  const count = Number(event.currentTarget.value);
  clearVariationView();
  renderVariationDisplay();
  await runAction("setVariationCount", { count });
  // 若动作被拒绝或另一个动作正在等待，则恢复后端的实际数值。
  if (state) renderVariations();
});

function activeVariation() {
  const data = state?.mode === "review" && mainView === "play" ? state.variationReview : null;
  const options = data?.options || [];
  const index = variationHover == null ? -1 : options.findIndex(item => item.point === variationHover.point);
  const hovered = index >= 0 && variationHover?.preview
    ? { ...options[index], preview: variationHover.preview } : null;
  const pinnedIndex = variationPinned == null
    ? -1 : options.findIndex(item => item.point === variationPinned.point);
  const pinned = pinnedIndex >= 0 && variationPinned?.preview
    ? { ...options[pinnedIndex], preview: variationPinned.preview } : null;
  const preview = hovered?.preview || pinned?.preview || null;
  const activeIndex = hovered ? index : pinned ? pinnedIndex : preview ? data.selected : null;
  const view = hovered ? variationHover : pinned ? variationPinned : null;
  const total = preview?.sequence.length || 0;
  const hasSteps = Array.isArray(preview?.steps) && preview.steps.length === total;
  const step = view && hasSteps ? Math.max(0, Math.min(view.step ?? total, total)) : total;
  return { data, options, hovered, pinned, preview, activeIndex, total, step, hasSteps, view };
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
  const next = option?.preview ? {
    source, point, preview: option.preview, step: null, wheelDelta: 0,
  } : null;
  if (variationHover?.source === next?.source && variationHover?.point === next?.point) return;
  variationHover = next;
  renderVariationDisplay();
}

function pinVariation(point) {
  const option = (state?.variationReview?.options || []).find(item => item.point === point);
  if (!option?.preview) return variationPinned;
  const preview = variationHover?.point === point ? variationHover.preview : option.preview;
  variationPinned = {
    source: "pinned", point, preview, step: null, wheelDelta: 0,
  };
  renderVariationDisplay();
  return variationPinned;
}

function scrollVariation(event, source) {
  const view = variationHover
    ? (variationHover.source === source ? variationHover : null)
    : variationPinned;
  if (!view || event.defaultPrevented || event.ctrlKey || event.metaKey
      || event.altKey || event.shiftKey || !Number.isFinite(event.deltaY) || !event.deltaY
      || Math.abs(event.deltaX || 0) > Math.abs(event.deltaY)) return;
  const { total, step, hasSteps } = activeVariation();
  if (!hasSteps || !total) return;
  event.preventDefault();
  const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 120 : 1);
  if (Math.sign(delta) !== Math.sign(view.wheelDelta)) view.wheelDelta = 0;
  view.wheelDelta += delta;
  // 精密触控板会连续发出很小的增量；普通滚轮的一个事件至多推进一手。
  if (Math.abs(view.wheelDelta) < 40) return;
  view.wheelDelta = 0;
  const next = Math.max(0, Math.min(total, step + Math.sign(delta)));
  view.step = next === total ? null : next;
  if (next !== step) renderVariationDisplay();
}

byId("board").addEventListener("wheel", event => scrollVariation(event, "board"), { passive: false });
variationList.addEventListener("wheel", event => scrollVariation(event, "list"), { passive: false });

function renderVariationBoard(style) {
  if (!state) return;
  const { data, options, preview, activeIndex, total, step, hasSteps, view } = activeVariation();
  const boardStyle = style || state.boardStyle;
  // 查看任一条变化时只看当前线路，避免其他胜率点混在编号棋谱上。
  const reviewCandidates = preview ? [] : options.filter(item => Number.isInteger(item.point) && item.point >= 0)
    .map(item => ({ point: item.point, winrate: variationBlackRate(data, item),
      active: item === options[activeIndex] }));
  const trialMoves = state.reviewTrial?.active ? state.reviewTrial.movePoints : [];
  const steps = hasSteps ? preview.steps.slice(0, step) : [];
  const changedPoints = new Set(steps.flatMap(item => item.changes.map(([point]) => point)));
  let previewBoard = preview?.board;
  let variationMoves = preview?.movePoints;
  if (preview && view && hasSteps && step < total) {
    previewBoard = state.board.slice();
    for (const item of steps) {
      for (const [point, value] of item.changes) previewBoard[point] = value;
    }
    variationMoves = step ? steps[step - 1].movePoints : [];
  }
  const previewMoves = preview ? [
    ...trialMoves.map(point => point != null && !changedPoints.has(point)
      && state.board[point] === previewBoard[point] ? point : null),
    ...variationMoves,
  ] : [];
  boardView.render(preview
    ? { ...state, board: previewBoard, last: null, marks: [], dead: [], pv: [],
      movePoints: previewMoves, showMoveNumbers: true, showHeatmap: false,
      boardStyle, reviewCandidates, variationPreview: true }
    : { ...state, pv: options.length ? [] : state.pv, marks: options.length ? [] : state.marks,
      movePoints: state.reviewTrial?.active ? state.reviewTrial.movePoints : state.movePoints,
      showMoveNumbers: Boolean(state.reviewTrial?.active) || showMoveNumbers,
      showHeatmap: options.length ? false : showHeatmap,
      candidates: options.length ? [] : state.candidates, boardStyle,
      reviewCandidates, variationPreview: false });
}

// 指针移动只刷新棋盘和变化文案，不重绘 React 控件、不访问后端。
function renderVariationDisplay(style) {
  if (!state) return;
  const { data, options, hovered, pinned, preview, total, step, hasSteps } = activeVariation();
  if (data) {
    const continuous = Boolean(state.continuousAnalysis?.enabled);
    const status = hovered ? (hasSteps && total
      ? `悬停预览 ${hovered.label}（${step}/${total} 手）；线路已暂停更新，滚轮切换。`
      : `悬停预览 ${hovered.label}；线路已暂停更新。`)
      : pinned ? (hasSteps && total
        ? `已固定 ${pinned.label}（${step}/${total} 手）；线路更新已暂停，滚轮切换。`
        : `已固定 ${pinned.label}；线路更新已暂停。`)
        : preview ? "已固定变化；线路更新已暂停。"
        : options.length ? (continuous ? "持续采样中；悬停预览，点击列表固定变化。" : "悬停预览，点击列表固定变化；点击棋盘试下。")
          : data.busy ? "正在分析当前局面…"
            : data.canAnalyze ? "分析当前局面，查看推荐选点和变化。" : "当前局面无法分析，请检查棋局状态和模型开关。";
    updateText(byId("variation-status"), status);
    byId("variation-sequence").hidden = !preview;
    byId("variation-reset").hidden = !pinned;
    if (preview) updateText(byId("variation-sequence"), "变化手数：" + (step
      ? preview.sequence.slice(0, step).map((name, i) =>
        `${(state.reviewTrial?.count || 0) + i + 1}. ${name}`).join("  ") : "当前局面"));
  }
  renderVariationBoard(style);
}

function renderVariations() {
  const data = state.variationReview;
  byId("variation-review").hidden = state.mode !== "review";
  if (!data) return;
  if (variationHover && !(data.options || []).some(item => item.point === variationHover.point)) {
    clearVariationHoverPoint();
  }
  if (variationPinned && !(data.options || []).some(item => item.point === variationPinned.point)) {
    variationPinned = null;
  }
  byId("variation-analyze").disabled = !data.canAnalyze || pending;
  const continuous = Boolean(state.continuousAnalysis?.enabled);
  const continuousButton = byId("continuous-analysis");
  continuousButton.disabled = pending || (!continuous && (!data.canAnalyze || state.busy));
  continuousButton.textContent = continuous ? "停止持续分析" : "持续分析";
  continuousButton.setAttribute("aria-pressed", String(continuous));
  const count = byId("variation-count");
  count.value = String(data.count ?? 6);
  count.disabled = pending || (state.busy && !data.busy);
  updateText(byId("variation-count-status"), data.options.length < (data.count ?? 6)
    ? `当前 ${data.options.length} 个` : "");
  const signature = JSON.stringify([data.color, data.options.map(item => item.point)]);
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
        // 列表点选切换固定变化；再次点击同一项时退出并恢复普通候选点。
        const previous = variationPinned;
        if (previous?.point === item.point) {
          variationPinned = null;
          clearVariationHoverPoint();
          renderVariationDisplay();
          const removed = await runAction("selectVariation", { index: null });
          if (!removed) {
            variationPinned = previous;
            renderVariationDisplay();
          }
          return;
        }
        pinVariation(item.point);
        clearVariationHoverPoint();
        renderVariationDisplay();
        const selected = await runAction("selectVariation", {
          index: Number(row.dataset.index), point: item.point,
        });
        if (!selected) {
          variationPinned = previous;
          renderVariationDisplay();
        }
      });
      return row;
    }));
  }
  for (const row of variationList.children) {
    const index = Number(row.dataset.index);
    const rate = variationBlackRate(data, data.options[index]);
    row.children[1].textContent = rate == null ? "胜率暂无" : `黑胜率 ${(rate * 100).toFixed(1)}%`;
    row.disabled = pending || (state.busy && !data.busy);
    row.setAttribute("aria-pressed", String(index === data.selected));
  }
}

function renderLessons() {
  const signature = JSON.stringify(state.lessons);
  if (signature !== lessonSignature) {
    lessonSignature = signature;
    const collected = new Set(state.collectedLessonPlies || []);
    lessonList.replaceChildren(...state.lessons.map(({ index, ply }) => {
      const wrap = document.createElement("div");
      wrap.className = "lesson-row-wrap";
      wrap.dataset.index = index;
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
      const collectBtn = document.createElement("button");
      collectBtn.type = "button";
      collectBtn.className = "lesson-collect-btn glass-control";
      const isCollected = collected.has(ply);
      collectBtn.textContent = isCollected ? "已收录" : "收录";
      collectBtn.setAttribute("aria-pressed", String(isCollected));
      collectBtn.addEventListener("click", () => {
        addLessonMistake(index);
      });
      wrap.append(row, collectBtn);
      return wrap;
    }));
  }
  const collected = new Set(state.collectedLessonPlies || []);
  for (const wrap of lessonList.children) {
    const row = wrap.querySelector(".lesson");
    if (row) {
      row.setAttribute("aria-pressed", String(Number(row.dataset.index) === state.selectedLesson));
    }
    const btn = wrap.querySelector(".lesson-collect-btn");
    if (btn) {
      const match = state.lessons.find(item => Number(item.index) === Number(wrap.dataset.index));
      if (match) {
        const isCollected = collected.has(match.ply);
        btn.textContent = isCollected ? "已收录" : "收录";
        btn.setAttribute("aria-pressed", String(isCollected));
      }
    }
  }
  const noticeEl = byId("mistake-notice");
  if (noticeEl) {
    const text = mistakeFeedback || state.mistakeNotice || "";
    noticeEl.textContent = text;
    noticeEl.hidden = !text;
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
  renderImmersive();
  const revealingPage = page.hidden;
  const reveal = revealingPage ? page : mainView === "play" && pane.hidden ? pane : null;
  for (const [name, element] of Object.entries(pages)) element.hidden = name !== pageName;
  byId("room-go-controls").hidden = trainingMode !== "go";
  byId("room-gomoku-controls").hidden = trainingMode !== "gomoku";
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
    trainingRoom.monitor(inRoom && window.QixiTrainingRoom.shouldMonitor(
      trainingMode, roomSelection[trainingMode], state?.cloudTraining));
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
    byId("coach").hidden = reviewing;
    byId("review").hidden = !reviewing;
    const hasPractice = Boolean(practice);
    byId("review-empty").hidden = hasPractice || haveOriginalMoves();
    byId("review-content").hidden = !hasPractice && !haveOriginalMoves() && state.branches.length === 0;
    const isMistakePractice = Boolean(practice && practice.kind === "mistake");
    const isPuzzlePractice = Boolean(practice && practice.kind === "puzzle");
    const practiceHeading = isPuzzlePractice ? (practice.puzzleTitle || "残局练习") : isMistakePractice ? "错题重做" : "关键手练习";
    const modeText = isPuzzlePractice ? "残局练习" : practiceHeading;
    updateText(byId("screen-title"), mode === "practice" ? practiceHeading : mode === "branch" ? "重下分支" : reviewing ? "棋谱复盘" : gameNames[state.game] + "对局");
    const modeLabel = byId("mode-label");
    modeLabel.hidden = mode === "play";
    updateText(modeLabel, mode === "practice" ? modeText : mode === "branch" ? "重下分支"
      : state.reviewTrial?.active ? "试下" : "原局回放");
    updateText(byId("turn-label"), state.status);
    byId("turn-stone").hidden = reviewing || state.ended;
    byId("turn-stone").classList.toggle("light", state.turn === -1);
    updateText(byId("move-number"), state.reviewTrial?.active ? "试下第 " + state.reviewTrial.count + " 手"
      : state.moves ? "第 " + state.moves + " 手" : "等待首手");
    byId("last-move").hidden = !state.lastLabel;
    byId("move-separator").hidden = !state.lastLabel;
    updateText(byId("last-move"), state.lastLabel ? "末手 " + state.lastLabel : "");
    byId("board-tools").hidden = mode === "practice" || (!state.moves && !state.canPass && !state.canScore && !state.canResume && !state.candidates?.length && !state.canExportSgf);
    updateText(byId("review-step"), state.reviewTrial?.active
      ? `${state.reviewTrial.basePly} + ${state.reviewTrial.count}` : state.moves + " / " + state.total);
    byId("review-trial-actions").hidden = mode !== "review" || !state.reviewTrial?.active;
    byId("review-nav").hidden = mode === "practice";
    byId("practice-panel").hidden = !practice;
    byId("key-moves").hidden = isMistakePractice || isPuzzlePractice;
    byId("review-extras").hidden = Boolean(practice);
    const lineNames = { trial: "我的走法", actual: "实战", reference: "参考变化" };
    if (practice) {
      updateText(byId("practice-line"), isPuzzlePractice ? (practice.puzzleGoal || "") : ("当前线路 · " + lineNames[practice.line]));
      const instructionEl = byId("practice-instruction");
      const instructionText = state.busy ? "正在分析应手…" : (state.notes || "");
      updateText(instructionEl, instructionText);
      instructionEl.hidden = !instructionText;
    }
    const practiceTitleEl = byId("practice-title");
    if (practiceTitleEl) {
      practiceTitleEl.textContent = practiceHeading;
    }
    const practiceBadgeEl = byId("practice-badge");
    if (practiceBadgeEl) {
      if (isPuzzlePractice) {
        if (practice.puzzleStatus === "solved") {
          practiceBadgeEl.textContent = "已通过";
          practiceBadgeEl.dataset.result = "pass";
          practiceBadgeEl.hidden = false;
        } else if (practice.puzzleStatus === "failed") {
          practiceBadgeEl.textContent = "再想想";
          practiceBadgeEl.dataset.result = "fail";
          practiceBadgeEl.hidden = false;
        } else {
          delete practiceBadgeEl.dataset.result;
          practiceBadgeEl.hidden = true;
        }
      } else if (isMistakePractice) {
        if (practice.mistakePassed === true) {
          practiceBadgeEl.textContent = `答对 · 连对 ${practice.mistakeStreak || 0}/2`;
          practiceBadgeEl.dataset.result = "pass";
          practiceBadgeEl.hidden = false;
        } else if (practice.mistakePassed === false) {
          practiceBadgeEl.textContent = "偏离参考解";
          practiceBadgeEl.dataset.result = "fail";
          practiceBadgeEl.hidden = false;
        } else {
          delete practiceBadgeEl.dataset.result;
          practiceBadgeEl.hidden = true;
        }
      } else {
        delete practiceBadgeEl.dataset.result;
        practiceBadgeEl.hidden = true;
      }
    }
    const saveBtn = byId("practice-save-btn");
    if (saveBtn) {
      saveBtn.hidden = state && state.canSave === false;
      saveBtn.disabled = state && state.canSave === false;
    }
    updateText(byId("coach-message"), state.notes || "落子前可向教练获取提示。");
    const forbiddenTag = state.forbidden === "both" ? " · 双方禁手"
      : (state.forbidden === "black" || state.forbidden === true ? " · 黑棋禁手" : "");
    updateText(byId("summary-game"), gameLabels[state.game] + forbiddenTag);
    updateText(byId("summary-opponent"), state.opponent);
    updateText(byId("summary-side"), state.side);
    byId("side-stone").classList.toggle("light", state.side === "执白");
    renderLessons();
    renderVariations();
    byId("branch-empty").hidden = state.branches.length !== 0;
    renderRecentRecordMessages();
    renderWinrateChart("winrate-chart-play", reviewing ? [] : state.curve, state.moves, false, state.total);
    renderWinrateChart("winrate-chart-review", reviewing ? state.curve : [], state.moves, true, state.total);
    renderLiveWinrateVisibility();
    renderVariationDisplay(boardStyle);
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
    canExportSgf: Boolean(state?.canExportSgf),
    hasCandidates: Boolean(state?.candidates?.length),
    canUndo: Boolean(state?.canUndo),
    undoLimit: state?.undoLimit ?? 0,
    undoRemaining: state?.undoRemaining ?? 0,
    boardStyle,
    boardStyleLabel: currentBoardStyleLabel(),
    boardStyles: BOARD_STYLE_ORDER,
    mistakeBookOpen,
    mistakeBookInstance,
    mistakeBookTrigger,
    mistakeBookBusy,
    mistakeBookError,
    mistakes,
    mistakeFilters,
    canCollectCurrent: Boolean(state && !state.busy && state.mode === "review" && state.total > 0),
    mistakeSummary: state?.mistakeSummary || { total: 0, unmastered: 0, reviewing: 0, mastered: 0, autoCollect: true, puzzleCount: 0, masteryRate: 0 },
    puzzleBankOpen,
    puzzleBankInstance,
    puzzleBankTrigger,
    puzzleBankBusy,
    puzzleBankError,
    puzzleBankFeedback,
    puzzles,
    puzzleFilters,
    puzzleSummary: state?.puzzleSummary || {
      total: 0,
      solved: 0,
      attempted: 0,
      customCount: 0,
      solveRate: 0,
      byGame: {
        gomoku_9: { total: 0, solved: 0 },
        gomoku_15: { total: 0, solved: 0 },
        go_9: { total: 0, solved: 0 },
        go_19: { total: 0, solved: 0 },
      },
    },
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
  const placeholder = Boolean(interactive || state?.mode === "play");
  if ((known.length === 0 && !placeholder) || state?.mode === "practice") {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const scrub = Boolean(interactive && (known.length > 0 || Number(totalPly) > 0));
  container.dataset.clickable = scrub ? "true" : "false";
  container.dataset.empty = known.length ? "false" : "true";

  const width = 280;
  const height = 60;
  const padY = 4;
  const spanY = height - padY * 2;
  const humanVsHuman = state?.opponent === "本地双人";
  const humanSide = state?.side === "执白" ? -1 : 1;
  // 复盘走势固定展示黑方胜率；对局中的实时图仍按当前玩家方显示。
  const displaySides = interactive ? [1] : humanVsHuman ? [1, -1] : [humanSide];
  const colors = { 1: "#2e2b27", "-1": "#a9583e" };
  const names = { 1: "黑", "-1": "白" };
  const rateFor = (point, side) => side === 1 ? point.black : 1 - point.black;
  const maxPly = Math.max(Number(totalPly) || 0, ...known.map(pt => pt.ply), 1);
  const points = known.slice().sort((a, b) => a.ply - b.ply).map(pt => {
    const black = Math.min(1, Math.max(0, pt.winrate));
    const x = (pt.ply / maxPly) * width;
    return {
      x,
      ply: pt.ply,
      black,
    };
  });

  const curPt = points.find(pt => pt.ply === currentPly);
  const recentPt = interactive ? null : points.filter(pt => pt.ply <= currentPly).at(-1);
  const shownPt = curPt || recentPt;

  const head = document.createElement("div");
  head.className = "winrate-chart-head";
  const labelSpan = document.createElement("span");
  labelSpan.textContent = interactive
    ? (state?.busy ? "胜率走势 · 分析中…"
      : points.length ? "胜率走势" : "胜率走势 · 等待分析")
    : state?.busy ? "实时胜率 · 分析中"
      : recentPt ? "实时胜率 · 最近分析" : "实时胜率 · 等待分析";

  const legend = document.createElement("span");
  legend.className = "winrate-legend";
  for (const side of displaySides) {
    const sideItem = document.createElement("span");
    sideItem.className = "winrate-side";
    const percentage = shownPt ? `${Math.round(rateFor(shownPt, side) * 100)}%` : "—";
    if (recentPt) {
      const source = recentPt.ply ? `第 ${recentPt.ply} 手` : "开局局面";
      sideItem.title = state?.busy
        ? `显示${source}的${names[side]}方胜率，本手仍在分析。`
        : `显示${source}最近一次有效的${names[side]}方胜率。`;
    }
    const sideDot = document.createElement("i");
    sideDot.className = `winrate-dot ${side === 1 ? "black" : "white"}`;
    const sideText = document.createElement("strong");
    sideText.textContent = `${names[side]} ${percentage}`;
    sideItem.append(sideDot, sideText);
    legend.append(sideItem);
  }
  head.append(labelSpan, legend);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
  for (const side of displaySides) {
    const grad = document.createElementNS("http://www.w3.org/2000/svg", "linearGradient");
    grad.id = `winrate-grad-${containerId}-${side}`;
    grad.setAttribute("x1", "0"); grad.setAttribute("y1", "0");
    grad.setAttribute("x2", "0"); grad.setAttribute("y2", "1");
    const stop1 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
    stop1.setAttribute("offset", "0%"); stop1.setAttribute("stop-color", colors[side]);
    stop1.setAttribute("stop-opacity", displaySides.length === 1 ? "0.14" : "0.08");
    const stop2 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
    stop2.setAttribute("offset", "100%"); stop2.setAttribute("stop-color", colors[side]);
    stop2.setAttribute("stop-opacity", "0.01");
    grad.append(stop1, stop2);
    defs.append(grad);
  }
  svg.append(defs);

  const midline = document.createElementNS("http://www.w3.org/2000/svg", "line");
  midline.setAttribute("x1", "0"); midline.setAttribute("y1", height / 2);
  midline.setAttribute("x2", width); midline.setAttribute("y2", height / 2);
  midline.setAttribute("stroke", "#8d817344");
  midline.setAttribute("stroke-dasharray", "3 3");
  svg.append(midline);

  const firstX = points.length ? points[0].x : 0;
  const lastX = points.length ? points[points.length - 1].x : 0;
  const paths = new Map();
  for (const side of displaySides) {
    const pathD = points.map((pt, i) => {
      const y = padY + (1 - rateFor(pt, side)) * spanY;
      return `${i === 0 ? "M" : "L"} ${pt.x} ${y}`;
    }).join(" ");
    paths.set(side, pathD);
    if (points.length >= 2) {
      const area = document.createElementNS("http://www.w3.org/2000/svg", "path");
      area.setAttribute("d", `${pathD} L ${lastX} ${height} L ${firstX} ${height} Z`);
      area.setAttribute("fill", `url(#winrate-grad-${containerId}-${side})`);
      svg.append(area);
    }
  }

  for (const side of displaySides) {
    if (points.length < 2) continue;
    const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
    line.setAttribute("d", paths.get(side));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", colors[side]);
    line.setAttribute("stroke-width", "2");
    if (displaySides.length > 1 && side === -1) line.setAttribute("stroke-dasharray", "4 3");
    svg.append(line);
  }

  if (interactive && Array.isArray(state?.lessons)) {
    const lessonPlys = new Set(state.lessons.map(item => item.ply));
    for (const pt of points) {
      if (!lessonPlys.has(pt.ply)) continue;
      const mark = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      mark.setAttribute("cx", pt.x);
      mark.setAttribute("cy", padY + (1 - rateFor(pt, displaySides[0])) * spanY);
      mark.setAttribute("r", "3");
      mark.setAttribute("fill", "#c53e25");
      mark.setAttribute("stroke", "#fff");
      mark.setAttribute("stroke-width", "1.2");
      svg.append(mark);
    }
  }

  if (interactive) {
    for (const side of displaySides) {
      for (const pt of points) {
        const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        dot.setAttribute("cx", pt.x);
        dot.setAttribute("cy", padY + (1 - rateFor(pt, side)) * spanY);
        dot.setAttribute("r", "1.6");
        dot.setAttribute("fill", colors[side]);
        dot.setAttribute("fill-opacity", "0.7");
        svg.append(dot);
      }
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

  if (shownPt) {
    for (const side of displaySides) {
      const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      marker.setAttribute("cx", shownPt.x);
      marker.setAttribute("cy", padY + (1 - rateFor(shownPt, side)) * spanY);
      marker.setAttribute("r", "3.5");
      marker.setAttribute("fill", side === 1 ? "#2e2b27" : "#fffdfa");
      marker.setAttribute("stroke", side === 1 ? "#fff" : "#a9583e");
      marker.setAttribute("stroke-width", side === 1 ? "1.4" : "1.6");
      svg.append(marker);
    }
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
          await actions.jump(Number.isInteger(state?.total) ? Math.min(ply, state.total) : ply);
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

window.addEventListener("pointerdown", () => {
  window.QixiSound?.unlock?.();
}, { once: true });

window.addEventListener("keydown", event => {
  window.QixiSound?.unlock?.();
  const tag = event.target?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target?.isContentEditable) return;
  if (mainView !== "play" || event.defaultPrevented || document.querySelector("dialog[open]")) return;
  if (draft || recordLibraryOpen || mistakeBookOpen || puzzleBankOpen || notice || branchDeleteTarget) return;
  if (document.activeElement === byId("board") && (event.key === "ArrowLeft" || event.key === "ArrowRight")) return;
  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && (event.key === "z" || event.key === "Z")) {
    if (state?.canUndo) {
      event.preventDefault();
      actions.undo();
    }
    return;
  }
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === "ArrowLeft" && state?.canPrevious) {
    event.preventDefault();
    actions.previous();
  } else if (event.key === "ArrowRight" && state?.canNext) {
    event.preventDefault();
    actions.next();
  } else if (event.key === "Home" && state && state.mode !== "practice" && state.total > 0) {
    event.preventDefault();
    actions.jump(0);
  } else if (event.key === "End" && state && state.mode !== "practice" && state.total > 0) {
    event.preventDefault();
    actions.jump(state.total);
  } else if ((event.key === "m" || event.key === "M") && window.QixiSound) {
    event.preventDefault();
    window.QixiSound.toggleMuted();
  }
});

if (session) {
  refresh();
} else {
  updateText(byId("turn-label"), "请从「启动棋习」打开正式应用。");
}
render();
