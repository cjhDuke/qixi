/* Canvas Go board renderer and input adapter. Load as a classic script. */
(function (global) {
  'use strict';

  const COLUMNS = 'ABCDEFGHJKLMNOPQRST';
  const EMPTY = 0;

  function createQixiBoard(canvas, onMove, onHover) {
    if (!canvas || typeof canvas.getContext !== 'function') {
      throw new TypeError('createQixiBoard requires a canvas element');
    }
    if (typeof onMove !== 'function') {
      throw new TypeError('createQixiBoard requires an onMove callback');
    }
    if (onHover != null && typeof onHover !== 'function') {
      throw new TypeError('onHover must be a callback');
    }

    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D is unavailable');
    const baseCanvas = document.createElement('canvas');
    const base = baseCanvas.getContext('2d');
    if (!base) throw new Error('Canvas 2D is unavailable');
    const positionCanvas = document.createElement('canvas');
    const posCtx = positionCanvas.getContext('2d');
    if (!posCtx) throw new Error('Canvas 2D is unavailable');

    const stoneSprites = {}; // key: `${size}:${radius}:${black ? 1 : 0}` -> offscreen canvas

    let state = null;
    let target = null;
    let baseKey = '';
    let drawnKey = '';
    let focused = false;
    let pointerInside = false;
    let reportedHover = null;
    const live = document.createElement('span');
    live.setAttribute('aria-live', 'polite');
    live.setAttribute('aria-atomic', 'true');
    live.style.cssText = 'position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0';
    if (canvas.parentNode) canvas.parentNode.insertBefore(live, canvas.nextSibling);

    canvas.tabIndex = canvas.tabIndex < 0 ? 0 : canvas.tabIndex;
    canvas.setAttribute('role', 'application');
    canvas.setAttribute('aria-keyshortcuts', 'ArrowUp ArrowDown ArrowLeft ArrowRight Enter Space');
    canvas.style.touchAction = canvas.style.touchAction || 'manipulation';

    function geometry() {
      const size = state.size;
      const width = canvas.width;
      const margin = size === 19 ? 74 : 99;
      const span = width - margin * 2;
      return { size, width, margin, span, step: span / (size - 1) };
    }

    function drawBase(g) {
      const key = `${g.size}:${g.width}:${canvas.height}`;
      if (baseKey === key) return;
      baseCanvas.width = g.width;
      baseCanvas.height = canvas.height;
      baseKey = key;
      const width = g.width;
      const end = g.margin + g.span;
      base.clearRect(0, 0, width, canvas.height);
      const wood = base.createLinearGradient(0, 0, width, width);
      wood.addColorStop(0, '#e9c795');
      wood.addColorStop(.52, '#e5bb85');
      wood.addColorStop(1, '#dfb17a');
      base.fillStyle = wood;
      base.fillRect(0, 0, width, canvas.height);

      for (let i = 0; i < 134; i += 1) {
        const y = i * 8.9 + Math.sin(i * 14.16) * 3;
        base.beginPath();
        base.moveTo(0, y);
        base.bezierCurveTo(width * .30, y + Math.sin(i * 71) * 12,
          width * .68, y + Math.sin(i * 31) * 15, width, y + Math.sin(i) * 6);
        base.lineWidth = i % 9 === 0 ? 2 : 1;
        base.strokeStyle = i % 3 === 0 ? '#8e5a2e0e' : '#fef0cd33';
        base.stroke();
      }
      base.strokeStyle = '#80533051';
      base.lineWidth = 2;
      base.strokeRect(8, 8, width - 16, width - 16);
      base.strokeStyle = '#694d34';
      base.lineWidth = g.size === 19 ? 1.9 : 2.25;
      base.beginPath();
      for (let i = 0; i < g.size; i += 1) {
        const p = g.margin + i * g.step;
        base.moveTo(g.margin, p);
        base.lineTo(end, p);
        base.moveTo(p, g.margin);
        base.lineTo(p, end);
      }
      base.stroke();
      base.lineWidth = 2.8;
      base.strokeRect(g.margin, g.margin, g.span, g.span);
      base.font = '500 23px ' + (getComputedStyle(canvas).getPropertyValue('--board-font').trim() || 'Segoe UI, sans-serif');
      base.textAlign = 'center';
      base.textBaseline = 'middle';
      base.fillStyle = '#66482e';
      for (let i = 0; i < g.size; i += 1) {
        const p = g.margin + i * g.step;
        base.fillText(COLUMNS[i], p, g.margin - 34);
        base.fillText(COLUMNS[i], p, end + 34);
        base.fillText(String(g.size - i), g.margin - 37, p);
        base.fillText(String(g.size - i), end + 37, p);
      }
      const stars = g.size === 19
        ? [3, 9, 15].flatMap(x => [3, 9, 15].map(y => [x, y]))
        : g.size === 15
          ? [[3, 3], [11, 3], [7, 7], [3, 11], [11, 11]]
          : [[2, 2], [6, 2], [4, 4], [2, 6], [6, 6]];
      base.fillStyle = '#624730';
      for (const [x, y] of stars) {
        base.beginPath();
        base.arc(g.margin + x * g.step, g.margin + y * g.step, g.size === 19 ? 5.9 : 7, 0, Math.PI * 2);
        base.fill();
      }
    }

    function pointName(point) {
      const col = point % state.size;
      return `${COLUMNS[col]}${state.size - Math.floor(point / state.size)}`;
    }

    function updateLabel() {
      const modeText = state.mode === 'practice' ? '关键手练习' : state.mode === 'review' ? '复盘' : state.mode === 'branch' ? '重下分支' : '对局';
      const positionText = target == null ? '' : `，光标 ${pointName(target)}`;
      const inputText = state.mode === 'practice'
        ? state.awaitingMove ? '请落下一手。' : '当前线路不可落子，请使用练习操作。'
        : state.mode === 'review' ? '方向键移动，回车或空格选择推荐点。'
          : '方向键移动，回车或空格落子。';
      const title = `${state.size} 路棋盘，${modeText}${state.ended ? '，已结束' : ''}${positionText}。${inputText}`;
      canvas.setAttribute('aria-label', title);
      live.textContent = target == null ? inputText : `光标位于 ${pointName(target)}。${inputText}`;
    }

    let positionKey = '';

    function getStoneSprite(g, black) {
      const radius = g.step * .442;
      const blur = g.size === 19 ? 4 : 8;
      const offsetY = g.size === 19 ? 3 : 5;
      const key = `${g.size}:${radius}:${black ? 1 : 0}`;
      if (stoneSprites[key]) return stoneSprites[key];

      const pad = Math.ceil(blur + Math.abs(offsetY) + 2);
      const diam = Math.ceil(radius * 2 + pad * 2);
      const spr = document.createElement('canvas');
      spr.width = diam;
      spr.height = diam;
      const sCtx = spr.getContext('2d');
      if (!sCtx) return { canvas: spr, pad, radius };

      const cx = diam / 2;
      const cy = diam / 2;
      sCtx.save();
      const face = sCtx.createRadialGradient(cx - radius * .30, cy - radius * .38, 0, cx, cy, radius);
      face.addColorStop(0, black ? '#4a453e' : '#fffbf0');
      face.addColorStop(.76, black ? '#2b2926' : '#f6eddf');
      face.addColorStop(1, black ? '#1b1a18' : '#dfd0b8');
      sCtx.shadowColor = '#321b1271';
      sCtx.shadowBlur = blur;
      sCtx.shadowOffsetY = offsetY;
      sCtx.beginPath();
      sCtx.arc(cx, cy, radius, 0, Math.PI * 2);
      sCtx.fillStyle = face;
      sCtx.fill();
      sCtx.restore();

      stoneSprites[key] = { canvas: spr, pad, radius };
      return stoneSprites[key];
    }

    function drawPosition(g) {
      const pKey = `${stateKey(state)}|${g.size}|${g.width}|${canvas.height}`;
      if (positionKey === pKey) return;
      positionKey = pKey;

      if (positionCanvas.width !== g.width || positionCanvas.height !== canvas.height) {
        positionCanvas.width = g.width;
        positionCanvas.height = canvas.height;
      }
      posCtx.clearRect(0, 0, g.width, canvas.height);
      posCtx.drawImage(baseCanvas, 0, 0);

      const boardFont = getComputedStyle(canvas).getPropertyValue('--board-font').trim() || 'Segoe UI, sans-serif';
      const moveNumbers = new Map();
      if (state.showMoveNumbers && state.movePoints) {
        for (let i = 0; i < state.movePoints.length; i += 1) {
          const pt = state.movePoints[i];
          if (pt != null) moveNumbers.set(pt, i + 1);
        }
      }

      posCtx.save();
      posCtx.setLineDash([]);
      posCtx.shadowBlur = 0;
      posCtx.shadowOffsetX = 0;
      posCtx.shadowOffsetY = 0;

      for (let p = 0; p < state.board.length; p += 1) {
        const color = state.board[p];
        if (color !== 1 && color !== -1) continue;
        const x = g.margin + (p % g.size) * g.step;
        const y = g.margin + Math.floor(p / g.size) * g.step;
        const black = color === 1;
        const sprite = getStoneSprite(g, black);

        posCtx.drawImage(sprite.canvas, x - sprite.canvas.width / 2, y - sprite.canvas.height / 2);

        const isLast = p === state.last;
        const moveNum = moveNumbers.get(p);
        if (isLast && !moveNum) {
          posCtx.beginPath();
          posCtx.arc(x, y, Math.max(5, g.step * .13), 0, Math.PI * 2);
          posCtx.strokeStyle = black ? '#f4cca9' : '#9c4d34';
          posCtx.lineWidth = 2.6;
          posCtx.stroke();
        }
        if (state.dead && state.dead.includes(p)) {
          posCtx.strokeStyle = '#c53e25';
          posCtx.lineWidth = Math.max(3, g.step * .07);
          posCtx.beginPath();
          posCtx.moveTo(x - g.step * .16, y - g.step * .16);
          posCtx.lineTo(x + g.step * .16, y + g.step * .16);
          posCtx.moveTo(x + g.step * .16, y - g.step * .16);
          posCtx.lineTo(x - g.step * .16, y + g.step * .16);
          posCtx.stroke();
        }

        if (moveNum != null) {
          posCtx.save();
          posCtx.font = `500 ${Math.max(10, Math.round(g.step * (moveNum >= 100 ? 0.32 : moveNum >= 10 ? 0.38 : 0.44)))}px ${boardFont}`;
          posCtx.textAlign = 'center';
          posCtx.textBaseline = 'middle';
          posCtx.fillStyle = isLast ? (black ? '#f4cca9' : '#9c4d34') : (black ? '#f5efe6' : '#2c221b');
          posCtx.fillText(String(moveNum), x, y);
          posCtx.restore();
        }
      }
      if (state.marks) {
        posCtx.strokeStyle = '#a94729';
        posCtx.lineWidth = 3;
        for (const p of state.marks) {
          if (!Number.isInteger(p) || p < 0 || p >= state.board.length) continue;
          const x = g.margin + (p % g.size) * g.step;
          const y = g.margin + Math.floor(p / g.size) * g.step;
          const r = g.step * .25;
          posCtx.strokeRect(x - r, y - r, r * 2, r * 2);
        }
      }
      if (state.pv && state.pv.length > 0) {
        const drawnPv = new Set();
        for (let idx = 0; idx < state.pv.length; idx += 1) {
          const p = state.pv[idx];
          if (!Number.isInteger(p) || p < 0 || p >= state.board.length) continue;
          if (state.board[p] !== 0 || drawnPv.has(p)) continue;
          drawnPv.add(p);
          const x = g.margin + (p % g.size) * g.step;
          const y = g.margin + Math.floor(p / g.size) * g.step;
          const pvBlack = (idx % 2 === 0 ? state.turn : -state.turn) === 1;
          const sprite = getStoneSprite(g, pvBlack);

          posCtx.save();
          posCtx.globalAlpha = 0.72;
          posCtx.drawImage(sprite.canvas, x - sprite.canvas.width / 2, y - sprite.canvas.height / 2);
          posCtx.restore();

          posCtx.save();
          posCtx.strokeStyle = '#a94729';
          posCtx.lineWidth = 2.2;
          posCtx.beginPath();
          posCtx.arc(x, y, sprite.radius * 0.92, 0, Math.PI * 2);
          posCtx.stroke();

          const seq = String(idx + 1);
          posCtx.font = `500 ${Math.max(10, Math.round(g.step * (idx >= 99 ? 0.32 : idx >= 9 ? 0.38 : 0.44)))}px ${boardFont}`;
          posCtx.textAlign = 'center';
          posCtx.textBaseline = 'middle';
          posCtx.fillStyle = pvBlack ? '#fff8ef' : '#7c3420';
          posCtx.fillText(seq, x, y);
          posCtx.restore();
        }
      }
      if (state.showHeatmap && state.candidates && state.candidates.length > 0) {
        for (const cand of state.candidates) {
          const p = cand.point;
          if (!Number.isInteger(p) || p < 0 || p >= state.board.length || state.board[p] !== 0) continue;
          const x = g.margin + (p % g.size) * g.step;
          const y = g.margin + Math.floor(p / g.size) * g.step;
          const weight = Math.min(1, Math.max(0, cand.weight ?? 0));
          const r = g.step * 0.42;

          posCtx.save();
          posCtx.beginPath();
          posCtx.arc(x, y, r, 0, Math.PI * 2);
          posCtx.fillStyle = `rgba(169, 71, 41, ${0.16 + 0.52 * weight})`;
          posCtx.fill();
          posCtx.restore();

          if (weight >= 0.85) {
            posCtx.save();
            posCtx.strokeStyle = '#a94729';
            posCtx.lineWidth = 2;
            posCtx.beginPath();
            posCtx.arc(x, y, r, 0, Math.PI * 2);
            posCtx.stroke();
            posCtx.restore();
          }

          const pct = Math.round(weight * 100) + "%";
          posCtx.save();
          posCtx.font = `500 ${Math.max(10, Math.round(g.step * 0.36))}px ${boardFont}`;
          posCtx.textAlign = 'center';
          posCtx.textBaseline = 'middle';
          posCtx.fillStyle = weight > 0.5 ? '#fff8ef' : '#7c3420';
          posCtx.fillText(pct, x, y);
          posCtx.restore();
        }
      }
      // 复盘候选独立于普通提示热力图：胜率未知也保留可选点。
      // 展示变化时，其他选点仍可见；被变化棋子占据的选点缩到角上，避免遮住手数。
      for (const cand of state.reviewCandidates) {
        const p = cand.point;
        if (!Number.isInteger(p) || p < 0 || p >= state.board.length) continue;
        const x = g.margin + (p % g.size) * g.step;
        const y = g.margin + Math.floor(p / g.size) * g.step;
        if (state.variationPreview && cand.active) {
          posCtx.save();
          posCtx.beginPath();
          posCtx.arc(x, y, g.step * .46, 0, Math.PI * 2);
          posCtx.strokeStyle = '#a94729';
          posCtx.lineWidth = Math.max(2, g.step * .04);
          posCtx.stroke();
          posCtx.restore();
          continue;
        }
        const occupied = state.board[p] !== EMPTY;
        if (occupied && !state.variationPreview) continue;
        const small = state.variationPreview && occupied;
        const cx = x + (small ? g.step * .21 : 0);
        const cy = y - (small ? g.step * .21 : 0);
        const rate = typeof cand.winrate === 'number' && Number.isFinite(cand.winrate)
          ? Math.min(1, Math.max(0, cand.winrate)) : null;
        const radius = g.step * (small ? .25 : .42);
        posCtx.save();
        posCtx.beginPath();
        posCtx.arc(cx, cy, radius, 0, Math.PI * 2);
        posCtx.fillStyle = rate == null ? 'rgba(106, 91, 75, 0.86)' : `rgba(169, 71, 41, ${0.55 + 0.35 * rate})`;
        posCtx.fill();
        posCtx.font = `500 ${Math.max(9, Math.round(g.step * (small ? .20 : .34)))}px ${boardFont}`;
        posCtx.textAlign = 'center';
        posCtx.textBaseline = 'middle';
        posCtx.fillStyle = '#fff8ef';
        posCtx.fillText(rate == null ? '—' : `${Math.round(rate * 100)}%`, cx, cy);
        posCtx.restore();
      }
      posCtx.restore();
    }

    function renderNow() {
      if (!state || !Number.isInteger(state.size) || state.size < 2 ||
          !Array.isArray(state.board) || state.board.length !== state.size * state.size) return;
      const g = geometry();
      drawBase(g);
      drawPosition(g);

      ctx.save();
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(positionCanvas, 0, 0);

      if (target != null && (pointerInside || focused)) {
        const x = g.margin + (target % g.size) * g.step;
        const y = g.margin + Math.floor(target / g.size) * g.step;
        const canGhost = state.board[target] === EMPTY && !state.ended &&
          state.mode !== 'review' && !(state.mode === 'practice' && !state.awaitingMove);
        if (canGhost) {
          const ghostBlack = state.turn === 1;
          const sprite = getStoneSprite(g, ghostBlack);
          ctx.save();
          ctx.globalAlpha = 0.36;
          ctx.drawImage(sprite.canvas, x - sprite.canvas.width / 2, y - sprite.canvas.height / 2);
          ctx.restore();
        }

        const r = g.step * .43;
        const arm = r * .48;
        ctx.strokeStyle = focused ? '#265a46' : '#47735f';
        ctx.lineWidth = Math.max(2, g.step * .04);
        ctx.lineCap = 'round';
        for (const [dx, dy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
          ctx.beginPath();
          ctx.moveTo(x + dx * arm, y + dy * r);
          ctx.lineTo(x + dx * r, y + dy * r);
          ctx.lineTo(x + dx * r, y + dy * arm);
          ctx.stroke();
        }
      }
      ctx.restore();
      updateLabel();
    }

    function stateKey(next) {
      return [next.size, next.board.join(','), next.last == null ? '' : next.last,
        (next.marks || []).join(','), (next.dead || []).join(','), next.mode || '',
        next.ended ? 1 : 0, next.canPass ? 1 : 0,
        next.turn || 1, (next.pv || []).join(','), (next.movePoints || []).join(','),
        next.showMoveNumbers ? 1 : 0, next.showHeatmap ? 1 : 0,
        JSON.stringify(next.candidates || []), JSON.stringify(next.reviewCandidates || []),
        next.variationPreview ? 1 : 0,
        next.mode === 'practice' ? ((next.practice?.awaitingMove ?? next.awaitingMove) ? 1 : 0) : ''].join('|');
    }

    function redrawIfChanged() {
      const key = state ? `${stateKey(state)}|${target == null ? '' : target}|${focused ? 1 : 0}|${pointerInside ? 1 : 0}|${canvas.width}x${canvas.height}` : '';
      if (key === drawnKey) return;
      drawnKey = key;
      renderNow();
    }

    function setTarget(point) {
      if (target === point) return;
      target = point;
      redrawIfChanged();
    }

    function pointAt(event) {
      if (!state) return null;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      const x = (event.clientX - rect.left) * canvas.width / rect.width;
      const y = (event.clientY - rect.top) * canvas.height / rect.height;
      const g = geometry();
      const col = Math.round((x - g.margin) / g.step);
      const row = Math.round((y - g.margin) / g.step);
      if (col < 0 || col >= g.size || row < 0 || row >= g.size) return null;
      const ix = g.margin + col * g.step;
      const iy = g.margin + row * g.step;
      // Avoid treating the wooden frame and the space beyond the end points as intersections.
      if (Math.abs(x - ix) > g.step * .49 || Math.abs(y - iy) > g.step * .49) return null;
      return row * g.size + col;
    }

    function place(point) {
      if (!state || point == null || point < 0 || point >= state.board.length) return;
      if (state.mode === 'practice' && !state.awaitingMove) return;
      onMove(point);
    }

    function notifyHover(point) {
      if (reportedHover === point) return;
      reportedHover = point;
      if (onHover) onHover(point);
    }

    function onPointerMove(event) {
      pointerInside = true;
      const point = pointAt(event);
      setTarget(point);
      // 触屏点击仍可固定变化，但触摸结束后不能留下悬停预览。
      notifyHover(event.pointerType === 'touch' ? null : point);
    }

    function onPointerLeave() {
      pointerInside = false;
      if (!focused) setTarget(null);
      else redrawIfChanged();
      notifyHover(null);
    }

    function onClick(event) {
      canvas.focus();
      const point = pointAt(event);
      if (point !== null) {
        setTarget(point);
        place(point);
      }
    }

    function onKeyDown(event) {
      if (!state) return;
      const moves = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      if (moves[event.key]) {
        event.preventDefault();
        const start = target == null ? Math.floor(state.size * state.size / 2) : target;
        const col = Math.max(0, Math.min(state.size - 1, start % state.size + moves[event.key][0]));
        const row = Math.max(0, Math.min(state.size - 1, Math.floor(start / state.size) + moves[event.key][1]));
        setTarget(row * state.size + col);
      } else if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        place(target == null ? Math.floor(state.size * state.size / 2) : target);
      }
    }

    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerleave', onPointerLeave);
    canvas.addEventListener('pointercancel', onPointerLeave);
    canvas.addEventListener('click', onClick);
    canvas.addEventListener('keydown', onKeyDown);
    canvas.addEventListener('focus', () => { focused = true; redrawIfChanged(); });
    canvas.addEventListener('blur', () => {
      focused = false; pointerInside = false; setTarget(null); redrawIfChanged(); notifyHover(null);
    });

    return {
      render(next) {
        if (!next || typeof next !== 'object') return;
        const key = stateKey(next);
        const previous = state ? stateKey(state) : null;
        state = {
          size: next.size,
          board: Array.isArray(next.board) ? next.board.slice() : [],
          last: next.last == null ? null : next.last,
          marks: Array.isArray(next.marks) ? next.marks.slice() : [],
          dead: Array.isArray(next.dead) ? next.dead.slice() : [],
          mode: next.mode || 'play',
          ended: Boolean(next.ended),
          canPass: Boolean(next.canPass),
          turn: next.turn === -1 ? -1 : 1,
          pv: Array.isArray(next.pv) ? next.pv.slice() : [],
          movePoints: Array.isArray(next.movePoints) ? next.movePoints.slice() : [],
          showMoveNumbers: Boolean(next.showMoveNumbers),
          showHeatmap: Boolean(next.showHeatmap),
          candidates: Array.isArray(next.candidates) ? next.candidates.slice() : [],
          reviewCandidates: Array.isArray(next.reviewCandidates) ? next.reviewCandidates.slice() : [],
          variationPreview: Boolean(next.variationPreview),
          awaitingMove: Boolean(next.practice?.awaitingMove)
        };
        if (key !== previous) drawnKey = '';
        if (target != null && target >= state.size * state.size) target = null;
        redrawIfChanged();
      },
      resetHover() { reportedHover = null; }
    };
  }

  global.createQixiBoard = createQixiBoard;
}(window));
