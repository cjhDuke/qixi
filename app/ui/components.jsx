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
const puzzleDifficulties = { beginner: "入门", intermediate: "进阶", advanced: "挑战" };
const puzzleStatuses = { unsolved: "未通过", attempted: "尝试中", solved: "已通过" };
const puzzleDifficultyOptions = Object.entries({ all: "全部难度", ...puzzleDifficulties }).map(([value, label]) => ({ value, label }));
const puzzleStatusOptions = [
  { value: "all", label: "全部状态" },
  { value: "unsolved", label: "未通过" },
  { value: "solved", label: "已通过" },
];
const puzzleGameChips = [
  { key: "gomoku_9", label: "9路五子棋" },
  { key: "gomoku_15", label: "15路五子棋" },
  { key: "go_9", label: "9路围棋" },
  { key: "go_19", label: "19路围棋" },
];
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
          {draft.type.startsWith("gomoku") && (
            <SetupChoice id="glass-forbidden" label="禁手规则" wide
              value={draft.forbidden || "off"}
              items={[
                { value: "off", label: "关闭" },
                { value: "black", label: "仅黑棋禁手（标准连珠）" },
                { value: "both", label: "双方禁手" },
              ]}
              onValueChange={forbidden => actions.changeSetting({ forbidden })} />
          )}
          <SetupChoice id="glass-opponent" label="陪练对手" wide value={draft.opponent}
            items={actions.opponents(draft.type).map(value => ({ value, label: value }))}
            onValueChange={opponent => actions.changeSetting({ opponent })} />
          <SetupChoice id="glass-undo-limit" label="悔棋设置" wide value={String(draft.undoLimit ?? 3)}
            items={[
              { value: "0", label: "不允许悔棋" },
              { value: "3", label: "允许（每局 3 次）" },
              { value: "5", label: "允许（每局 5 次）" },
            ]}
            onValueChange={value => actions.changeSetting({ undoLimit: Number(value) })} />
        </div>
      )}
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
      <Button disabled={view.recordLibraryBusy} onClick={actions.importSgf}>导入 SGF…</Button>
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

function PuzzleBank({ view, actions }) {
  const puzzles = view.puzzles || [];
  const filters = view.puzzleFilters || { game: "all", difficulty: "all", status: "all" };
  const summary = view.puzzleSummary || { total: 0, solved: 0, attempted: 0, customCount: 0, solveRate: 0, byGame: {} };
  const solved = summary.solved || 0;
  const total = summary.total || 0;
  const solveRate = summary.solveRate ?? (total > 0 ? Math.round((solved * 100) / total) : 0);
  const customCount = summary.customCount || 0;
  const byGame = summary.byGame || {};
  const filtered = puzzles.filter(item =>
    (filters.game === "all" || item.game === filters.game) &&
    (filters.difficulty === "all" || item.difficulty === filters.difficulty) &&
    (filters.status === "all" || (filters.status === "unsolved" ? item.status !== "solved" : item.status === filters.status))
  );
  return <RevealModal id="glass-puzzle-bank-dialog" open={view.puzzleBankOpen} trigger={view.puzzleBankTrigger}
    onOpenChange={actions.closePuzzleBank} title={<span className="glass-setup-heading">残局练习</span>}
    closeButton size="lg" className="qixi-record-library" footer={<>
      <Button disabled={view.puzzleBankBusy} onClick={actions.refreshPuzzles}>刷新</Button>
    </>}>
    <div className="record-library-content">
      <div className="modal-toolbar">
        <div className="modal-summary-bar">
          <span className="glass-chip modal-stat-chip">{`总题数 ${total}`}</span>
          <span className="glass-chip modal-stat-chip">{`已通关 ${solved}`}</span>
          <span className="glass-chip modal-stat-chip">{`通关率 ${solveRate}%`}</span>
        </div>
        <div className="modal-toolbar-actions">
          <Button size="sm" disabled={view.puzzleBankBusy} onClick={actions.importPuzzles}>导入题包</Button>
          <Button size="sm" disabled={view.puzzleBankBusy} onClick={actions.exportPuzzles}>导出题包</Button>
        </div>
      </div>
      <div className="modal-sub-stats">
        {puzzleGameChips.map(({ key, label }) => {
          const stat = byGame[key] || { total: 0, solved: 0 };
          return <span className="glass-chip modal-stat-chip" key={key}>{`${label} ${stat.solved || 0}/${stat.total || 0}`}</span>;
        })}
        {customCount > 0 && <span className="glass-chip modal-stat-chip">{`自定义 ${customCount}`}</span>}
      </div>
      {view.puzzleBankFeedback && <p className="recent-records-message modal-feedback" role="status">{view.puzzleBankFeedback}</p>}
      <div className="record-library-filters">
        <SetupChoice id="puzzle-game-filter" label="棋种" items={recordGameOptions}
          value={filters.game} onValueChange={value => actions.changePuzzleFilter("game", value)} />
        <SetupChoice id="puzzle-difficulty-filter" label="难度" items={puzzleDifficultyOptions}
          value={filters.difficulty} onValueChange={value => actions.changePuzzleFilter("difficulty", value)} />
        <SetupChoice id="puzzle-status-filter" label="进度" items={puzzleStatusOptions}
          value={filters.status} onValueChange={value => actions.changePuzzleFilter("status", value)} />
      </div>
      {view.puzzleBankBusy && <p className="recent-records-message" role="status">正在读取残局题库…</p>}
      {view.puzzleBankError && <p className="recent-records-message recent-records-error" role="alert">{view.puzzleBankError}</p>}
      {!view.puzzleBankBusy && puzzles.length === 0 && !view.puzzleBankError && <p className="recent-records-empty">暂无残局题目。</p>}
      {!view.puzzleBankBusy && puzzles.length > 0 && filtered.length === 0 && <p className="recent-records-empty">没有符合筛选条件的残局。</p>}
      <ul className="record-library-list">{filtered.map(item => {
        const title = `${item.title} · ${item.game === "go" ? "围棋" : "五子棋"} ${item.size}路`;
        const diffLabel = puzzleDifficulties[item.difficulty] || item.difficulty;
        const statusLabel = puzzleStatuses[item.status] || item.status;
        const meta = `${item.category} · ${diffLabel} · ${statusLabel}`;
        const isCustom = item.builtin === false;
        return <li className="recent-record-row record-library-row" key={item.id} data-puzzle-id={item.id}><div className="recent-record-details"><div className="modal-card-title-row"><strong>{title}</strong>{isCustom && <span className="glass-chip modal-inline-tag">自定义</span>}</div><span>{meta}</span></div><div className="record-library-row-actions">
          <Button variant="filled" size="sm" disabled={view.puzzleBankBusy} onClick={() => actions.startPuzzle(item.id)}>{item.status === "solved" ? "再练一次" : "开始练习"}</Button>
          {isCustom && <Button size="sm" disabled={view.puzzleBankBusy} onClick={() => actions.deleteCustomPuzzle(item.id)}>删除</Button>}
        </div></li>;
      })}</ul>
    </div>
  </RevealModal>;
}

function MistakeBook({ view, actions }) {
  const mistakes = view.mistakes || [];
  const filters = view.mistakeFilters || { game: "all", status: "all" };
  const summary = view.mistakeSummary || { total: 0, unmastered: 0, reviewing: 0, mastered: 0, autoCollect: true, puzzleCount: 0, masteryRate: 0 };
  const autoCollect = summary.autoCollect;
  const total = summary.total || 0;
  const mastered = summary.mastered || 0;
  const pendingReview = (summary.unmastered || 0) + (summary.reviewing || 0);
  const masteryRate = summary.masteryRate ?? (total > 0 ? Math.round((mastered * 100) / total) : 0);
  const puzzleCount = summary.puzzleCount || 0;
  const filtered = mistakes.filter(item =>
    (filters.game === "all" || item.game === filters.game) &&
    (filters.status === "all" || item.status === filters.status)
  );
  return <RevealModal id="glass-mistake-book-dialog" open={view.mistakeBookOpen} trigger={view.mistakeBookTrigger}
    onOpenChange={actions.closeMistakeBook} title={<span className="glass-setup-heading">错题本</span>}
    closeButton size="lg" className="qixi-record-library" footer={<>
      <Button variant={autoCollect ? "filled" : "default"} disabled={view.mistakeBookBusy} aria-pressed={autoCollect} onClick={() => actions.setAutoCollectMistakes(!autoCollect)}>{autoCollect ? "自动收录：开" : "自动收录：关"}</Button>
      <Button disabled={view.mistakeBookBusy} onClick={actions.refreshMistakes}>刷新</Button>
    </>}>
    <div className="record-library-content">
      <div className="modal-summary-bar">
        <span className="glass-chip modal-stat-chip">{`总错题 ${total}`}</span>
        <span className="glass-chip modal-stat-chip">{`待复习 ${pendingReview}`}</span>
        <span className="glass-chip modal-stat-chip">{`已掌握 ${mastered}`}</span>
        <span className="glass-chip modal-stat-chip">{`掌握率 ${masteryRate}%`}</span>
        {puzzleCount > 0 && <span className="glass-chip modal-stat-chip">{`残局错题 ${puzzleCount}`}</span>}
      </div>
      <div className="record-library-filters">
        <SetupChoice id="mistake-game-filter" label="棋种" items={recordGameOptions}
          value={filters.game} onValueChange={value => actions.changeMistakeFilter("game", value)} />
        <SetupChoice id="mistake-status-filter" label="状态" items={[
          { value: "all", label: "全部状态" },
          { value: "unmastered", label: "未掌握" },
          { value: "reviewing", label: "复习中" },
          { value: "mastered", label: "已掌握" },
        ]} value={filters.status} onValueChange={value => actions.changeMistakeFilter("status", value)} />
      </div>
      {view.mistakeBookBusy && <p className="recent-records-message" role="status">正在读取错题本…</p>}
      {view.mistakeBookError && <p className="recent-records-message recent-records-error" role="alert">{view.mistakeBookError}</p>}
      {!view.mistakeBookBusy && mistakes.length === 0 && !view.mistakeBookError && <p className="recent-records-empty">暂无错题。</p>}
      {!view.mistakeBookBusy && mistakes.length > 0 && filtered.length === 0 && <p className="recent-records-empty">没有符合筛选条件的错题。</p>}
      <ul className="record-library-list">{filtered.map(item => {
        const isPuzzle = item.kind === "puzzle";
        const gameLabel = `${item.game === "go" ? "围棋" : "五子棋"} ${item.size}路`;
        const title = isPuzzle
          ? (item.sourceTitle ? `${item.sourceTitle} · ${gameLabel}` : `残局练习 · ${gameLabel}`)
          : ((item.sourceTitle || ((item.game === "go" ? "围棋" : "五子棋") + " · " + item.size + "路")) + ` · 第 ${item.ply + 1} 手`);
        const sourceText = isPuzzle
          ? (item.source === "auto" ? "残局 · 自动" : "残局 · 手动")
          : (item.source === "auto" ? "自动收录" : "手动收录");
        const statusText = item.status === "unmastered" ? "未掌握" : item.status === "reviewing" ? `复习中 (${item.streak}/2)` : "已掌握";
        const meta = sourceText + " · " + statusText + (item.updatedAt ? " · " + new Date(item.updatedAt).toLocaleString("zh-CN") : "");
        return <li className="recent-record-row record-library-row" key={item.id} data-mistake-id={item.id}><div className="recent-record-details"><strong>{title}</strong><span>{meta}</span></div><div className="record-library-row-actions">
          <Button variant="filled" size="sm" disabled={view.mistakeBookBusy} onClick={() => actions.startMistake(item.id)}>开始重做</Button>
          {item.status !== "unmastered" && <Button size="sm" disabled={view.mistakeBookBusy} onClick={() => actions.resetMistake(item.id)}>重置</Button>}
          <Button size="sm" disabled={view.mistakeBookBusy} onClick={() => actions.deleteMistake(item.id)}>删除</Button>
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
  const [muted, setMuted] = useState(window.QixiSound ? window.QixiSound.isMuted() : false);

  useEffect(() => {
    const handleMuteChange = e => setMuted(e.detail.muted);
    window.addEventListener("qixisoundmutechange", handleMuteChange);
    return () => window.removeEventListener("qixisoundmutechange", handleMuteChange);
  }, []);

  const toggleSound = () => {
    if (window.QixiSound) {
      const nextMuted = window.QixiSound.toggleMuted();
      setMuted(nextMuted);
    }
  };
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
      {portal("glass-sound-toggle",
        <Button size="sm" className="qixi-compact-action" aria-pressed={muted} onClick={toggleSound}>
          {muted ? "音效: 已静音" : "音效: 开启"}
        </Button>
      )}
      {portal("glass-theme-toggle",
        <SetupChoice
          id="glass-board-style"
          label="棋盘样式"
          items={(view.boardStyles || []).map(item => ({ value: item.key, label: item.label }))}
          value={view.boardStyle || "kaya"}
          onValueChange={actions.setBoardStyle}
        />
      )}
      {portal("glass-nav",
        <>
          <SegmentedControl aria-label="主导航" size="lg" items={navItems} value={view.route === "report" ? "report" : "play"}
            onValueChange={value => value === "report"
              ? actions.report(portalButton("glass-nav", 1))
              : actions.play(portalButton("glass-nav", 0))} />
          <Button size="lg" className="nav-mistake-btn" onClick={event => actions.openPuzzleBank(event.currentTarget)}>残局练习</Button>
          {(() => {
            const mistakeCount = view.mistakeSummary?.unmastered || 0;
            const mistakeLabel = mistakeCount > 0 ? `错题本 · ${mistakeCount}` : "错题本";
            return <Button size="lg" className="nav-mistake-btn" onClick={event => actions.openMistakeBook(event.currentTarget)}>{mistakeLabel}</Button>;
          })()}
        </>
      )}
      {portal("glass-main-actions",
        <>
          <Button size="lg" icon={<Icon name="folder" />} onClick={event => actions.openRecordLibrary(event.currentTarget)}>打开棋谱</Button>
          {view.continueRecordId && <Button size="lg" onClick={() => actions.openRecentRecord(view.continueRecordId)}>继续上局</Button>}
          <Button size="lg" variant="filled" icon={<Icon name="plus" />}
            onClick={event => actions.openSetup(event.currentTarget)}>新开一局</Button>
        </>
      )}
      {portal("glass-side-tabs", view.practice ? null :
        <SegmentedControl aria-label="对局工具" size="lg" items={tools} value={reviewing ? "review" : "play"}
          onValueChange={value => value === "review"
            ? actions.review(portalButton("glass-side-tabs", 1))
            : actions.play(portalButton("glass-side-tabs", 0))} />
      )}
      {portal("glass-first", view.practice ? null :
        <Button size="sm" className="qixi-compact-action" disabled={!view.canPrevious} onClick={actions.first}>开局</Button>
      )}
      {portal("glass-previous", view.practice ? null :
        <Button size="sm" className="qixi-compact-action" disabled={!view.canPrevious} onClick={actions.previous}>上一手</Button>
      )}
      {portal("glass-next", view.practice ? null :
        <Button size="sm" className="qixi-compact-action" disabled={!view.canNext} onClick={actions.next}>下一手</Button>
      )}
      {portal("glass-last", view.practice ? null :
        <Button size="sm" className="qixi-compact-action" disabled={!view.canNext} onClick={actions.last}>末手</Button>
      )}
      {portal("glass-hint",
        <Button size="md" disabled={view.hintDisabled} onClick={actions.hint}>{view.hintLabel}</Button>
      )}
      {portal("glass-analyze",
        <Button id="analyze" size="sm" className="qixi-compact-action" disabled={!view.canAnalyze}
          onClick={actions.analyze}>分析关键手</Button>
      )}
      {portal("glass-collect-current",
        <Button size="sm" className="qixi-compact-action" disabled={!view.canCollectCurrent} onClick={actions.addCurrentMistake}>收录当前手</Button>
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
        {view.undoLimit > 0 && <Button id="undo-move" size="md" className="qixi-rounded-action" disabled={!view.canUndo} onClick={actions.undo}>悔棋（剩 {view.undoRemaining} 次）</Button>}
        {view.hasMoves && <Button id="toggle-move-numbers" size="md" className="qixi-rounded-action" aria-pressed={view.showMoveNumbers} onClick={actions.toggleMoveNumbers}>{view.showMoveNumbers ? "隐藏手数" : "显示手数"}</Button>}
        {view.hasCandidates && <Button id="toggle-heatmap" size="md" className="qixi-rounded-action" aria-pressed={view.showHeatmap} onClick={actions.toggleHeatmap}>{view.showHeatmap ? "隐藏热力图" : "AI 热力图"}</Button>}
        {view.canExportSgf && <Button id="export-sgf" size="md" className="qixi-rounded-action" onClick={actions.exportSgf}>导出 SGF</Button>}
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
      <RecordLibrary key={view.recordLibraryInstance} view={view} actions={actions} onManage={openManage} />
      <PuzzleBank key={view.puzzleBankInstance} view={view} actions={actions} />
      <MistakeBook key={view.mistakeBookInstance} view={view} actions={actions} />
      <RecordManageDialog manage={manage} onClose={() => setManage(null)} onRestoreFocus={restoreManageFocus} actions={actions} />
      <BranchDeletePrompt view={view} actions={actions} />
      {portal("glass-practice-actions", view.practice && (view.practice.kind === "puzzle" ? (() => {
        const p = view.practice;
        const isSolutionStep = Boolean(p.puzzleSolutionMode && p.canStep);
        const isSolvedNextPrimary = Boolean(!isSolutionStep && p.puzzleStatus === "solved" && p.puzzleNextId);
        const isFailedReply = Boolean(!isSolutionStep && !isSolvedNextPrimary && p.puzzleStatus === "failed" && p.canStep);
        const inMistakes = Boolean(p.puzzleInMistakes || p.canCollectPuzzle === false);
        return <div className="practice-button-grid">
          {isSolutionStep && <Button variant="filled" onClick={actions.practiceStep}>下一步</Button>}
          {isSolvedNextPrimary && <Button variant="filled" onClick={actions.puzzleNext}>下一题</Button>}
          {isFailedReply && <Button variant="filled" onClick={actions.practiceStep}>看对手应手</Button>}
          {p.puzzleStatus !== "solved" && !p.puzzleSolutionMode && (
            <Button disabled={p.puzzleHintShown} onClick={actions.puzzleHint}>{p.puzzleHintShown ? "已显示提示" : "提示"}</Button>
          )}
          {!p.puzzleSolutionMode && <Button onClick={actions.puzzleSolution}>看正解</Button>}
          <Button onClick={actions.practiceReset}>再试一次</Button>
          <Button disabled={inMistakes} onClick={actions.addPuzzleMistake}>{inMistakes ? "已在错题本" : "加入错题本"}</Button>
          {p.puzzleNextId && !isSolvedNextPrimary && <Button onClick={actions.puzzleNext}>下一题</Button>}
          <Button onClick={actions.practiceExit}>退出练习</Button>
        </div>;
      })() : <div className="practice-button-grid">
        <Button variant="filled" disabled={!view.practice.canStep} onClick={actions.practiceStep}>
          {view.practice.line === "reference" ? "下一步" : "看对手应手"}
        </Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "actual"} onClick={() => actions.practiceLine("actual")}>对照实战</Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "trial"} onClick={() => actions.practiceLine("trial")}>回到我的走法</Button>
        <Button disabled={!view.practice.canCompare || view.practice.line === "reference"} onClick={() => actions.practiceLine("reference")}>参考变化</Button>
        {view.canPass && <Button onClick={actions.pass}>停着</Button>}
        <Button onClick={actions.practiceReset}>再试一次</Button>
        {view.practice.kind !== "mistake" && <Button disabled={!view.practice.canSave} onClick={actions.practiceSave}>保存为分支</Button>}
        <Button onClick={actions.practiceExit}>退出练习</Button>
      </div>))}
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
