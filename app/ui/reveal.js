const clamp = (value, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const mix = (a, b, amount) => a + (b - a) * amount;
const active = new WeakMap();

function ease(from, to, value) {
  const p = clamp((value - from) / (to - from));
  return p * p * p * (p * (p * 6 - 15) + 10);
}

function funnel(source, target, progress) {
  const lead = ease(0, .64, progress);
  const tail = ease(.31, .7, progress);
  const pinch = ease(.045, .35, progress);
  const direction = source.top + source.height / 2 <= target.top + target.height / 2 ? 1 : -1;
  const sourceStart = direction === 1 ? source.top : -source.bottom;
  const sourceEnd = direction === 1 ? source.bottom : -source.top;
  const targetStart = direction === 1 ? target.top : -target.bottom;
  const targetEnd = direction === 1 ? target.bottom : -target.top;
  const start = mix(sourceStart, targetStart, tail);
  const end = Math.max(start + 1, mix(sourceEnd, targetEnd, lead));
  const height = end - start;
  const sourceX = source.left + source.width / 2;
  const targetX = target.left + target.width / 2;
  const startX = mix(sourceX, targetX, tail);
  const endX = mix(sourceX, targetX, lead);
  const startWidth = mix(source.width * mix(.72, .32, pinch), target.width, tail);
  const endWidth = mix(source.width * .61, target.width, ease(.04, .62, progress));
  const radius = Math.min(21, height * .22, startWidth * .19);
  const left = [];
  const right = [];

  for (let i = 0; i <= 16; i++) {
    const v = i / 16;
    const x = Math.round(mix(startX, endX, v * v * (3 - 2 * v)) * 10) / 10;
    const y = Math.round(direction * (start + height * v) * 10) / 10;
    const half = mix(startWidth, endWidth, v ** 1.85) / 2;
    const corner = Math.max(0, radius - height * Math.min(v, 1 - v));
    const inset = radius - Math.sqrt(Math.max(0, radius * radius - corner * corner));
    left.push((Math.round((x - half + inset) * 10) / 10) + "px " + y + "px");
    right.push((Math.round((x + half - inset) * 10) / 10) + "px " + y + "px");
  }
  return {
    clip: "polygon(" + left.concat(right.reverse()).join(",") + ")",
    x: Math.round((endX - endWidth / 2) * 10) / 10,
    y: Math.round((direction === 1 ? start : -end) * 10) / 10,
    width: endWidth,
    height,
  };
}

function warpModal(card, source, bounds, scrim, restore) {
  const overlay = document.createElement("div");
  overlay.className = "qixi-reveal-sheet";
  overlay.inert = true;
  overlay.setAttribute("aria-hidden", "true");
  const surface = document.createElement("div");
  surface.className = "qixi-reveal-surface";
  surface.style.backgroundColor = getComputedStyle(card).backgroundColor;
  const copy = card.cloneNode(true);
  copy.classList.add("qixi-reveal-copy");
  copy.removeAttribute("data-rim");
  for (const node of [copy, ...copy.querySelectorAll("*")]) {
    node.removeAttribute("id");
    node.removeAttribute("name");
    node.removeAttribute("tabindex");
  }
  copy.style.width = bounds.width + "px";
  copy.style.height = bounds.height + "px";
  surface.append(copy);
  overlay.append(surface);
  card.closest("dialog").append(overlay);
  restore.push(() => overlay.remove());

  return progress => {
    const reveal = ease(.65, .73, progress);
    if (reveal < 1) {
      const shape = funnel(source, bounds, progress);
      surface.style.clipPath = shape.clip;
      copy.style.transform = "translate3d(" + shape.x + "px," + shape.y + "px,0) scale(" +
        shape.width / bounds.width + "," + shape.height / bounds.height + ")";
    } else {
      surface.style.clipPath = "none";
    }
    const bounceTime = clamp((progress - .70) / .30);
    const spring = Math.sin(bounceTime * 3 * Math.PI) * (1 - bounceTime) ** 1.8;
    overlay.style.opacity = (1 - reveal) * ease(0, .09, progress);
    copy.style.opacity = ease(.13, .48, progress);
    card.style.setProperty("--qixi-reveal-opacity", reveal);
    card.style.setProperty("--qixi-reveal-transform",
      "translate3d(0, " + (spring * 4) + "px, 0) scale(" + (1 + spring * .042) + "," + (1 + spring * .091) + ")");
    scrim?.style.setProperty("--qixi-reveal-scrim", .6 * ease(.06, .74, progress));
  };
}

function stretchPanel(panel, origin, bounds, kind) {
  const pivotX = clamp((origin.left + origin.width / 2 - bounds.left) / bounds.width);
  const pivotY = clamp((origin.top + origin.height / 2 - bounds.top) / bounds.height);
  panel.style.transformOrigin = pivotX * 100 + "% " + pivotY * 100 + "%";
  const scaleY = kind === "page" ? .82 : .38;
  return progress => {
    const opened = ease(0, .67, progress);
    const settle = clamp((progress - .63) / .37);
    const spring = Math.sin(settle * Math.PI * 2.6) * (1 - settle) ** 2;
    const x = mix(.96, 1, opened) + spring * .017;
    const y = mix(scaleY, 1, opened) + spring * .07;
    panel.style.transform = "scale3d(" + x + "," + y + ",1)";
    panel.style.opacity = ease(0, .45, progress);
  };
}

export function animateReveal(target, origin, {
  kind = "inline",
  closing = false,
  scrim = null,
  from = closing ? 1 : 0,
  onProgress,
  onFinish = () => {},
} = {}) {
  active.get(target)?.();
  const bounds = target?.getBoundingClientRect();
  const to = closing ? 0 : 1;
  const distance = Math.abs(to - from);
  if (!target?.isConnected || !origin?.width || !origin.height || !bounds?.width || !bounds.height ||
      distance === 0 || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    onFinish();
    return () => {};
  }

  const restore = [];
  function remember(element, property) {
    if (!element) return;
    const value = element.style.getPropertyValue(property);
    const priority = element.style.getPropertyPriority(property);
    restore.push(() => {
      if (value) element.style.setProperty(property, value, priority);
      else element.style.removeProperty(property);
    });
  }

  let render;
  if (kind === "modal") {
    remember(target, "--qixi-reveal-transform");
    remember(target, "--qixi-reveal-opacity");
    remember(scrim, "--qixi-reveal-scrim");
    remember(target, "will-change");
    target.style.willChange = "transform, opacity";
    render = warpModal(target, origin, bounds, scrim, restore);
  } else if (kind === "menu") {
    // Glisse measures the popup when it is repositioned. Clipping keeps its layout stable.
    remember(target, "clip-path");
    const top = origin.top >= bounds.bottom;
    render = progress => {
      const clip = (1 - ease(0, .67, progress)) * 50 + "%";
      target.style.clipPath = top ? "inset(" + clip + " 0 0)" : "inset(0 0 " + clip + ")";
      if (clip === "0%") target.style.clipPath = "none";
    };
  } else {
    for (const property of ["transform", "transform-origin", "opacity", "will-change"]) remember(target, property);
    target.style.willChange = "transform, opacity";
    render = stretchPanel(target, origin, bounds, kind);
  }

  const duration = (kind === "modal" ? (closing ? 385 : 560) : kind === "page" ? 360 : 220) * distance;
  const started = performance.now();
  let frame;
  function cancel() {
    if (active.get(target) !== cancel) return;
    active.delete(target);
    cancelAnimationFrame(frame);
    for (const reset of restore.reverse()) reset();
  }
  function tick(now) {
    if (!target.isConnected) {
      cancel();
      return;
    }
    const elapsed = clamp((now - started) / duration);
    const progress = mix(from, to, elapsed);
    render(progress);
    onProgress?.(progress);
    if (elapsed < 1) {
      frame = requestAnimationFrame(tick);
    } else {
      cancel();
      onFinish();
    }
  }
  active.set(target, cancel);
  render(from);
  frame = requestAnimationFrame(tick);
  return cancel;
}
