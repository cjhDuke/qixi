import React, { useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createPortal } from "react-dom";
import { Button, Combobox, Dialog, Modal, SegmentedControl, Toolbar } from "glisse";
import { animateReveal } from "./reveal.js";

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
const templateHost = document.getElementById("component-template");
const root = createRoot(templateHost || document.getElementById("glisse-root"));


function portal(id, children) {
  return createPortal(children, document.getElementById(id), id);
}

function portalButton(id, index) {
  return document.getElementById(id)?.querySelectorAll("button")[index];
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

function RevealModal({ open, trigger, onOpenChange, children, ...props }) {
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
      id="glass-setup-dialog"
      ref={dialog}
      className="glass-setup-dialog qixi-reveal-modal"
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

function DeskControls({ view, actions }) {
  const reviewing = view.route === "review";
  return (
    <>
      {portal("glass-nav",
        <Toolbar aria-label="主导航" items={[[
          { label: "对局室", pressed: view.route !== "report", onSelect: () => actions.play(portalButton("glass-nav", 0)) },
          { label: "训练报告", pressed: view.route === "report", onSelect: () => actions.report(portalButton("glass-nav", 1)) },
        ]]} />
      )}
      {portal("glass-main-actions",
        <>
          <Button size="lg" icon={<Icon name="folder" />} onClick={actions.openRecord}>打开棋谱</Button>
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
      {portal("glass-previous", view.practice ? null :
        <Button size="md" disabled={!view.canPrevious} onClick={actions.previous}>上一手</Button>
      )}
      {portal("glass-next", view.practice ? null :
        <Button size="md" disabled={!view.canNext} onClick={actions.next}>下一手</Button>
      )}
      {portal("glass-hint",
        <Button size="md" disabled={view.hintDisabled} onClick={actions.hint}>{view.hintLabel}</Button>
      )}
      {portal("glass-review-actions", view.reviewActionsHidden ? null :
        <Toolbar aria-label="复盘操作" items={[[
          { label: "从此处重下", disabled:!view.canRestart, onSelect: actions.restart },
          { label: "对照实战", disabled:!view.canCompare, onSelect: actions.compare },
          { label: "回到原局", onSelect: () => actions.play(portalButton("glass-review-actions", 2)) },
        ]]} />
      )}
      <Setup draft={view.draft} trigger={view.setupTrigger} actions={actions} />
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
