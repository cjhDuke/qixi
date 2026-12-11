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
const analysisBackendNames = {
  cuda128: "CUDA 12.8 / cuDNN 9.8",
  cuda125: "CUDA 12.5 / cuDNN 8.9",
  cuda121: "CUDA 12.1 / cuDNN 8.9",
  opencl: "OpenCL",
};
const computeAliases = () => Object.fromEntries(computeKeys.map(role => [role, computeForm.elements.namedItem(role).value.trim()]));
let computeRevision = 0;
let computeAliasRevision = 0;
let computeFingerprint = "";
let preparedCompute = null;
let computeInstalling = false;
let activeComputeConnect = null;
let lastDirectCompute = null;

function cancelDirectConnect() {
  if (!activeComputeConnect) return;
  const progressId = activeComputeConnect;
  activeComputeConnect = null;
  api("/api/compute-connect-cancel", { progressId }).catch(() => {});
}

function setupBusy(busy) {
  computeInstalling = busy;
  for (const id of ["compute-install-python", "compute-install-analysis", "compute-install-model", "compute-install-contribution",
    "compute-install-gomoku", "compute-recheck", "compute-connect", "compute-check"]) byId(id).disabled = busy;
  byId("compute-apply-direct").disabled = busy || !preparedCompute
    || lastDirectCompute?.capabilities?.requirements?.python === false;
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
  const play = computeForm.elements.namedItem("role-play").checked;
  const training = computeForm.elements.namedItem("role-training").checked;
  const contribution = computeForm.elements.namedItem("role-contribution").checked;
  const checks = [["analysis", "围棋", play], ["gomoku", "五子棋", play],
    ["training", "自对弈训练", training], ["contribution", "官方贡献", contribution]];
  const lines = checks.filter(([, , enabled]) => enabled)
    .map(([key, label]) => `${label}：${status[key] ? "可用" : status.details?.[key] || "缺少远程依赖"}`);
  lastDirectCompute = result;
  preparedCompute = result.sessionId;
  computeForm.elements.namedItem("password").value = "";
  byId("compute-fingerprint").hidden = true;
  byId("compute-apply-direct").disabled = computeInstalling || requirements?.python === false;
  const preview = byId("compute-check-result");
  preview.hidden = false;
  const gpuVersion = status.cuda && (status.cudaVersion || status.cudnnVersion)
    ? `（CUDA ${status.cudaVersion || "未知"}${status.cudnnVersion ? ` / cuDNN ${status.cudnnVersion}` : ""}）`
    : "";
  const gpu = play || training ? [`PyTorch GPU：${status.cuda ? "可用" : "未检测到（五子棋将使用 CPU）"}${gpuVersion}`] : [];
  updateText(preview, [`已连接 ${result.host}（Python ${status.python || "未检测到"}）`, ...lines, ...gpu,
    "选择需要的任务后点击“使用这台主机”。"].join("\n"));
  byId("compute-setup").hidden = !requirements;
  if (!requirements) return;
  const pythonMissing = requirements.python === false;
  byId("compute-setup-python").hidden = !pythonMissing;
  byId("compute-setup-analysis").hidden = pythonMissing || !play || requirements.analysisEngine !== false;
  byId("compute-setup-model").hidden = pythonMissing || !play || requirements.goModel !== false;
  byId("compute-setup-contribution").hidden = pythonMissing || !contribution || requirements.contributionEngine !== false;
  byId("compute-setup-gomoku").hidden = pythonMissing || !(play || training) || (requirements.torch !== false && status.cuda);
  updateText(byId("compute-install-analysis"), requirements.analysisInstalled ? "重新下载" : "下载并安装");
  updateText(byId("compute-install-contribution"), requirements.contributionInstalled ? "下载其他版本" : "下载并安装");
  const notes = [];
  if (pythonMissing) notes.push("未在棋习环境、PATH 或常见 Conda 路径找到 Python 3.10+；"
    + "可点击安装独立 Python，之后继续安装其他组件。服务器需要 Linux x86_64 和 tar。 ");
  if (play && requirements.goModel === false) notes.push("首次围棋分析会从本机同步默认模型；若本机缺失，请先点击“准备并上传”。官方贡献不需要它。 ");
  if (play && requirements.analysisEngine === false) {
    if (requirements.analysisBackend) {
      notes.push(`检测到可匹配的 ${analysisBackendNames[requirements.analysisBackend] || requirements.analysisBackend} 分析包；仅远程下围棋/复盘时需要。 `);
    } else if (status.cuda) {
      notes.push("检测到 CUDA，但无法确认它与 KataGo v1.16.3 分析包完全匹配；自动选择不会退回 OpenCL，请明确选择后端。 ");
    } else {
      notes.push("围棋分析引擎不会自动安装；只做官方贡献时请取消“对局与分析”。 ");
    }
  }
  if (contribution && requirements.memfd === false) notes.push("服务器缺少 Linux memfd 支持，暂不能运行官方贡献。 ");
  if (contribution && requirements.contributionEngine === false) notes.push(requirements.contributionInstalled
    ? "引擎已下载，请先处理上面的运行库提示；需要切换后端时可下载其他版本。 "
    : "显卡驱动与 OpenCL/CUDA/ROCm 运行库需要服务器预先具备。 ");
  byId("compute-setup-note").hidden = !notes.length;
  updateText(byId("compute-setup-note"), notes.join(""));
}

function resetDirectCompute() {
  computeFingerprint = "";
  preparedCompute = null;
  lastDirectCompute = null;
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

function openCompute() {
  if (!state || computeDialog.open) return;
  for (const role of computeKeys) computeForm.elements.namedItem(role).value =
    state.remoteComputeType?.[role] === "alias" ? state.remoteCompute?.[role] || "" : "";
  resetDirectCompute();
  byId("compute-error").hidden = true;
  byId("compute-check-result").hidden = true;
  computeDialog.showModal();
}

byId("compute-open").addEventListener("click", openCompute);
byId("compute-cancel").addEventListener("click", () => computeDialog.close());
computeDialog.addEventListener("close", () => {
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
computeForm.addEventListener("input", event => {
  if (event.target.name?.startsWith("role-")) {
    if (lastDirectCompute && preparedCompute) {
      invalidateAliasCheck(Boolean(activeComputeConnect) || computeInstalling);
      showDirectCompute(lastDirectCompute);
    }
    return;
  }
  if (["katago-backend", "torch-backend"].includes(event.target.name)) return;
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
    computeFingerprint = "";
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
    const result = await api("/api/compute-connect", { command, password, fingerprint: computeFingerprint, progressId });
    if (version !== computeRevision || !computeDialog.open) return;
    showDirectCompute(result);
  } catch (error) {
    if (version !== computeRevision || !computeDialog.open) return;
    if (error.details?.fingerprint) {
      computeFingerprint = error.details.fingerprint;
      updateText(byId("compute-fingerprint-value"), computeFingerprint);
      byId("compute-fingerprint").hidden = false;
      button.textContent = "已核对指纹，继续连接";
      updateText(preview, "请核对上方指纹；确认一致后点击“已核对指纹，继续连接”。");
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
for (const [id, component, variantField] of [
  ["compute-install-python", "python", null], ["compute-install-analysis", "analysis", null],
  ["compute-install-model", "model", null],
  ["compute-install-contribution", "contribution", "katago-backend"],
  ["compute-install-gomoku", "gomoku", "torch-backend"],
]) {
  byId(id).addEventListener("click", async () => {
    if (!preparedCompute || computeInstalling) return;
    const progress = byId("compute-install-status");
    const errorBox = byId("compute-error");
    let variant = "";
    if (component === "analysis") {
      const selected = computeForm.elements.namedItem("analysis-backend")?.value || "auto";
      const recommended = lastDirectCompute?.capabilities?.requirements?.analysisBackend || "";
      variant = selected === "auto" ? recommended : selected;
      if (!variant) {
        updateText(errorBox, "没有检测到完全匹配的围棋分析后端。请选择与服务器 CUDA/cuDNN 匹配的版本；只做官方贡献不需要安装分析引擎。");
        errorBox.hidden = false;
        return;
      }
    } else if (variantField) {
      variant = computeForm.elements.namedItem(variantField).value;
    }
    const version = ++computeRevision;
    invalidateAliasCheck(true);
    errorBox.hidden = true;
    progress.hidden = false;
    setupBusy(true);
    updateText(progress, "正在准备下载安装…");
    try {
      const job = await api("/api/compute-install", { sessionId: preparedCompute, component, variant });
      while (version === computeRevision && computeDialog.open) {
        const status = await api("/api/compute-install-status", { jobId: job.jobId });
        if (version !== computeRevision || !computeDialog.open) return;
        updateText(progress, status.message);
        if (status.state === "finished") {
          setupBusy(false);
          showDirectCompute(status.result);
          return;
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
    } catch (error) {
      if (version === computeRevision && computeDialog.open) {
        updateText(errorBox, error.message);
        errorBox.hidden = false;
      }
    } finally {
      if (version === computeRevision && computeDialog.open) {
        setupBusy(false);
      }
    }
  });
}
byId("compute-recheck").addEventListener("click", async () => {
  if (!preparedCompute || computeInstalling) return;
  const version = ++computeRevision;
  invalidateAliasCheck(true);
  const progress = byId("compute-install-status");
  const errorBox = byId("compute-error");
  errorBox.hidden = true;
  progress.hidden = false;
  setupBusy(true);
  updateText(progress, "正在重新检查远程环境（AppImage 首次解包可能稍慢）…");
  try {
    const result = await api("/api/compute-refresh", { sessionId: preparedCompute });
    if (version !== computeRevision || !computeDialog.open) return;
    setupBusy(false);
    showDirectCompute(result);
    updateText(progress, "检查完成。");
  } catch (error) {
    if (version === computeRevision && computeDialog.open) {
      updateText(errorBox, error.message);
      errorBox.hidden = false;
    }
  } finally {
    if (version === computeRevision && computeDialog.open) {
      setupBusy(false);
    }
  }
});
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
    mainView = "training";
    render(trigger?.getBoundingClientRect());
  },
  contribute(trigger) {
    mainView = "contribute";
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

function render(origin) {
  const mode = state?.mode || "play";
  const reviewing = mode !== "play";
  const practice = state?.practice || null;
  const route = mainView === "play" && reviewing ? "review" : mainView;
  const pages = { play: byId("desk"), training: byId("training-view"), contribute: byId("contribution-view"), report: byId("report-view") };
  const page = pages[mainView];
  const pane = byId(reviewing ? "review" : "coach");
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
