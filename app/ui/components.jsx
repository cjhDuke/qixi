import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal } from "react-dom";
import { Button, Combobox, Dialog, Input, Menu, Modal, SegmentedControl } from "glisse";
import { animateReveal } from "./reveal.js";

const navItems = [
  { value: "play", label: "对局室" },
  { value: "report", label: "训练报告" },
];
const tools = [
  { value: "play", label: "教练提示" },
  { value: "review", label: "棋谱复盘" },
];
const chessTypes = [
  { value: "go19", label: "19 路围棋" },
  { value: "go9", label: "9 路围棋" },
  { value: "gomoku15", label: "15 路五子棋" },
  { value: "gomoku", label: "9 路五子棋" },
];
const colors = ["执黑", "执白"].map(value => ({ value, label: value }));
const recordGames = { go: "围棋", gomoku: "五子棋" };
const recordStatuses = { playing: "进行中", scoring: "待数子", finished: "已结束" };
const recordGameOptions = Object.entries({ all: "全部棋种", ...recordGames }).map(([value, label]) => ({ value, label }));
const recordStatusOptions = Object.entries({ all: "全部状态", ...recordStatuses }).map(([value, label]) => ({ value, label }));
const templateHost = document.getElementById("component-template");
const root = createRoot(templateHost || document.getElementById("glisse-root"));


function portal(id, children) {
  return createPortal(children, document.getElementById(id), id);
}

function portalButton(id, index) {
  return document.getElementById(id)?.querySelectorAll("button")[index];
}

function moveReviewActionFocus(event) {
  if (event.defaultPrevented || !event.target.matches("button")) return;
  const buttons = [...event.currentTarget.querySelectorAll("button:not(:disabled)")];
  const forward = getComputedStyle(event.currentTarget).direction === "rtl" ? "ArrowLeft" : "ArrowRight";
  const backward = forward === "ArrowRight" ? "ArrowLeft" : "ArrowRight";
  const index = buttons.indexOf(event.target);
  const positions = { [forward]: index + 1, [backward]: index - 1, Home: 0, End: buttons.length - 1 };
  const next = buttons[positions[event.key]];
  if (next) {
    event.preventDefault();
    next.focus();
  }
}

function revealDetails(event) {
  const details = event.target;
  if (!(details instanceof HTMLDetailsElement) || !details.open) return;
  const summary = details.querySelector(":scope > summary");
  const content = details.querySelector(":scope > .reveal-content");
  if (summary && content) animateReveal(content, summary.getBoundingClientRect());
}

document.addEventListener("toggle", revealDetails, true);

function Icon({ name }) {
  return (
    <svg aria-hidden="true" className="icon">
      <use href={"#i-" + name} />
    </svg>
  );
}

function SetupChoice({ id, label, items, value, onValueChange, wide = false }) {
  const field = useRef(null);
  const labelId = id + "-label";
  const selected = items.find(item => item.value === value);

  useLayoutEffect(() => {
    const input = field.current.querySelector("input");
    let frame;
    let cancel;
    const observer = new MutationObserver(() => {
      cancelAnimationFrame(frame);
      cancel?.();
      if (input.getAttribute("aria-expanded") !== "true") return;
      frame = requestAnimationFrame(() => {
        const list = document.getElementById(input.getAttribute("aria-controls"));
        const menu = list?.closest(".lg-combobox-card");
        if (menu) cancel = animateReveal(menu, input.getBoundingClientRect(), { kind: "menu" });
      });
    });
    observer.observe(input, { attributes: true, attributeFilter: ["aria-expanded"] });
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      cancel?.();
    };
  }, []);

  function closeWithInput(event) {
    if (event.currentTarget.getAttribute("aria-expanded") !== "true") return;
    event.preventDefault();
    field.current.querySelector(".lg-combobox-toggle").click();
  }

  function openWithKeyboard(event) {
    if ((event.key !== "Enter" && event.key !== " ") ||
        event.currentTarget.getAttribute("aria-expanded") === "true") return;
    event.preventDefault();
    event.currentTarget.click();
  }

  return (
    <div ref={field} className={wide ? "setup-field setup-wide" : "setup-field"}>
      <label id={labelId} htmlFor={id}>{label}</label>
      <Combobox
        id={id}
        className="setup-dropdown"
        aria-labelledby={labelId}
        aria-autocomplete="none"
        items={items}
        value={value}
        inputValue={selected?.label || ""}
        readOnly
        inputMode="none"
        onClick={closeWithInput}
        onKeyDown={openWithKeyboard}
        onValueChange={next => { if (next !== null) onValueChange(next); }}
      />
    </div>
  );
}

function RevealModal({ open, trigger, onOpenChange, children, id = "glass-setup-dialog", className = "", ...props }) {
  const dialog = useRef(null);
  const lastContent = useRef(children);
  const progress = useRef(0);
  const [retained, setRetained] = useState(false);

  useLayoutEffect(() => {
    if (open) lastContent.current = children;
  }, [open, children]);

  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node || (!open && !node.open)) {
      if (!open) setRetained(false);
      return;
    }
    if (open) setRetained(true);

    let frame;
    let card;
    let cancel;
    let framesLeft = 12;
    function finish() {
      progress.current = open ? 1 : 0;
      delete node.dataset.qixiRevealing;
      if (open) {
        node.dataset.qixiRevealLanded = "";
      } else {
        delete node.dataset.qixiRevealLanded;
        setRetained(false);
      }
    }
    function start() {
      card = node.querySelector(".lg-modal-card:not(.qixi-reveal-copy, [data-ahead] *)");
      if (!node.open || !card?.offsetHeight) {
        if (open && framesLeft-- > 0) frame = requestAnimationFrame(start);
        else finish();
        return;
      }
      node.dataset.qixiRevealing = "";
      if (!open) card.inert = true;
      cancel = animateReveal(card, trigger?.getBoundingClientRect(), {
        kind: "modal",
        closing: !open,
        from: progress.current,
        onProgress: value => { progress.current = value; },
        scrim: node.querySelector(".lg-dialog-scrim"),
        onFinish: finish,
      });
    }
    frame = requestAnimationFrame(start);
    return () => {
      cancelAnimationFrame(frame);
      cancel?.();
      delete node.dataset.qixiRevealing;
      if (card) card.inert = false;
    };
  }, [open, trigger]);

  return (
    <Modal
      {...props}
      id={id}
      ref={dialog}
      className={`glass-setup-dialog qixi-reveal-modal ${className}`}
      open={open || retained}
      onOpenChange={next => { if (!next && open) onOpenChange(false); }}
    >
      {open ? children : lastContent.current}
    </Modal>
  );
}

function Setup({ draft, trigger, actions }) {
  return (
    <RevealModal
      open={Boolean(draft)}
      trigger={trigger}
      onOpenChange={actions.closeSetup}
      title={<span className="glass-setup-heading">新开一局</span>}
      closeButton={false}
      size="lg"
      footer={
        <>
          <Button onClick={actions.closeSetup}>取消</Button>
          <Button variant="filled" onClick={actions.startGame}>开始对局</Button>
        </>
      }
    >
      {draft && (
        <div className="glass-setup-fields">
          <SetupChoice id="glass-game" label="棋种" items={chessTypes} value={draft.type}
            onValueChange={actions.changeType} />
          <SetupChoice id="glass-side" label="执子" items={colors} value={draft.side}
            onValueChange={side => actions.changeSetting({ side })} />
          <p className="setup-rules">{actions.rules(draft.type)}</p>
          <SetupChoice id="glass-opponent" label="陪练对手" wide value={draft.opponent}
            items={actions.opponents(draft.type).map(value => ({ value, label: value }))}
            onValueChange={opponent => actions.changeSetting({ opponent })} />
          <details className="setup-advanced setup-wide">
            <summary className="glass-control">权重管理</summary>
            <div className="reveal-content">
              <Button size="md" onClick={actions.importModels}>导入三档权重</Button>
            </div>
          </details>
        </div>
      )}
    </RevealModal>
  );
}

function ModelDebug({ view, actions }) {
  const [values, setValues] = useState(null);
  const [weights, setWeights] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [error, setError] = useState("");
  const asStrings = settings => Object.fromEntries(Object.entries(settings).map(([game, fields]) =>
    [game, Object.fromEntries(Object.entries(fields).map(([key, value]) => [key, String(value)]))]));

  useEffect(() => {
    if (view.modelDebugOpen && view.modelDebug) {
      setValues(asStrings(view.modelDebug.settings));
      setWeights({ ...view.modelDebug.weights });
      setAnalysis({ ...view.modelDebug.analysisEnabled });
      setError("");
    }
  }, [view.modelDebugOpen]);

  const change = (game, key, value) => {
    setValues(current => ({ ...current, [game]: { ...current[game], [key]: value } }));
    setError("");
  };
  const apply = async () => {
    if (!values || !weights || !analysis) return;
    const settings = {};
    for (const game of ["go", "gomoku"]) {
      if (!view.modelDebug.weightOptions[game].includes(weights[game])) {
        setError("所选模型权重不可用，请重新选择。");
        return;
      }
      settings[game] = {};
      for (const [key, raw] of Object.entries(values[game])) {
        if (!raw.trim() || !Number.isFinite(Number(raw))) {
          setError("请为每项输入有效数字。");
          return;
        }
        settings[game][key] = Number(raw);
      }
      const minimumVisits = game === "go" ? 2 : 1;
      if (!Number.isInteger(settings[game].visits) || settings[game].visits < minimumVisits || settings[game].visits > 100000) {
        setError(`${game === "go" ? "围棋" : "五子棋"}访问次数须为 ${minimumVisits} 至 100000 的整数。`);
        return;
      }
      if (settings[game].maxTime < 0 || settings[game].maxTime > 600) {
        setError("思考时间上限须为 0 至 600 秒。");
        return;
      }
    }
    if (settings.go.policyTemperature !== 0 && (settings.go.policyTemperature < 0.01 || settings.go.policyTemperature > 5)) {
      setError("围棋搜索宽度须为 0（默认）或 0.01 至 5。");
      return;
    }
    if (settings.gomoku.exploration < 0.1 || settings.gomoku.exploration > 5) {
      setError("五子棋探索系数须为 0.1 至 5。");
      return;
    }
    if (await actions.saveModelDebug(settings, weights, analysis)) actions.closeModelDebug();
  };
  const field = (game, key, label, min, max, step) => (
    <label className="model-debug-field" key={key}>
      <span>{label}</span>
      <input type="number" min={min} max={max} step={step} value={values[game][key]}
        onChange={event => change(game, key, event.target.value)} />
    </label>
  );
  const last = view.modelDebug?.last;
  return (
    <RevealModal id="glass-model-debug-dialog" className="model-debug-dialog"
      open={view.modelDebugOpen} trigger={view.modelDebugTrigger} onOpenChange={actions.closeModelDebug}
      title={<span className="glass-setup-heading">模型调试</span>} closeButton={false} size="lg"
      footer={<>
        <Button disabled={view.pending} onClick={() => {
          setValues(asStrings(view.modelDebug.defaults));
          setWeights({ ...view.modelDebug.weightDefaults });
          setAnalysis(current => ({ ...view.modelDebug.analysisDefaults,
            ...(view.modelDebug.analysisBusyGame && { [view.modelDebug.analysisBusyGame]:
              current?.[view.modelDebug.analysisBusyGame] ?? view.modelDebug.analysisEnabled[view.modelDebug.analysisBusyGame] }) }));
          setError("");
        }}>恢复默认</Button>
        <Button disabled={view.pending} onClick={actions.closeModelDebug}>取消</Button>
        <Button disabled={view.pending} variant="filled" onClick={apply}>应用</Button>
      </>}>
      {values && weights && analysis && <div className="model-debug-content">
        <p>参数用于后续 AI 应手；所选权重作为新对局的默认对手，已有棋谱继续使用原权重。提示与复盘使用各自的分析设置。</p>
        <fieldset><legend>围棋 · KataGo</legend><div className="model-debug-fields">
          <SetupChoice id="debug-go-weight" label="围棋新对局权重" wide value={weights.go}
            items={view.modelDebug.weightOptions.go.map(value => ({ value, label: view.modelDebug.weightLabels.go[value] }))}
            onValueChange={value => setWeights(current => ({ ...current, go: value }))} />
          <label className="model-analysis-toggle"><input type="checkbox" checked={analysis.go}
            disabled={view.pending || view.modelDebug.analysisBusyGame === "go"}
            onChange={event => setAnalysis(current => ({ ...current, go: event.target.checked }))} />启用提示与复盘的模型分析</label>
          {field("go", "visits", "访问次数上限（至少 2 次）", 2, 100000, 1)}
          {field("go", "maxTime", "思考时间上限（秒）", 0, 600, "any")}
          {field("go", "policyTemperature", "搜索宽度（0 为引擎默认）", 0, 5, "any")}
          <Button size="md" disabled={view.pending || view.modelDebugBusy} onClick={() => actions.importModelWeight("go")}>添加围棋权重…</Button>
        </div></fieldset>
        <fieldset><legend>五子棋</legend><div className="model-debug-fields">
          <SetupChoice id="debug-gomoku-weight" label="五子棋新对局权重" wide value={weights.gomoku}
            items={view.modelDebug.weightOptions.gomoku.map(value => ({ value, label: view.modelDebug.weightLabels.gomoku[value] }))}
            onValueChange={value => setWeights(current => ({ ...current, gomoku: value }))} />
          <label className="model-analysis-toggle"><input type="checkbox" checked={analysis.gomoku}
            disabled={view.pending || view.modelDebug.analysisBusyGame === "gomoku"}
            onChange={event => setAnalysis(current => ({ ...current, gomoku: event.target.checked }))} />启用提示与复盘的模型分析</label>
          {field("gomoku", "visits", "访问次数上限", 1, 100000, 1)}
          {field("gomoku", "maxTime", "思考时间上限（秒）", 0, 600, "any")}
          {field("gomoku", "exploration", "探索系数（默认 1.5）", 0.1, 5, "any")}
          <Button size="md" disabled={view.pending || view.modelDebugBusy} onClick={() => actions.importModelWeight("gomoku")}>添加五子棋权重…</Button>
        </div></fieldset>
        {view.modelDebug.importMessage && <p role="status">{view.modelDebug.importMessage}</p>}
        {view.modelDebug.analysisBusyGame && <p role="status">当前正在分析，完成后可切换对应棋种的模型分析开关。</p>}
        <p>关闭模型分析不会影响 AI 对手下棋；五子棋仍保留直接连五和唯一挡五提示，围棋不再生成模型提示或复盘。</p>
        <p>时间填 0 表示不限；访问次数和时间达到任一上限即停止。加载模型或完成单次推理可能额外耗时。设置仅在本次启动期间有效。</p>
        <div className="model-debug-result" aria-live="polite"><strong>最近一次 AI 思考</strong>
          {last ? <p>{last.game === "go" ? "围棋" : "五子棋"} · {last.opponent} · 落子 {last.move}<br />
            实际访问 {last.visits ?? "未知"} 次 · 总耗时 {last.elapsed.toFixed(2)} 秒<br />
            当时设置：访问上限 {last.settings.visits} 次，时间上限 {last.settings.maxTime || "不限"}{last.settings.maxTime ? " 秒" : ""}，
            {last.game === "go" ? `搜索宽度 ${last.settings.policyTemperature || "引擎默认"}` : `探索系数 ${last.settings.exploration}`}</p>
            : <p>本次启动后暂无记录。</p>}
        </div>
        {error && <p className="model-debug-error" role="alert">{error}</p>}
      </div>}
    </RevealModal>
  );
}

function Notice({ notice, actions }) {
  return (
    <Dialog
      id="glass-notice"
      open={Boolean(notice)}
      onOpenChange={open => { if (!open) actions.closeNotice(); }}
      title={notice?.title}
      description={notice?.text}
      actions={
        <>
          <Button onClick={actions.closeNotice}>关闭</Button>
        </>
      }
    />
  );
}

function RecordActions({ label, busy, items }) {
  const menuRef = useRef(null);
  useLayoutEffect(() => {
    const menu = menuRef.current;
    const trigger = menu.querySelector("button");
    const panel = menu.closest(".lg-modal-card");
    if (!panel) return;
    let card = null;
    const position = () => {
      const box = trigger.getBoundingClientRect();
      const bounds = panel.getBoundingClientRect();
      const width = card.offsetWidth;
      const height = card.offsetHeight;
      const top = card.dataset.side === "top" ? box.bottom - height : box.top;
      const clamp = (value, limit) => Math.max(0, Math.min(value, limit));
      card.style.setProperty("--qixi-menu-left", `${clamp(box.right - bounds.left - width, bounds.width - width)}px`);
      card.style.setProperty("--qixi-menu-top", `${clamp(top - bounds.top, bounds.height - height)}px`);
    };
    const detach = () => {
      window.removeEventListener("resize", position);
      window.removeEventListener("scroll", position, true);
    };
    const observer = new MutationObserver(() => {
      const next = menu.querySelector('.lg-menu-card:not([data-phase="ahead"])');
      if (card !== next) {
        detach();
        card = next;
        if (!card) return;
        window.addEventListener("resize", position);
        window.addEventListener("scroll", position, true);
      }
      if (card) position();
    });
    observer.observe(menu, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-phase", "data-side"] });
    return () => { observer.disconnect(); detach(); };
  }, []);

  return <Menu ref={menuRef} className="record-library-menu" aria-label={label}
    items={items.map(item => busy && item !== "separator" ? { ...item, disabled: true } : item)} />;
}

function RecordManageDialog({ manage, onClose, onRestoreFocus, actions }) {
  const [title, setTitle] = useState("");
  const [manageError, setManageError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (manage) {
      setTitle(manage.record?.title || "");
      setManageError("");
    }
  }, [manage]);

  return (
    <Dialog open={Boolean(manage)} onClose={onRestoreFocus} onOpenChange={open => {
      if (!open && !saving) onClose();
    }} title={manage?.kind === "rename" ? "重命名棋谱" : `删除“${manage?.record?.title || `${recordGames[manage?.record?.game] || "棋谱"} · ${manage?.record?.size} 路`}”？`}
      description={manage?.kind === "delete" ? "移到 Windows 回收站，包含该对局的重下分支。" : "标题可留空，最多 80 个 Unicode 字符。"}
      actions={<><Button disabled={saving} onClick={onClose}>取消</Button><Button destructive={manage?.kind === "delete"} variant={manage?.kind === "rename" ? "filled" : "glass"} loading={saving}
        onClick={async () => {
          if (!manage) return;
          setSaving(true); setManageError("");
          try {
            const result = await actions.manageRecord(manage.kind, manage.record, title);
            if (result === true) onClose();
            else setManageError(typeof result === "string" ? result : "棋谱操作未完成，请重试。");
          } finally { setSaving(false); }
        }}>{manage?.kind === "rename" ? "保存" : "删除对局"}</Button></>}>
      {manage?.kind === "rename" && <label className="record-rename-field">棋谱标题<Input aria-label="棋谱标题" value={title} onValueChange={value => setTitle(Array.from(value).slice(0, 80).join(""))} /> <span>{Array.from(title).length} / 80</span></label>}
      {manageError && <p className="recent-records-message recent-records-error" role="alert">{manageError}</p>}
    </Dialog>
  );
}

function RecordLibrary({ view, actions, onManage }) {
  const records = view.recordLibrary?.records || [];
  const filtered = records.filter(record =>
    (view.recordLibraryFilters.game === "all" || record.game === view.recordLibraryFilters.game) &&
    (view.recordLibraryFilters.status === "all" || record.status === view.recordLibraryFilters.status)
  );
  return <RevealModal id="glass-record-library-dialog" open={view.recordLibraryOpen} trigger={view.recordLibraryTrigger}
    onOpenChange={actions.closeRecordLibrary} title={<span className="glass-setup-heading">棋谱库</span>}
    closeButton size="lg" className="qixi-record-library" footer={<>
      <Button disabled={view.recordLibraryBusy} onClick={actions.openExternalRecord}>打开外部 JSON…</Button>
      <Button disabled={view.recordLibraryBusy} onClick={actions.refreshRecordLibrary}>刷新</Button>
    </>}>
    <div className="record-library-content">
      <div className="record-library-filters">
        <SetupChoice id="record-game-filter" label="棋种" items={recordGameOptions}
          value={view.recordLibraryFilters.game} onValueChange={value => actions.changeRecordLibraryFilter("game", value)} />
        <SetupChoice id="record-status-filter" label="状态" items={recordStatusOptions}
          value={view.recordLibraryFilters.status} onValueChange={value => actions.changeRecordLibraryFilter("status", value)} />
      </div>
      {view.recordLibraryBusy && <p className="recent-records-message" role="status">正在读取棋谱库…</p>}
      {!view.recordLibraryBusy && view.recordLibrary?.warning && <p className="recent-records-message" role="status">{view.recordLibrary.warning}</p>}
      {view.recordLibraryError && <p className="recent-records-message recent-records-error" role="alert">{view.recordLibraryError}</p>}
      {!view.recordLibraryBusy && records.length === 0 && !view.recordLibraryError && <p className="recent-records-empty">暂无保存的棋谱。</p>}
      {!view.recordLibraryBusy && records.length > 0 && filtered.length === 0 && <p className="recent-records-empty">没有符合筛选条件的棋谱。</p>}
      <ul className="record-library-list">{filtered.map(record => {
        const label = record.title || `${recordGames[record.game] || "棋谱"} · ${record.size} 路`;
        const gameMeta = `${recordGames[record.game] || "棋谱"} · ${record.size} 路`;
        const meta = `${record.moves} 手 · ${recordStatuses[record.status] || record.status} · ${record.opponent || "未知对手"} · ${new Date(record.savedAt).toLocaleString("zh-CN")}`;
        const canResume = record.availability === "ready" && record.status === "playing";
        const action = record.status === "scoring" ? "继续数子" : canResume ? "续下" : "打开复盘";
        return <li className="recent-record-row record-library-row" key={record.id} data-record-id={record.id}><div className="recent-record-details"><strong>{label}</strong><span>{record.title ? `${gameMeta} · ` : ""}{meta}</span>
          {record.availability !== "ready" && <span className="glass-chip">{record.availability === "legacy" ? "旧版权重" : "原引擎或权重不可用"}</span>}
        </div><div className="record-library-row-actions"><Button disabled={view.recordLibraryBusy} onClick={() => actions.openRecentRecord(record.id)}>{action}</Button>
          <RecordActions label={`棋谱“${label}”的更多操作`} busy={view.recordLibraryBusy} items={[
            { label: "重命名", onSelect: () => onManage("rename", record, "library") },
            { label: "删除对局", destructive: true, onSelect: () => onManage("delete", record, "library") },
          ]} />
        </div></li>;
      })}</ul>
    </div>
  </RevealModal>;
}

function BranchDeletePrompt({ view, actions }) {
  const target = view.branchDeleteTarget;
  return <Dialog id="glass-branch-delete-dialog" open={Boolean(target)} onOpenChange={open => { if (!open && !view.pending) actions.closeDeleteBranch(); }}
    title={`删除分支 ${target ? target.index + 1 : ""}？`}
    description={target ? `将删除分支 ${target.index + 1}，起点为第 ${target.ply} 手。此操作无法撤销。` : ""}
    actions={<><Button disabled={view.pending} onClick={actions.closeDeleteBranch}>取消</Button>
      <Button destructive loading={view.pending} onClick={actions.deleteBranch}>删除分支</Button></>}>
    {view.branchDeleteError && <p className="recent-records-message recent-records-error" role="alert">{view.branchDeleteError}</p>}
  </Dialog>;
}

function RecentRecord({ record, busy, onOpen, onManage }) {
  const game = `${recordGames[record.game]} · ${record.size} 路`;
  const title = record.title || game;
  const meta = `${record.title ? `${game} · ` : ""}${record.moves} 手 · ${recordStatuses[record.status]}`;
  const canResume = record.availability === "ready" && record.status === "playing";
  const action = record.status === "scoring" ? "继续数子" : canResume ? "续下" : "打开复盘";
  return (
    <li className="recent-record-row" data-record-id={record.id}>
      <div className="recent-record-details">
        <strong>{title}</strong><span>{meta}</span>
        {record.availability !== "ready" && <span className="glass-chip recent-record-availability">
          {record.availability === "legacy" ? "旧版权重" : "原引擎或权重不可用"}
        </span>}
      </div>
      <div className="record-library-row-actions">
        <Button size="md" className="qixi-rounded-action" disabled={busy} aria-label={`${action} · ${title} · ${meta}`}
          onClick={() => onOpen(record.id)}>{action}</Button>
        <RecordActions label={`棋谱“${title}”的更多操作`} busy={busy} items={[
          { label: "重命名", onSelect: () => onManage("rename", record, "recent") },
          { label: "删除对局", destructive: true, onSelect: () => onManage("delete", record, "recent") },
        ]} />
      </div>
    </li>
  );
}

function DeskControls({ view, actions }) {
  const reviewing = view.route === "review";
  const [manage, setManage] = useState(null);
  const managedRef = useRef({ id: "", source: "library" });
  const openManage = (kind, record, source) => {
    managedRef.current = { id: record.id, source };
    setManage({ kind, record });
  };
  const restoreManageFocus = () => {
    const { id, source } = managedRef.current;
    const host = source === "library"
      ? document.getElementById("glass-record-library-dialog")
      : document.getElementById("recent-records");
    if (!host || (source === "library" && !host.open)) return;
    const trigger = host.querySelector(`[data-record-id="${id}"] .record-library-menu button`);
    (trigger || host.querySelector("button"))?.focus({ preventScroll: true });
  };
  return (
    <>
      {portal("glass-nav",
        <SegmentedControl aria-label="主导航" size="lg" items={navItems} value={view.route === "report" ? "report" : "play"}
          onValueChange={value => value === "report"
            ? actions.report(portalButton("glass-nav", 1))
            : actions.play(portalButton("glass-nav", 0))} />
      )}
      {portal("glass-main-actions",
        <>
          <Button size="lg" icon={<Icon name="folder" />} onClick={event => actions.openRecordLibrary(event.currentTarget)}>打开棋谱</Button>
          {view.continueRecordId && <Button size="lg" onClick={() => actions.openRecentRecord(view.continueRecordId)}>继续上局</Button>}
          <Button size="lg" variant="filled" icon={<Icon name="plus" />}
            onClick={event => actions.openSetup(event.currentTarget)}>新开一局</Button>
        </>
      )}
      {portal("glass-analysis-shortcut", (() => {
        const info = view.analysisShortcut;
        const status = info?.state || "unloaded";
        const label = { ready: "关闭分析", loading: "加载中…", error: "重试启动" }[status] || "启动分析";
        return <div className="analysis-shortcut-control">
          <div className="analysis-shortcut-row">
            <span aria-hidden="true" className={`analysis-indicator${status === "ready" ? " is-ready" : ""}`} />
            <Button size="md" disabled={!info?.canToggle || view.pending} onClick={actions.toggleModelAnalysis}
              aria-label={`${label}，${info?.message || "模型尚未加载"}`}>{label}</Button>
          </div>
          <span className="analysis-shortcut-note" role="status" aria-live="polite" title={info?.message}>
            {info?.message || "模型尚未加载"}
          </span>
        </div>;
      })())}
      {portal("glass-model-debug",
        <Button size="md" aria-haspopup="dialog" onClick={event => actions.openModelDebug(event.currentTarget)}>模型调试</Button>
      )}
      {portal("glass-side-tabs", view.practice ? null :
        <SegmentedControl aria-label="对局工具" size="lg" items={tools} value={reviewing ? "review" : "play"}
          onValueChange={value => value === "review"
            ? actions.review(portalButton("glass-side-tabs", 1))
            : actions.play(portalButton("glass-side-tabs", 0))} />
      )}
      {portal("glass-previous", view.practice ? null :
        <Button size="md" disabled={!view.canPrevious} onClick={actions.previous}>上一手</Button>
      )}
      {portal("glass-next", view.practice ? null :
        <Button size="md" disabled={!view.canNext} onClick={actions.next}>下一手</Button>
      )}
      {portal("glass-hint",
        <Button size="md" disabled={view.hintDisabled} onClick={actions.hint}>{view.hintLabel}</Button>
      )}
      {portal("glass-analyze",
        <Button id="analyze" size="sm" className="qixi-compact-action" disabled={!view.canAnalyze}
          onClick={actions.analyze}>分析关键手</Button>
      )}
      {portal("glass-review-actions", view.reviewActionsHidden ? null :
        <div className="qixi-review-actions" role="toolbar" aria-label="复盘操作" onKeyDown={moveReviewActionFocus}>
          <Button size="md" disabled={!view.canRestart} onClick={actions.restart}>从此处重下</Button>
          <Button size="md" disabled={!view.canCompare} onClick={actions.compare}>对照实战</Button>
          <Button size="md" onClick={event => actions.play(event.currentTarget)}>回到原局</Button>
        </div>
      )}
      {portal("branch-list", view.branches.map(({ index, ply }) => (
        <div className="branch-row-wrap" key={index}>
          <Button size="md" className="branch-row" data-index={index} aria-pressed={view.activeBranch === index}
            onClick={() => actions.branch(index)}>分支 {index + 1} · 第 {ply} 手</Button>
          <Button size="md" className="branch-delete-button" aria-label={`删除分支 ${index + 1}，第 ${ply} 手`}
            onClick={() => actions.confirmDeleteBranch(index)}>删除</Button>
        </div>
      )))}
      {portal("board-tools", !view.practice && <>
        {view.hasMoves && <Button id="toggle-move-numbers" size="md" className="qixi-rounded-action" aria-pressed={view.showMoveNumbers} onClick={actions.toggleMoveNumbers}>{view.showMoveNumbers ? "隐藏手数" : "显示手数"}</Button>}
        {view.hasCandidates && <Button id="toggle-heatmap" size="md" className="qixi-rounded-action" aria-pressed={view.showHeatmap} onClick={actions.toggleHeatmap}>{view.showHeatmap ? "隐藏热力图" : "AI 热力图"}</Button>}
        {view.canPass && <Button id="pass" size="md" className="qixi-rounded-action" onClick={actions.pass}>停着</Button>}
        {view.canResume && <Button id="resume" size="md" className="qixi-rounded-action" onClick={actions.resume}>恢复对弈</Button>}
        {view.canScore && <Button id="score" size="md" className="qixi-rounded-action" onClick={actions.score}>确认数子</Button>}
      </>)}
      {portal("glass-refresh-recent-records",
        <Button id="refresh-recent-records" size="md" className="qixi-rounded-action" aria-label="刷新最近棋谱"
          onClick={actions.refreshRecentRecords}>刷新</Button>
      )}
      {portal("recent-record-list", view.recentRecords.map(record =>
        <RecentRecord key={record.id} record={record} busy={view.recordLibraryBusy}
          onOpen={actions.openRecentRecord} onManage={openManage} />
      ))}
      {portal("glass-open-record-library",
        <Button id="open-record-library" size="md" className="qixi-rounded-action" aria-haspopup="dialog"
          onClick={event => actions.openRecordLibrary(event.currentTarget)}>查看全部棋谱</Button>
      )}
      <Setup draft={view.draft} trigger={view.setupTrigger} actions={actions} />
      <ModelDebug view={view} actions={actions} />
      <RecordLibrary key={view.recordLibraryInstance} view={view} actions={actions} onManage={openManage} />
      <RecordManageDialog manage={manage} onClose={() => setManage(null)} onRestoreFocus={restoreManageFocus} actions={actions} />
      <BranchDeletePrompt view={view} actions={actions} />
      {portal("glass-practice-actions", view.practice && <div className="practice-button-grid">
        <Button variant="filled" disabled={!view.practice.canStep} onClick={actions.practiceStep}>
          {view.practice.line === "reference" ? "下一步" : "看对手应手"}
        </Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "actual"} onClick={() => actions.practiceLine("actual")}>对照实战</Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "trial"} onClick={() => actions.practiceLine("trial")}>回到我的走法</Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "reference"} onClick={() => actions.practiceLine("reference")}>参考变化</Button>
        {view.canPass && <Button onClick={actions.pass}>停着</Button>}
        <Button onClick={actions.practiceReset}>再试一次</Button>
        <Button disabled={!view.practice.canSave} onClick={actions.practiceSave}>保存为分支</Button>
        <Button onClick={actions.practiceExit}>退出练习</Button>
      </div>)}
      <Notice notice={view.notice} actions={actions} />
    </>
  );
}


function ComponentTemplate() {
  const [active, setActive] = useState("play");
  const [choice, setChoice] = useState(chessTypes[0].value);
  const [open, setOpen] = useState(false);
  const [trigger, setTrigger] = useState(null);
  return (
    <>
      <h1>棋习界面模板</h1>
      <section className="template-panel" aria-labelledby="template-panel-title">
        <div className="glass-layer-host" aria-hidden="true" />
        <h2 id="template-panel-title">玻璃面板</h2>
        <div id="glass-side-tabs">
          <SegmentedControl aria-label="模板视图" size="lg" items={tools} value={active} onValueChange={setActive} />
        </div>
        <p aria-live="polite">{tools.find(item => item.value === active).label}</p>
        <div className="template-buttons">
          <Button size="md" variant="filled" onClick={event => {
            setTrigger(event.currentTarget);
            setOpen(true);
          }}>打开设置</Button>
          <Button size="md" onClick={() => setActive("play")}>回到教练提示</Button>
          <Button size="md" disabled>不可用操作</Button>
        </div>
      </section>
      <RevealModal
        trigger={trigger}
        title={<span className="glass-setup-heading">组件设置</span>}
        open={open}
        onOpenChange={setOpen}
        size="lg"
        closeButton={false}
        footer={<Button variant="filled" onClick={() => setOpen(false)}>完成</Button>}
      >
        <div className="glass-setup-fields">
          <SetupChoice id="template-game" label="棋种" items={chessTypes} value={choice} onValueChange={setChoice} wide />
        </div>
      </RevealModal>
    </>
  );
}

if (templateHost) {
  root.render(<ComponentTemplate />);
} else {
  window.qixiAnimateReveal = animateReveal;
  window.renderQixiGlass = (view, actions) => root.render(<DeskControls view={view} actions={actions} />);
}
