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
let notice;
let reportVisible = false;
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

function updateText(element, value) {
  const text = String(value ?? "");
  if (element.textContent !== text) element.textContent = text;
}

function applyState(next, origin) {
  const text = JSON.stringify(next);
  if (stateText === text && !connectionLost) return;
  
  // Track move / capture / game over sounds
  if (state && next && window.QixiSound) {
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
          window.QixiSound.playCapture();
        } else if (addedCount > 0) {
          window.QixiSound.playStone();
        }
      }

      if (!state.ended && next.ended) {
        setTimeout(() => {
          window.QixiSound.playGameOver();
        }, 160);
      }
      if (next.status && next.status !== state.status
          && /禁手|不能落子|自杀|重复历史/.test(next.status)) {
        window.QixiSound.playInvalid();
      }
    }

    lastTrackedGameId = nextGameId;
  } else if (next) {
    lastTrackedGameId = next.recordId || `${next.game}:${next.size}:${next.opponent}:${next.side}`;
  }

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
      reportVisible = false;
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
    reportVisible = false;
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
  reportVisible = false;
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
  draft = { type, side, opponent: options.includes(opponent) ? opponent : options[0], forbidden: mode, undoLimit: limit };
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
  const { type, side, opponent, forbidden, undoLimit } = draft;
  if (await runAction("newGame", { game: type, side, opponent, forbidden, undoLimit: undoLimit ?? 3 })) {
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
  openExternalRecord: () => runLibraryAction("openRecord"),
  importSgf: () => runLibraryAction("importSgf"),
  exportSgf: () => runAction("exportSgf"),
  undo: () => runAction("undo"),
  setBoardStyle,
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
    if (state?.mode === "practice") return;
    runAction("jump", { ply });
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
    updateText(modeLabel, mode === "practice" ? modeText : mode === "branch" ? "重下分支" : "原局回放");
    updateText(byId("turn-label"), state.status);
    byId("turn-stone").hidden = reviewing || state.ended;
    byId("turn-stone").classList.toggle("light", state.turn === -1);
    updateText(byId("move-number"), state.moves ? "第 " + state.moves + " 手" : "等待首手");
    byId("last-move").hidden = !state.lastLabel;
    byId("move-separator").hidden = !state.lastLabel;
    updateText(byId("last-move"), state.lastLabel ? "末手 " + state.lastLabel : "");
    byId("board-tools").hidden = mode === "practice" || (!state.moves && !state.canPass && !state.canScore && !state.canResume && !state.candidates?.length && !state.undoLimit && !state.game?.startsWith("go"));
    updateText(byId("review-step"), state.moves + " / " + state.total);
    byId("review-nav").hidden = mode === "practice";
    byId("practice-panel").hidden = !practice;
    byId("key-moves").hidden = isMistakePractice || isPuzzlePractice;
    byId("review-coach").hidden = Boolean(practice);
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
    byId("branch-empty").hidden = state.branches.length !== 0;
    renderRecentRecordMessages();
    renderWinrateChart("winrate-chart-play", reviewing ? [] : state.curve, state.moves, false);
    renderWinrateChart("winrate-chart-review", reviewing ? state.curve : [], state.moves, true);
    boardView.render({ ...state, showMoveNumbers, showHeatmap, boardStyle });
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
    canExportSgf: Boolean(state?.game?.startsWith("go")),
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
  const maxPly = Math.max(...curve.map(pt => pt.ply), 1);
  const points = curve.map(pt => {
    const black = Math.min(1, Math.max(0, pt.winrate));
    const white = 1 - black;
    const x = (pt.ply / maxPly) * width;
    return {
      x,
      yBlack: padY + (1 - black) * spanY,
      yWhite: padY + (1 - white) * spanY,
      ply: pt.ply,
      black,
      white,
    };
  });

  const blackPathD = points.map((pt, i) => (i === 0 ? `M ${pt.x} ${pt.yBlack}` : `L ${pt.x} ${pt.yBlack}`)).join(" ");
  const whitePathD = points.map((pt, i) => (i === 0 ? `M ${pt.x} ${pt.yWhite}` : `L ${pt.x} ${pt.yWhite}`)).join(" ");
  const firstX = points[0].x;
  const lastX = points[points.length - 1].x;
  const areaD = `${blackPathD} L ${lastX} ${height} L ${firstX} ${height} Z`;

  const curPt = points.find(pt => pt.ply === currentPly) || points[points.length - 1];
  const blackPct = curPt ? Math.round(curPt.black * 100) : 50;
  const whitePct = 100 - blackPct;

  const head = document.createElement("div");
  head.className = "winrate-chart-head";
  const labelSpan = document.createElement("span");
  labelSpan.textContent = interactive ? "胜率 · 点击跳转" : "实时胜率";

  const legend = document.createElement("span");
  legend.className = "winrate-legend";

  const blackItem = document.createElement("span");
  blackItem.className = "winrate-side";
  const blackDot = document.createElement("i");
  blackDot.className = "winrate-dot black";
  const blackText = document.createElement("strong");
  blackText.textContent = `黑 ${blackPct}%`;
  blackItem.append(blackDot, blackText);

  const whiteItem = document.createElement("span");
  whiteItem.className = "winrate-side";
  const whiteDot = document.createElement("i");
  whiteDot.className = "winrate-dot white";
  const whiteText = document.createElement("strong");
  whiteText.textContent = `白 ${whitePct}%`;
  whiteItem.append(whiteDot, whiteText);

  legend.append(blackItem, whiteItem);
  head.append(labelSpan, legend);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
  const grad = document.createElementNS("http://www.w3.org/2000/svg", "linearGradient");
  grad.id = "winrate-grad-" + containerId;
  grad.setAttribute("x1", "0"); grad.setAttribute("y1", "0"); grad.setAttribute("x2", "0"); grad.setAttribute("y2", "1");
  const stop1 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
  stop1.setAttribute("offset", "0%"); stop1.setAttribute("stop-color", "#2e2b27"); stop1.setAttribute("stop-opacity", "0.14");
  const stop2 = document.createElementNS("http://www.w3.org/2000/svg", "stop");
  stop2.setAttribute("offset", "100%"); stop2.setAttribute("stop-color", "#2e2b27"); stop2.setAttribute("stop-opacity", "0.01");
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
    const whiteLine = document.createElementNS("http://www.w3.org/2000/svg", "path");
    whiteLine.setAttribute("d", whitePathD);
    whiteLine.setAttribute("fill", "none");
    whiteLine.setAttribute("stroke", "#a9583e");
    whiteLine.setAttribute("stroke-opacity", "0.85");
    whiteLine.setAttribute("stroke-width", "1.75");
    svg.append(whiteLine);

    const blackLine = document.createElementNS("http://www.w3.org/2000/svg", "path");
    blackLine.setAttribute("d", blackPathD);
    blackLine.setAttribute("fill", "none");
    blackLine.setAttribute("stroke", "#2e2b27");
    blackLine.setAttribute("stroke-width", "2");
    svg.append(blackLine);
  }

  if (interactive && Array.isArray(state?.lessons)) {
    const lessonPlys = new Set(state.lessons.map(item => item.ply));
    for (const pt of points) {
      if (!lessonPlys.has(pt.ply)) continue;
      const mark = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      mark.setAttribute("cx", pt.x); mark.setAttribute("cy", pt.yBlack);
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

    const whiteCur = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    whiteCur.setAttribute("cx", curPt.x); whiteCur.setAttribute("cy", curPt.yWhite);
    whiteCur.setAttribute("r", "3");
    whiteCur.setAttribute("fill", "#fffdfa");
    whiteCur.setAttribute("stroke", "#a9583e");
    whiteCur.setAttribute("stroke-width", "1.6");
    svg.append(whiteCur);

    const blackCur = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    blackCur.setAttribute("cx", curPt.x); blackCur.setAttribute("cy", curPt.yBlack);
    blackCur.setAttribute("r", "3.5");
    blackCur.setAttribute("fill", "#2e2b27");
    blackCur.setAttribute("stroke", "#fff");
    blackCur.setAttribute("stroke-width", "1.4");
    svg.append(blackCur);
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

window.addEventListener("pointerdown", () => {
  window.QixiSound?.unlock?.();
}, { once: true });

window.addEventListener("keydown", event => {
  window.QixiSound?.unlock?.();
  const tag = event.target?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target?.isContentEditable) return;
  if (draft || recordLibraryOpen || mistakeBookOpen || puzzleBankOpen || notice || branchDeleteTarget || reportVisible) return;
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
