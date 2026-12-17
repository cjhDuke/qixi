import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal } from "react-dom";
import { Button, Checkbox, Combobox, Dialog, Input, Menu, Modal, Progress, SegmentedControl, Slider, Spinner, Switch } from "glisse";
import { animateReveal } from "./reveal.js";

const navItems = [
  { value: "play", label: "对局室" },
  { value: "training", label: "训练室" },
  { value: "report", label: "训练报告" },
];
const tools = [
  { value: "play", label: "对局模式" },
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
const puzzleDifficulties = { beginner: "入门", intermediate: "进阶", advanced: "挑战", unrated: "未标级" };
const puzzleStatuses = { unsolved: "未通过", attempted: "尝试中", solved: "已通过" };
const puzzleDifficultyOptions = Object.entries({ all: "全部难度", ...puzzleDifficulties }).map(([value, label]) => ({ value, label }));
function rankOrder(rank) {
  const number = Number.parseInt(rank, 10);
  return (rank.includes("K") ? -number : number) + (rank.endsWith("+") ? 0.5 : 0);
}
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
const firstRunHost = document.getElementById("first-run-root");
const templateHost = document.getElementById("component-template");
const rootHost = firstRunHost || templateHost || document.getElementById("glisse-root");
const root = rootHost ? createRoot(rootHost) : null;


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

function SetupChoice({ id, label, items, value, onValueChange, wide = false, disabled = false, inline = false, ariaLabel }) {
  const field = useRef(null);
  const labelId = label ? id + "-label" : undefined;
  const selected = items.find(item => item.value === value) || items[0];

  useLayoutEffect(() => {
    const input = field.current?.querySelector("input");
    if (!input) return;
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
    if (disabled || event.currentTarget.getAttribute("aria-expanded") !== "true") return;
    event.preventDefault();
    field.current.querySelector(".lg-combobox-toggle")?.click();
  }

  function openWithKeyboard(event) {
    if (disabled || (event.key !== "Enter" && event.key !== " ") ||
        event.currentTarget.getAttribute("aria-expanded") === "true") return;
    event.preventDefault();
    event.currentTarget.click();
  }

  const cls = inline ? "setup-field setup-inline" : wide ? "setup-field setup-wide" : "setup-field";
  return (
    <div ref={field} className={cls}>
      {label && <label id={labelId} htmlFor={id}>{label}</label>}
      <Combobox
        id={id}
        size={inline ? "sm" : undefined}
        className={inline ? "setup-dropdown setup-dropdown-inline" : "setup-dropdown"}
        aria-labelledby={labelId}
        aria-label={!label ? (ariaLabel || id) : undefined}
        aria-autocomplete="none"
        items={items}
        value={selected ? selected.value : value}
        inputValue={selected?.label || ""}
        disabled={disabled}
        readOnly
        inputMode="none"
        onClick={closeWithInput}
        onKeyDown={openWithKeyboard}
        onValueChange={next => { if (next !== null && !disabled) onValueChange(next); }}
      />
    </div>
  );
}

const NATIVE_SELECT_IDS = [
  "training-seed",
  "variation-count",
  "run-report-select",
  "run-report-round",
  "ranking-filter",
  "experiment-filter",
  "checkpoint-eval-run",
];

function NativeSelectProxy({ element }) {
  const read = () => ({
    items: Array.from(element.options).map(opt => ({ value: opt.value, label: opt.textContent || opt.label || opt.value })),
    value: element.value,
    disabled: element.disabled,
    ariaLabel: element.getAttribute("aria-label") || element.closest("label")?.textContent?.trim() || element.id,
  });
  const [snap, setSnap] = useState(read);

  useEffect(() => {
    const sync = () => setSnap(prev => {
      const next = read();
      if (
        prev.value === next.value &&
        prev.disabled === next.disabled &&
        prev.items.length === next.items.length &&
        prev.items.every((item, i) => item.value === next.items[i].value && item.label === next.items[i].label)
      ) return prev;
      return next;
    });
    const observer = new MutationObserver(sync);
    observer.observe(element, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled", "aria-label"] });
    element.addEventListener("change", sync);
    const valDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
    const disDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "disabled");
    const idxDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
    if (valDesc?.set) {
      Object.defineProperty(element, "value", {
        configurable: true,
        get() { return valDesc.get.call(this); },
        set(v) { valDesc.set.call(this, v); sync(); },
      });
    }
    if (disDesc?.set) {
      Object.defineProperty(element, "disabled", {
        configurable: true,
        get() { return disDesc.get.call(this); },
        set(v) { disDesc.set.call(this, v); sync(); },
      });
    }
    if (idxDesc?.set) {
      Object.defineProperty(element, "selectedIndex", {
        configurable: true,
        get() { return idxDesc.get.call(this); },
        set(v) { idxDesc.set.call(this, v); sync(); },
      });
    }
    sync();
    return () => {
      observer.disconnect();
      element.removeEventListener("change", sync);
      delete element.value;
      delete element.disabled;
      delete element.selectedIndex;
    };
  }, [element]);

  const onValueChange = next => {
    if (element.value === next) return;
    element.value = next;
    element.dispatchEvent(new Event("change", { bubbles: true }));
  };

  return (
    <SetupChoice
      id={`glisse-proxy-${element.id}`}
      inline
      ariaLabel={snap.ariaLabel}
      items={snap.items.length ? snap.items : [{ value: "", label: "—" }]}
      value={snap.value}
      disabled={snap.disabled}
      onValueChange={onValueChange}
    />
  );
}

function NativeCheckboxProxy({ element }) {
  const read = () => ({
    checked: element.checked,
    disabled: element.disabled,
    ariaLabel: element.getAttribute("aria-label") || element.closest("label")?.textContent?.trim() || element.name || element.id || "勾选",
  });
  const [snap, setSnap] = useState(read);

  useEffect(() => {
    const sync = () => setSnap(prev => {
      const next = read();
      if (prev.checked === next.checked && prev.disabled === next.disabled) return prev;
      return next;
    });
    const observer = new MutationObserver(sync);
    observer.observe(element, { attributes: true, attributeFilter: ["disabled", "checked", "aria-label"] });
    element.addEventListener("change", sync);
    element.addEventListener("input", sync);
    const chkDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "checked");
    const disDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "disabled");
    if (chkDesc?.set) {
      Object.defineProperty(element, "checked", {
        configurable: true,
        get() { return chkDesc.get.call(this); },
        set(v) { chkDesc.set.call(this, v); sync(); },
      });
    }
    if (disDesc?.set) {
      Object.defineProperty(element, "disabled", {
        configurable: true,
        get() { return disDesc.get.call(this); },
        set(v) { disDesc.set.call(this, v); sync(); },
      });
    }
    sync();
    return () => {
      observer.disconnect();
      element.removeEventListener("change", sync);
      element.removeEventListener("input", sync);
      delete element.checked;
      delete element.disabled;
    };
  }, [element]);

  const onCheckedChange = next => {
    if (element.disabled) return;
    element.checked = Boolean(next);
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  };

  return (
    <Checkbox
      aria-label={snap.ariaLabel}
      checked={snap.checked}
      disabled={snap.disabled}
      onCheckedChange={onCheckedChange}
    />
  );
}

function NativeGlisseBridge() {
  const [mounts, setMounts] = useState([]);

  useLayoutEffect(() => {
    const created = [];
    for (const id of NATIVE_SELECT_IDS) {
      const el = document.getElementById(id);
      if (!el || el.tagName !== "SELECT") continue;
      el.classList.add("qixi-glisse-hidden");
      let host = el.nextElementSibling;
      if (!host || !host.classList.contains("qixi-native-select-host")) {
        host = document.createElement("span");
        host.className = "qixi-native-select-host";
        host.dataset.for = id;
        el.insertAdjacentElement("afterend", host);
      }
      created.push({ kind: "select", key: `select-${id}`, element: el, host });
    }
    const checkboxNodes = [
      document.getElementById("training-simulation"),
      ...document.querySelectorAll('#compute-form input[type="checkbox"]'),
    ].filter(Boolean);
    checkboxNodes.forEach((el, index) => {
      el.classList.add("qixi-glisse-hidden");
      const label = el.closest("label");
      if (label) label.classList.add("qixi-glisse-check-label");
      let host = el.nextElementSibling;
      if (!host || !host.classList.contains("qixi-native-checkbox-host")) {
        host = document.createElement("span");
        host.className = "qixi-native-checkbox-host";
        el.insertAdjacentElement("afterend", host);
      }
      created.push({ kind: "checkbox", key: `check-${el.id || el.name || index}`, element: el, host });
    });
    setMounts(created);
  }, []);

  return <>
    {mounts.map(item => createPortal(
      item.kind === "select"
        ? <NativeSelectProxy element={item.element} />
        : <NativeCheckboxProxy element={item.element} />,
      item.host,
      item.key,
    ))}
  </>;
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
            items={actions.opponents(draft.type).map(value => ({
              value, label: actions.opponentLabel(draft.type, value),
            }))}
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
      <Input type="number" aria-label={label} min={min} max={max} step={step} value={values[game][key]}
        onValueChange={next => change(game, key, next)} />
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
          setAnalysis({ ...view.modelDebug.analysisDefaults });
          setError("");
        }}>恢复默认</Button>
        <Button disabled={view.pending} onClick={actions.closeModelDebug}>取消</Button>
        <Button disabled={view.pending} variant="filled" onClick={apply}>应用</Button>
      </>}>
      {values && weights && analysis && <div className="model-debug-content">
        <p>所选权重用于当前棋种的 AI 对弈、提示和复盘；切换不会重开棋局。</p>
        <fieldset><legend>围棋 · KataGo</legend><div className="model-debug-fields">
          <SetupChoice id="debug-go-weight" label="围棋权重" wide value={weights.go}
            items={view.modelDebug.weightOptions.go.map(value => ({ value, label: view.modelDebug.weightLabels.go[value] }))}
            onValueChange={value => setWeights(current => ({ ...current, go: value }))} />
          <div className="model-analysis-toggle">
            <Switch aria-label="启用围棋 AI 对弈和分析" checked={analysis.go} disabled={view.pending}
              onCheckedChange={checked => setAnalysis(current => ({ ...current, go: checked }))} />
            <span>启用 AI 对弈和分析</span>
          </div>
          {field("go", "visits", "访问次数上限（至少 2 次）", 2, 100000, 1)}
          {field("go", "maxTime", "思考时间上限（秒）", 0, 600, "any")}
          {field("go", "policyTemperature", "搜索宽度（0 为引擎默认）", 0, 5, "any")}
          <Button size="md" disabled={view.pending || view.modelDebugBusy} onClick={() => actions.importModelWeight("go")}>添加围棋权重…</Button>
        </div></fieldset>
        <fieldset><legend>五子棋</legend><div className="model-debug-fields">
          <SetupChoice id="debug-gomoku-weight" label="五子棋权重" wide value={weights.gomoku}
            items={view.modelDebug.weightOptions.gomoku.map(value => ({ value, label: view.modelDebug.weightLabels.gomoku[value] }))}
            onValueChange={value => setWeights(current => ({ ...current, gomoku: value }))} />
          <div className="model-analysis-toggle">
            <Switch aria-label="启用五子棋 AI 对弈和分析" checked={analysis.gomoku} disabled={view.pending}
              onCheckedChange={checked => setAnalysis(current => ({ ...current, gomoku: checked }))} />
            <span>启用 AI 对弈和分析</span>
          </div>
          {field("gomoku", "visits", "访问次数上限", 1, 100000, 1)}
          {field("gomoku", "maxTime", "思考时间上限（秒）", 0, 600, "any")}
          {field("gomoku", "exploration", "探索系数（默认 1.5）", 0.1, 5, "any")}
          <Button size="md" disabled={view.pending || view.modelDebugBusy} onClick={() => actions.importModelWeight("gomoku")}>添加五子棋权重…</Button>
        </div></fieldset>
        {view.modelDebug.importMessage && <p role="status">{view.modelDebug.importMessage}</p>}
        <p>对弈和分析共用所选权重；关闭会停止当前 AI 任务和自动应手，保留棋局。五子棋仍可查看不依赖模型的战术提示。</p>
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
      <Button disabled={view.recordLibraryBusy} onClick={actions.openExternalRecord}>打开外部棋谱…</Button>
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
        return <li className="recent-record-row record-library-row" key={record.id} data-record-id={record.id}><div className="recent-record-details"><strong>{label}</strong><span>{record.title ? `${gameMeta} · ` : ""}{meta}</span>
          {record.availability !== "ready" && <span className="glass-chip">{record.availability === "legacy" ? "旧版权重" : "原引擎或权重不可用"}</span>}
        </div><div className="record-library-row-actions"><Button disabled={view.recordLibraryBusy} onClick={() => actions.openRecentRecord(record.id)}>打开</Button>
          <RecordActions label={`棋谱“${label}”的更多操作`} busy={view.recordLibraryBusy} items={[
            { label: "重命名", onSelect: () => onManage("rename", record, "library") },
            { label: "删除对局", destructive: true, onSelect: () => onManage("delete", record, "library") },
          ]} />
        </div></li>;
      })}</ul>
    </div>
  </RevealModal>;
}

const contributionStatuses = {
  live: "对弈中", uploaded: "已上传", finished: "已结束，未确认上传", ended: "会话已结束",
};

function ContributionWinrate({ points, active }) {
  if (points.length < 2) return null;
  const first = points[0][0], last = points.at(-1)[0];
  const plot = points.map(([ply, rate]) => [8 + (ply - first) * 224 / Math.max(1, last - first), 6 + (1 - rate) * 68].join(",")).join(" ");
  return <figure className="cloud-winrate">
    <figcaption>黑方估计胜率 · 落子前</figcaption>
    <svg viewBox="0 0 240 80" role="img" aria-label={"第 " + first + " 到 " + last + " 手的黑方估计胜率，虚线为 50%"}>
      <line x1="8" y1="40" x2="232" y2="40" />
      <polyline points={plot} />
      {points.some(([ply]) => ply === active) && <circle
        cx={8 + (active - first) * 224 / Math.max(1, last - first)}
        cy={6 + (1 - points.find(([ply]) => ply === active)[1]) * 68} r="3.5" />}
    </svg>
    <div className="cloud-chart-axis"><span>第 {first} 手</span><span>第 {last} 手</span></div>
  </figure>;
}

function ContributionBoard({ games }) {
  const [selectedId, select] = useState("");
  const game = games.find(entry => entry.id === selectedId) || games[0];
  const currentId = game?.id ?? "";
  useEffect(() => { if (currentId !== selectedId) select(currentId); }, [currentId, selectedId]);
  if (!game) {
    return <p className="cloud-empty">等 KataGo 开始落子后，这里会显示实际局面。连接、下载模型或显卡自检时还没有棋盘。</p>;
  }
  return <>
    <div className="cloud-game-picker">
      <SetupChoice
        id="cloud-game-select"
        label="选择对局"
        items={games.map(entry => ({
          value: entry.id,
          label: `${entry.width}×${entry.height} · ${entry.id.slice(-8)} · ${contributionStatuses[entry.status]}`,
        }))}
        value={game.id}
        onValueChange={value => select(value)}
      />
    </div>
    <ContributionPosition key={game.id} game={game} />
  </>;
}

function contributionPoint(point, width, height) {
  return point === null ? "停着" : "ABCDEFGHJKLMNOPQRSTUVWXYZ"[point % width] + (height - Math.floor(point / width));
}

function rewindContribution(board, opening, move) {
  if (move.last !== null) board[move.last] = 0;
  for (const [point, side, initial] of move.removed) {
    // A suicide may remove the stone just placed as well as connected stones.
    if (point === move.last) continue;
    board[point] = side;
    if (initial) opening.add(point);
  }
}

function ContributionPosition({ game: live }) {
  const [pinned, pin] = useState(null);
  const [before, setBefore] = useState(false);
  const history = live.replay || [];
  const first = history[0]?.moveNumber ?? live.moveNumber;
  const selected = pinned === null ? live.moveNumber : Math.max(first, Math.min(pinned, live.moveNumber));
  const frame = history.find(move => move.moveNumber === selected);
  const board = [...live.board], opening = new Set(live.openingPoints);
  for (const move of [...history].reverse()) {
    if (move.moveNumber <= selected) break;
    rewindContribution(board, opening, move);
  }
  const game = {
    ...live, ...frame, board, movesSinceStart: selected - live.initialTurnNumber,
    blackStones: board.filter(side => side === 1).length, whiteStones: board.filter(side => side === -1).length,
  };
  const showBefore = before && Boolean(frame);
  let display = board;
  if (showBefore) {
    display = [...board];
    rewindContribution(display, opening, frame);
  }
  const candidates = frame?.candidates || [];
  const gap = 20, margin = 20, radius = 8.8;
  const edgeX = (game.width - 1) * gap + margin;
  const edgeY = (game.height - 1) * gap + margin;
  const lastPoint = contributionPoint(game.last, game.width, game.height);
  const stats = [
    ["黑方估计胜率", typeof game.blackWinrate === "number" ? (game.blackWinrate * 100).toFixed(1) + "%" : "—"],
    ["黑方预计领先", typeof game.blackLead === "number" ? (game.blackLead > 0 ? "+" : "") + game.blackLead.toFixed(1) + " 目" : "—"],
    ["本手根节点访问", game.visits?.toLocaleString() ?? "—"],
    ["落子后盘上棋子", "黑 " + game.blackStones + " · 白 " + game.whiteStones],
    ["累计提子（落子后）", "黑 " + game.blackCaptures + " · 白 " + game.whiteCaptures],
    ["累计停着（落子后）", game.passes],
  ];
  if (game.trainingRows != null) stats.push(["已上传训练样本", game.trainingRows.toLocaleString()]);
  return <>
    <div className="cloud-replay">
      <Button size="md" disabled={selected === first} onClick={() => pin(selected - 1)}>上一手</Button>
      <div className="cloud-replay-slider">
        <span>第 {selected} 手</span>
        <Slider aria-label="回看贡献棋谱手数" min={first} max={Math.max(first, live.moveNumber)} value={selected}
          disabled={first === live.moveNumber} onValueChange={value => pin(Math.round(value))} />
      </div>
      <Button size="md" disabled={selected === live.moveNumber} onClick={() => pin(selected + 1)}>下一手</Button>
      <Button size="md" disabled={pinned === null} onClick={() => pin(null)}>跟随最新</Button>
      {frame && <Button size="md" aria-pressed={showBefore} onClick={() => setBefore(!showBefore)}>
        {showBefore ? "看落子后" : "看落子前"}
      </Button>}
    </div>
    {pinned !== null && pinned < first && <p className="cloud-note">已到保留范围的最早一手。仅保留最近连续 16 手。</p>}
    <div className="cloud-dashboard">
      <div className="cloud-board-panel">
        <div className="cloud-badges">
          <strong>第 {game.moveNumber} 手 · {showBefore ? "落子前" : "落子后"} · {contributionStatuses[game.status]}</strong>
          <span>{game.taskKind === "rating" ? "评级对局 · " : game.taskKind === "training" ? "训练对局 · " : ""}
            {game.lastColor === 1 ? "黑" : "白"}方{game.last === null ? "停着" : "落子 " + lastPoint}</span>
        </div>
        <svg className="cloud-board" viewBox={["0", "0", edgeX + margin, edgeY + margin].join(" ")}
          role="img" aria-label={"第 " + game.moveNumber + " 手" + (showBefore ? "落子前" : "落子后") + "围棋局面"}>
          <g className="cloud-grid-lines">
            {Array.from({ length: game.width }, (_, i) => <line key={i} x1={margin + gap * i} x2={margin + gap * i} y1={margin} y2={edgeY} />)}
            {Array.from({ length: game.height }, (_, i) => <line key={i} x1={margin} x2={edgeX} y1={margin + gap * i} y2={margin + gap * i} />)}
          </g>
          {display.map((color, p) => {
            if (!color) return null;
            const x = margin + gap * (p % game.width), y = margin + gap * Math.floor(p / game.width);
            return <g key={p}>
              <circle cx={x} cy={y} r={radius} className={color === 1 ? "cloud-stone black" : "cloud-stone white"} />
              {opening.has(p) && <circle cx={x} cy={y} r={4} className={"cloud-opening " + (color === 1 ? "white" : "black")} />}
              {!showBefore && game.last === p && <circle cx={x} cy={y} r={2.5} className={color === 1 ? "cloud-last white" : "cloud-last black"} />}
            </g>;
          })}
          {showBefore && candidates.map(([point], index) => {
            if (point === null || display[point]) return null;
            const x = margin + gap * (point % game.width), y = margin + gap * Math.floor(point / game.width);
            return <g className={"cloud-candidate-point" + (point === game.last ? " picked" : "")} key={point}>
              <circle cx={x} cy={y} r={6.5} /><text x={x} y={y}>{index + 1}</text>
            </g>;
          })}
        </svg>
        {(game.setupStones > 0 || game.initialTurnNumber > 0) &&
          <p className="cloud-note">
            初始布局 {game.setupStones} 子{opening.size > 0 && "（空心圈标记）"}，接续起点第 {game.initialTurnNumber} 手，之后已走 {game.movesSinceStart} 手。
          </p>}
      </div>
      <aside className="cloud-game-stats" aria-label="单局数据">
        <h3>单局数据</h3>
        <dl className="cloud-stat-grid">
          {stats.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>
        <p className="cloud-note">胜率和目差是本手落子前的估计，不是终局结果。</p>
        <ContributionWinrate points={game.winrates || []} active={selected} />
        <ContributionCandidates game={game} candidates={candidates} />
      </aside>
    </div>
  </>;
}

function ContributionCandidates({ game, candidates }) {
  const maxVisits = Math.max(1, ...candidates.map(([, , visits]) => visits));
  return <div className="cloud-search">
    <h3>第 {game.moveNumber} 手的搜索快照</h3>
    {candidates.length ? <>
      <div className="cloud-search-legend"><span>策略先验</span><span>搜索访问</span></div>
      <ol>
        {candidates.map(([point, prior, visits]) => <li key={point ?? "pass"} className={point === game.last ? "picked" : undefined}><div className="cloud-search-row">
          <strong>{contributionPoint(point, game.width, game.height)}{point === game.last && <small>实走</small>}</strong>
          <div aria-label={"策略先验 " + (prior * 100).toFixed(1) + "%"}>
            <span>{(prior * 100).toFixed(1)}%</span><div className="cloud-bar"><i style={{ width: (100 * prior) + "%" }} /></div>
          </div>
          <div aria-label={"搜索访问 " + visits}>
            <span>{visits.toLocaleString()} 次</span><div className="cloud-bar visits"><i style={{ width: (100 * visits / maxVisits) + "%" }} /></div>
          </div>
        </div></li>)}
      </ol>
      <p className="cloud-note">最多展示 5 个候选，包含日志记录的实走候选。先验是 KataGo 报告给搜索的策略权重；访问条按所列最大访问数缩放。两者都不是上传的训练标签。</p>
    </> : <p className="cloud-note">这手没有可用的候选遥测，不用胜率或总访问数倒推。</p>}
  </div>;
}

function ContributionPane({ name, active, children }) {
  return <section className="report-panel cloud-content cloud-subpane" role="tabpanel" id={"contribute-pane-" + name}
    aria-labelledby={"room-go-tab-" + name} hidden={active !== name} tabIndex={0}>
    {children}
  </section>;
}

function ContributionUploads({ cloud, boards }) {
  const records = boards.filter(game => game.status === "uploaded" || game.status === "finished");
  const counters = [
    ["训练对局已上传", cloud.trainingUploads || 0],
    ["训练样本行数（已确认）", cloud.trainingRows || 0],
    ["评级棋谱已上传", cloud.ratingUploads || 0],
  ];
  return <>
    <dl className="cloud-stat-grid cloud-session-stats" aria-label="已确认上传数量">
      {counters.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value.toLocaleString()}</dd></div>)}
    </dl>
    <p className="cloud-note">训练局可上传棋谱与训练样本；评级局只上传棋谱。行数仅统计日志明确报告的样本，不代表服务器已采样或用于更新模型。</p>
    {records.length ? <div className="cloud-upload-table"><table>
      <caption>最近已结束对局</caption>
      <thead><tr><th scope="col">对局</th><th scope="col">任务类型</th><th scope="col">上传状态</th><th scope="col">训练样本</th></tr></thead>
      <tbody>{records.map(game => <tr key={game.id}>
        <th scope="row">{game.id.slice(-8)}</th>
        <td>{game.taskKind === "training" ? "训练" : game.taskKind === "rating" ? "评级" : "未报告"}</td>
        <td>{contributionStatuses[game.status]}</td>
        <td>{game.taskKind === "rating" ? "不适用" : game.trainingRows?.toLocaleString() ?? "未报告"}</td>
      </tr>)}</tbody>
    </table></div> : <p className="cloud-empty">暂无可核对的单局上传记录。</p>}
  </>;
}

function ContributionHistory({ cloud }) {
  const sessions = cloud.history || [];
  const displayDate = unix => new Date(unix * 1000).toLocaleString();
  const displayDuration = value => value < 60 ? value + " 秒"
    : Math.floor(value / 60) + " 分 " + value % 60 + " 秒";
  return <>
    <p className="cloud-note">仅保留本工作目录最近 20 个已结束贡献会话的统计；不保存账号、棋谱或日志。当前会话结束后才会写入。</p>
    {cloud.historySaveFailed && <p className="cloud-note" role="status">无法保存历史，本次运行中仍可查看。</p>}
    {sessions.length ? <div className="cloud-upload-table"><table>
      <caption>已结束的贡献会话</caption>
      <thead><tr><th scope="col">开始时间</th><th scope="col">算力</th><th scope="col">状态 / 用时</th>
        <th scope="col">开局 / 结束</th><th scope="col">训练上传</th><th scope="col">确认样本行</th><th scope="col">评级上传</th></tr></thead>
      <tbody>{sessions.map(entry => <tr key={entry.id}>
        <th scope="row">{displayDate(entry.startedAt)}</th>
        <td>{entry.execution === "remote" ? "远程" : "本机"}</td>
        <td>{entry.phase === "error" ? "异常退出" : "已停止"} · {displayDuration(entry.duration)}</td>
        <td>{entry.started.toLocaleString()} / {entry.completed.toLocaleString()}</td>
        <td>{entry.trainingUploads.toLocaleString()}</td><td>{entry.trainingRows.toLocaleString()}</td>
        <td>{entry.ratingUploads.toLocaleString()}</td>
      </tr>)}</tbody>
    </table></div> : <p className="cloud-empty">暂无已结束的贡献会话。</p>}
  </>;
}

function CloudTrainingPage({ view, actions }) {
  const pane = view.trainingRoomPane || "overview";
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [games, setGames] = useState("4");
  const [backend, setBackend] = useState("opencl");
  const [localDevice, setLocalDevice] = useState("");
  const [remoteDevice, setRemoteDevice] = useState("");
  const [error, setError] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsTrigger = useRef(null);
  const cloud = view.cloudTraining || {};
  const active = ["starting", "running", "stopping"].includes(cloud.phase);
  const locked = active || cloud.phase === "installing" || view.pending;
  const remote = view.remoteCompute?.contribution;
  const device = remote ? remoteDevice : localDevice;
  const setDevice = remote ? setRemoteDevice : setLocalDevice;
  const closeSettings = () => { setSettingsOpen(false); setPassword(""); setError(""); };
  useEffect(() => {
    if (view.route !== "contribute") closeSettings();
  }, [view.route]);
  const start = async () => {
    const count = Number(games);
    if (!username.trim() || !password) { setError("请填写已验证邮箱的 KataGo 账号和密码。"); return; }
    if (!Number.isInteger(count) || count < 1 || count > 64) { setError("同时对局数必须是 1 到 64 的整数。"); return; }
    if (device && (!/^\d+$/.test(device) || Number(device) > 255)) { setError("显卡编号须为 0 到 255 的整数，或留空自动选择。"); return; }
    if (!remote && !cloud.engine) { setError("请先安装或选择训练引擎。"); return; }
    setError("");
    const started = await actions.startCloudTraining(username, password, count, remote ? "cuda" : backend, device ? Number(device) : null);
    if (started) closeSettings();
    else setPassword("");
  };
  const boards = cloud.boards || [];
  return <>
    {portal("glass-contribution-controls", <div className="cloud-buttons">
      <Button size="md" variant={active ? "glass" : "filled"} aria-haspopup="dialog"
        onClick={event => { settingsTrigger.current = event.currentTarget; setSettingsOpen(true); }}>
        {active ? "贡献设置" : "开始贡献…"}
      </Button>
      {active && <Button disabled={view.pending || cloud.phase === "stopping"} onClick={actions.stopCloudTraining}>完成后停止</Button>}
      {active && <Button disabled={view.pending} onClick={actions.forceStopCloudTraining}>立即停止</Button>}
      <span className="training-launch-compute">算力：{active ? cloud.execution === "remote" ? "远程" : "本机" : remote ? "远程 · " + remote : "本机"}</span>
    </div>)}
    <section className="report-panel cloud-content" aria-labelledby="cloud-live-title">
      <div className="cloud-live-header">
        <h2 className="report-panel-title" id="cloud-live-title">贡献会话</h2>
      </div>
      <div className="cloud-status" role="status">
        <strong>{cloud.message || "尚未开始贡献。"}</strong>
        <span>算力：{active ? cloud.execution === "remote" ? "远程" : "本机" : remote ? "远程 · " + remote : "本机"}</span>
        {cloud.download && cloud.message?.startsWith("正在下载") && <div className="cloud-download-progress"><span>下载进度</span>
          <Progress aria-label="下载进度" value={cloud.download.received} max={cloud.download.total || 1} />
          <span>{Math.floor(cloud.download.received / Math.max(1, cloud.download.total) * 100)}%</span>
        </div>}
      </div>
    </section>
    <ContributionPane name="search" active={pane}>
      <div className="cloud-pane-heading">
        <h2 className="report-panel-title">对局现场</h2>
        <p className="cloud-note">跟随最新棋局，或回看某一手，比较 KataGo 的候选先验与搜索访问。</p>
      </div>
      <ContributionBoard games={boards} />
    </ContributionPane>
    <ContributionPane name="uploads" active={pane}>
      <div className="cloud-pane-heading">
        <h2 className="report-panel-title">样本与上传</h2>
        <p className="cloud-note">核对客户端已经确认的训练与评级上传。</p>
      </div>
      <ContributionUploads cloud={cloud} boards={boards} />
    </ContributionPane>
    <ContributionPane name="logs" active={pane}>
      <div className="cloud-pane-heading">
        <h2 className="report-panel-title">运行日志</h2>
        <p className="cloud-note">查看 KataGo 最近的连接、模型和任务消息；密码不会出现在日志中。</p>
      </div>
      {cloud.logs?.length ? <div className="cloud-log cloud-log-panel"><pre>{cloud.logs.join("\n")}</pre></div>
        : <p className="cloud-empty">暂无日志。安装引擎或开始贡献后，这里会显示运行消息。</p>}
    </ContributionPane>
    <ContributionPane name="history" active={pane}>
      <div className="cloud-pane-heading">
        <h2 className="report-panel-title">贡献历史</h2>
        <p className="cloud-note">比较已结束会话的完成量和上传量。</p>
      </div>
      <ContributionHistory cloud={cloud} />
    </ContributionPane>
    <RevealModal id="cloud-settings-dialog" className="cloud-settings-dialog" open={settingsOpen}
      trigger={settingsTrigger.current} onOpenChange={closeSettings} title="贡献设置" closeButton={false} size="lg"
      footer={<><Button onClick={closeSettings}>关闭</Button>{!active &&
        <Button variant="filled" disabled={locked} onClick={start}>开始贡献</Button>}</>}>
      <div className="cloud-content">
        <p>{remote ? "请填写 katagotraining.org 的用户名和密码，账号需已验证邮箱。请勿填写 SSH 密码。" : "用 KataGo 生成自我对弈数据并上传到官方训练。模型和任务由服务器安排。"}</p>
        <div className="cloud-links"><a href="https://katagotraining.org/accounts/signup/" target="_blank" rel="noopener noreferrer">注册并验证账号 ↗</a><a href="https://katagotraining.org/contributions/" target="_blank" rel="noopener noreferrer">查看我的贡献 ↗</a></div>
        <p><strong>算力：{remote ? "远程 · " + remote : "本机"}</strong></p>
        {!remote && <div className="cloud-engine"><strong>训练引擎</strong><span className="cloud-engine-path" title={cloud.engine || ""}>{cloud.engine || "尚未安装或选择"}</span>
          <div className="cloud-buttons"><Button size="md" disabled={locked} onClick={actions.installCloudEngine}>安装或更新 OpenCL 引擎</Button><Button size="md" disabled={locked} onClick={actions.selectCloudEngine}>选择其他官方引擎…</Button></div>
        </div>}
        <div className="cloud-fields">
          <label>用户名<Input aria-label="用户名" autoComplete="username" value={username} disabled={active} onValueChange={setUsername} /></label>
          <label>密码<Input aria-label="密码" type="password" autoComplete="off" value={password} disabled={active} onValueChange={setPassword} /></label>
          <label>同时对局数<Input aria-label="同时对局数" type="number" min="1" max="64" value={games} disabled={active} onValueChange={setGames} /></label>
        </div>
        <details className="cloud-advanced" open={!remote}><summary>{remote ? "AutoDL · KataGo 1.18.2 CUDA · 指定显卡编号" : "显卡选择（可选）"}</summary><div className="cloud-device-fields">
          {!remote && <SetupChoice id="cloud-engine-backend" label="所选引擎类型" disabled={active} value={backend}
            items={[
              { value: "opencl", label: "OpenCL" },
              { value: "cuda", label: "CUDA" },
              { value: "rocm", label: "ROCm" },
              { value: "tensorrt", label: "TensorRT" },
            ]}
            onValueChange={setBackend} />}
          <label>显卡编号<Input aria-label="显卡编号" type="number" min="0" max="255" placeholder="自动选择" value={device} disabled={active} onValueChange={setDevice} /></label>
        </div>{!remote && <p>留空时由 KataGo 自动选择；指定编号时请与所选引擎类型一致。</p>}</details>
        <p className="cloud-note">密码不保存。关闭棋习会停止任务；未完成对局不会上传。</p>
        {error && <p className="recent-records-error" role="alert">{error}</p>}
      </div>
    </RevealModal>
  </>;
}

function PuzzleBank({ view, actions }) {
  const puzzles = view.puzzles || [];
  const filters = view.puzzleFilters || { game: "all", difficulty: "all", status: "all" };
  const [page, setPage] = useState(0);
  const perPage = 20;
  const sourceOf = item => item.builtin === false
    ? (/101围棋|101\s*weiqi|101\s+围棋/i.test(item.source || "") ? "101" : "custom")
    : item.source === "Go Game Guru" ? "guru" : "base";
  const sourceOptions = [
    { value: "all", label: "全部来源" }, { value: "base", label: "棋习" },
    { value: "guru", label: "Go Game Guru" }, { value: "101", label: "101 围棋" },
    { value: "custom", label: "其他导入" },
  ].filter(option => option.value === "all" || puzzles.some(item => sourceOf(item) === option.value));
  const source = sourceOptions.some(option => option.value === filters.source) ? filters.source : "all";
  const summary = view.puzzleSummary || { total: 0, solved: 0, attempted: 0, customCount: 0, solveRate: 0, byGame: {} };
  const solved = summary.solved || 0;
  const total = summary.total || 0;
  const solveRate = summary.solveRate ?? (total > 0 ? Math.round((solved * 100) / total) : 0);
  const customCount = summary.customCount || 0;
  const byGame = summary.byGame || {};
  const eligible = puzzles.filter(item => (source === "all" || sourceOf(item) === source) &&
    (filters.game === "all" || item.game === filters.game));
  const ranks = [...new Set(eligible.filter(item => item.game === "go" && !puzzleDifficulties[item.difficulty])
    .map(item => item.difficulty.toUpperCase()))].sort((a, b) => rankOrder(a) - rankOrder(b));
  const difficultyOptions = puzzleDifficultyOptions.filter(option => option.value === "all" ||
    eligible.some(item => item.difficulty === option.value)).concat(ranks.map(rank => ({ value: rank, label: rank })));
  const difficulty = difficultyOptions.some(option => option.value === filters.difficulty) ? filters.difficulty : "all";
  const filtered = eligible.filter(item =>
    (difficulty === "all" || item.difficulty === difficulty || item.difficulty.toUpperCase() === difficulty) &&
    (filters.status === "all" || (filters.status === "unsolved" ? item.status !== "solved" : item.status === filters.status))
  );
  const pageCount = Math.ceil(filtered.length / perPage);
  const current = Math.min(page, Math.max(0, pageCount - 1));
  useEffect(() => setPage(0), [filters.game, source, difficulty, filters.status]);
  return <RevealModal id="glass-puzzle-bank-dialog" open={view.puzzleBankOpen} trigger={view.puzzleBankTrigger}
    onOpenChange={actions.closePuzzleBank} title={<span className="glass-setup-heading">残局练习</span>}
    closeButton size="lg" className="qixi-record-library" footer={<>
      {pageCount > 1 && <div className="modal-summary-bar puzzle-pages">
        <Button size="sm" disabled={!current} onClick={() => setPage(current - 1)}>上一页</Button>
        <span role="status">{current + 1} / {pageCount} · {filtered.length} 题</span>
        <Button size="sm" disabled={current + 1 >= pageCount} onClick={() => setPage(current + 1)}>下一页</Button>
      </div>}
      <a className="glass-control" href="https://www.101weiqi.com/questionlib/" target="_blank" rel="noopener noreferrer" title="联网访问 101 围棋网，授权 SGF 或 JSON 题包可在本地导入">101 围棋题库 ↗</a>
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
        <SetupChoice id="puzzle-source-filter" label="来源" items={sourceOptions}
          value={source} onValueChange={value => actions.changePuzzleFilter("source", value)} />
        <SetupChoice id="puzzle-difficulty-filter" label="难度" items={difficultyOptions}
          value={difficulty} onValueChange={value => actions.changePuzzleFilter("difficulty", value)} />
        <SetupChoice id="puzzle-status-filter" label="进度" items={puzzleStatusOptions}
          value={filters.status} onValueChange={value => actions.changePuzzleFilter("status", value)} />
      </div>
      {view.puzzleBankBusy && <p className="recent-records-message" role="status">正在读取残局题库…</p>}
      {view.puzzleBankError && <p className="recent-records-message recent-records-error" role="alert">{view.puzzleBankError}</p>}
      {!view.puzzleBankBusy && puzzles.length === 0 && !view.puzzleBankError && <p className="recent-records-empty">暂无残局题目。</p>}
      {!view.puzzleBankBusy && puzzles.length > 0 && filtered.length === 0 && <p className="recent-records-empty">没有符合筛选条件的残局。</p>}
      <ul className="record-library-list" key={[current, filters.game, source, difficulty, filters.status].join("-")}>
        {filtered.slice(current * perPage, (current + 1) * perPage).map(item => {
        const title = `${item.title} · ${item.game === "go" ? "围棋" : "五子棋"} ${item.size}路`;
        const diffLabel = puzzleDifficulties[item.difficulty] || item.difficulty.toUpperCase();
        const statusLabel = puzzleStatuses[item.status] || item.status;
        const meta = [item.category, diffLabel, statusLabel, typeof item.source === "string" && item.source].filter(Boolean).join(" · ");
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
        <nav className="qixi-main-nav" aria-label="主导航">
          {navItems.map(({ value, label }) => <button key={value} type="button"
            aria-current={(view.route === "review" ? "play" : view.route === "contribute" ? "training" : view.route) === value ? "page" : undefined}
            onClick={event => actions[value](event.currentTarget)}>{label}</button>)}
          <span className="nav-divider" aria-hidden="true" />
          <button type="button" className="nav-tool" onClick={event => actions.openPuzzleBank(event.currentTarget)}>残局练习</button>
          <button type="button" className="nav-tool" onClick={event => actions.openMistakeBook(event.currentTarget)}>
            错题本{view.mistakeSummary?.unmastered > 0 && <span className="nav-count">{view.mistakeSummary.unmastered}</span>}
          </button>
        </nav>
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
        const indicatorClass = ["ready", "busy"].includes(status) ? " is-ready" : status === "loading" ? " is-loading" : "";
        const label = ["ready", "busy", "loading"].includes(status) ? "关闭 AI" : "启动 AI";
        const note = status === "loading" ? "首次加载" : info?.label || "断开";
        return <div className={`analysis-shortcut-control is-${status}`}>
          <Button size="lg" className="analysis-shortcut-button" disabled={!info?.canToggle || view.pending}
            onClick={actions.toggleModelAnalysis}
            aria-label={`${label}，${info?.message || "模型尚未加载"}`} title={info?.message}>
            <span aria-hidden="true" className={`analysis-indicator${indicatorClass}`} />
            <span className="analysis-shortcut-action">{label}</span>
            <span className="analysis-shortcut-note" role="status" aria-live="polite">{note}</span>
          </Button>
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
      <ModelDebug view={view} actions={actions} />
      {portal("glass-contribution-page", <CloudTrainingPage view={view} actions={actions} />)}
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
      <NativeGlisseBridge />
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
          <Button size="md" onClick={() => setActive("play")}>回到对局模式</Button>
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

function FirstRunView({ state, actions }) {
  if (!state) return null;
  const phase = state.phase || "detecting";
  const selectedIndex = state.selectedIndex !== undefined ? state.selectedIndex : 0;
  const candidates = state.candidates || [];
  const selectedCandidate = candidates[selectedIndex] || null;
  const detailText = selectedCandidate
    ? (Array.isArray(selectedCandidate.details) ? selectedCandidate.details.join("\n") : (selectedCandidate.details || ""))
    : "";

  return (
    <>
      <header className="fr-header">
        <div className="glass-layer-host" aria-hidden="true" />
        <div className="fr-header-left">
          <span className="brand-mark">
            <svg viewBox="0 0 32 32" aria-hidden="true">
              <path d="M7 7h18v18H7zm0 9h18M16 7v18" fill="none" stroke="currentColor" strokeWidth="1"/>
              <circle cx="16" cy="16" r="3.7" fill="currentColor"/><circle cx="25" cy="7" r="2.3" fill="#a9583e"/>
            </svg>
          </span>
          <h1 className="fr-title">{state.title || "棋习 · 运行环境"}</h1>
        </div>
        <div className="fr-header-right">
          {state.editionLabel && <span className="glass-chip">{state.editionLabel}</span>}
          {state.forceCpu && state.canToggleCpu && <span className="glass-chip is-cpu-switch">CPU 检测</span>}
        </div>
      </header>

      <div className="fr-body">
        {(phase === "detecting" || phase === "launching") && (
          <div className="fr-card fr-center-card">
            <div className="glass-layer-host" aria-hidden="true" />
            <Spinner size="lg" />
            <h2>{state.status || "正在检测运行环境…"}</h2>
            {state.detail && <p>{state.detail}</p>}
            <div className="fr-progress-wrap">
              <Progress aria-label="环境检测进度" />
            </div>
          </div>
        )}

        {phase === "candidates" && (
          <>
            <section className="fr-card fr-table-card" aria-label="候选运行环境">
              <div className="glass-layer-host" aria-hidden="true" />
              <div className="fr-table-container">
                <table className="fr-table">
                  <thead>
                    <tr>
                      <th>Python</th>
                      <th>PyTorch</th>
                      <th>算力</th>
                      <th>检测结果</th>
                    </tr>
                  </thead>
                  <tbody>
                    {candidates.map((c, i) => {
                      const isSelected = i === selectedIndex;
                      const chipClass = c.statusKind ? `is-${c.statusKind}` : "";
                      return (
                        <tr
                          key={c.index ?? i}
                          className={`fr-row${isSelected ? " is-selected" : ""}`}
                          aria-selected={isSelected}
                          onClick={() => actions.selectCandidate(i)}
                          onDoubleClick={() => {
                            actions.selectCandidate(i);
                            actions.useSelected();
                          }}
                        >
                          <td className="fr-col-python">{c.pythonVersion || "未知"}</td>
                          <td className="fr-col-torch">{c.torchVersion || "未安装"}</td>
                          <td className="fr-col-device">{c.device || "—"}</td>
                          <td className="fr-col-status">
                            <span className={`glass-chip ${chipClass}`}>{c.status || "未通过"}</span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {selectedCandidate && (
              <section className="fr-card fr-detail-card" aria-label="环境详情">
                <div className="glass-layer-host" aria-hidden="true" />
                <div className="fr-detail-header">
                  <span>环境详情</span>
                  {selectedCandidate.sourceLabel && <span className="glass-chip">{selectedCandidate.sourceLabel}</span>}
                </div>
                <div className="fr-detail-content">{detailText}</div>
              </section>
            )}
          </>
        )}

        {phase === "plan" && state.plan && (
          <section className="fr-card fr-plan-card" aria-label="处理方案">
            <div className="glass-layer-host" aria-hidden="true" />
            {state.plan.summary && <div className="fr-plan-summary">{state.plan.summary}</div>}
            <div className="fr-plan-sections">
              {(state.plan.sections || []).map((sec, idx) => (
                <div key={idx} className="fr-plan-section">
                  <div className="fr-plan-label">{sec.label}</div>
                  <div className="fr-plan-text">{sec.text}</div>
                </div>
              ))}
            </div>
          </section>
        )}

        {phase === "installing" && state.install && (
          <section className="fr-card fr-center-card fr-install-card" aria-label="安装进度">
            <div className="glass-layer-host" aria-hidden="true" />
            <Spinner size="lg" />
            <h2>{state.install.stage || "正在准备棋习运行环境…"}</h2>
            {state.install.detail && <p>{state.install.detail}</p>}
            <div className="fr-install-progress-row">
              <Progress value={state.install.progress ?? 0} aria-label="安装进度" />
              <span className="fr-install-percent">{state.install.percent ?? 0}%</span>
            </div>
          </section>
        )}

        {phase === "message" && state.message && (
          <section className="fr-card fr-center-card fr-message-card" aria-label="提示信息">
            <div className="glass-layer-host" aria-hidden="true" />
            <h2>{state.message.title || "提示"}</h2>
            <p className="fr-message-body">{state.message.body}</p>
          </section>
        )}
      </div>

      <footer className="fr-footer">
        <div className="fr-footer-group">
          {phase === "candidates" && (
            <>
              <Button size="md" onClick={actions.selectFile}>手动选择</Button>
              <Button size="md" onClick={actions.rescan}>重新检测</Button>
              {state.canToggleCpu && (
                <Button size="md" onClick={actions.switchDevice}>
                  {state.forceCpu ? "自动算力" : "以 CPU 检测"}
                </Button>
              )}
            </>
          )}
          {phase === "plan" && (
            <Button size="md" onClick={actions.rescan}>选择环境</Button>
          )}
        </div>
        <div className="fr-footer-group">
          {(phase === "detecting" || phase === "launching") && (
            <Button size="md" onClick={actions.exit} disabled={phase === "launching"}>退出</Button>
          )}
          {phase === "candidates" && (
            <>
              {selectedCandidate && selectedCandidate.canConfigureSsh && (
                <Button size="md" onClick={actions.configureSsh}>配置 SSH</Button>
              )}
              <Button size="md" variant="filled" onClick={actions.useSelected}>
                {selectedCandidate && selectedCandidate.canUse ? "使用此环境" : "查看处理方案"}
              </Button>
            </>
          )}
          {phase === "plan" && (
            <>
              {state.plan && state.plan.canRetry && (
                <Button size="md" onClick={() => actions.detect(state.forceCpu)}>重新检测</Button>
              )}
              <Button size="md" onClick={actions.exit}>退出</Button>
              {state.plan && state.plan.primaryAction && (
                <Button size="md" variant="filled" onClick={actions.planPrimary}>
                  {state.plan.primaryLabel || "继续"}
                </Button>
              )}
            </>
          )}
          {phase === "installing" && state.install && (
            <Button size="md" onClick={actions.cancelInstall} disabled={state.install.cancelling} loading={state.install.cancelling}>
              取消安装
            </Button>
          )}
          {phase === "message" && state.message && state.message.actions && (
            state.message.actions.map((act, i) => (
              <Button
                key={act.id || i}
                size="md"
                variant={act.primary ? "filled" : undefined}
                onClick={() => actions.messageAction(act.id)}
              >
                {act.label}
              </Button>
            ))
          )}
        </div>
      </footer>
    </>
  );
}

if (firstRunHost && root) {
  window.renderQixiFirstRun = (state, actions) => root.render(<FirstRunView state={state} actions={actions} />);
} else if (templateHost && root) {
  root.render(<ComponentTemplate />);
} else if (root) {
  window.qixiAnimateReveal = animateReveal;
  window.renderQixiGlass = (view, actions) => root.render(<DeskControls view={view} actions={actions} />);
}
