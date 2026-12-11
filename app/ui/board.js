/* Canvas Go board renderer and input adapter. Load as a classic script. */
(function (global) {
  'use strict';

  const COLUMNS = 'ABCDEFGHJKLMNOPQRST';
  const EMPTY = 0;
  const VALID_STYLES = new Set(['kaya', 'rosewood', 'porcelain', 'marble', 'lacquer']);

  function seededRand(seed) {
    let s = seed % 2147483647;
    return () => {
      s = (s * 16807) % 2147483647;
      return (s - 1) / 2147483646;
    };
  }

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

    function currentStyle() {
      return VALID_STYLES.has(state?.boardStyle) ? state.boardStyle : 'kaya';
    }

    function drawGridAndStars(g, lineColor, labelColor, starColor, starMode) {
      const end = g.margin + g.span;
      base.strokeStyle = lineColor;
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
      base.fillStyle = labelColor;
      for (let i = 0; i < g.size; i += 1) {
        const p = g.margin + i * g.step;
        base.fillText(COLUMNS[i], p, g.margin - 34);
        base.fillText(COLUMNS[i], p, end + 34);
        base.fillText(String(g.size - i), g.margin - 37, p);
        base.fillText(String(g.size - i), end + 37, p);
      }

      const center = Math.floor(g.size / 2);
      const stars = g.size === 19
        ? [3, 9, 15].flatMap(x => [3, 9, 15].map(y => [x, y]))
        : g.size === 15
          ? [[3, 3], [11, 3], [7, 7], [3, 11], [11, 11]]
          : [[2, 2], [6, 2], [4, 4], [2, 6], [6, 6]];
      const sr = g.size === 19 ? 5.9 : 7.0;
      for (const [x, y] of stars) {
        const cx = g.margin + x * g.step;
        const cy = g.margin + y * g.step;
        const isCenter = x === center && y === center;
        if (starMode === 'ring' && isCenter) {
          base.strokeStyle = starColor;
          base.lineWidth = 2.4;
          base.beginPath();
          base.arc(cx, cy, sr * 1.45, 0, Math.PI * 2);
          base.stroke();
          base.fillStyle = starColor;
          base.beginPath();
          base.arc(cx, cy, sr * 0.65, 0, Math.PI * 2);
          base.fill();
        } else if (starMode === 'diamond') {
          const s = isCenter ? sr * 1.35 : sr * 1.05;
          base.fillStyle = starColor;
          base.beginPath();
          base.moveTo(cx, cy - s);
          base.lineTo(cx + s, cy);
          base.lineTo(cx, cy + s);
          base.lineTo(cx - s, cy);
          base.closePath();
          base.fill();
        } else if (starMode === 'petal') {
          base.fillStyle = starColor;
          base.beginPath();
          base.arc(cx, cy, isCenter ? sr * 1.05 : sr * 0.85, 0, Math.PI * 2);
          base.fill();
          if (isCenter) {
            base.strokeStyle = 'rgba(31,78,140,0.45)';
            base.lineWidth = 2.0;
            base.beginPath();
            base.arc(cx, cy, sr * 1.65, 0, Math.PI * 2);
            base.stroke();
          }
        } else {
          base.fillStyle = starColor;
          base.beginPath();
          base.arc(cx, cy, sr, 0, Math.PI * 2);
          base.fill();
        }
      }
    }

    function drawBase(g) {
      const styleKey = currentStyle();
      const key = `${styleKey}:${g.size}:${g.width}:${canvas.height}`;
      if (baseKey === key) return;
      baseCanvas.width = g.width;
      baseCanvas.height = canvas.height;
      baseKey = key;
      const width = g.width;
      base.clearRect(0, 0, width, canvas.height);

      if (styleKey === 'rosewood') {
        const wood = base.createLinearGradient(0, 0, width, width);
        wood.addColorStop(0, '#7c4734');
        wood.addColorStop(.52, '#693728');
        wood.addColorStop(1, '#552a1e');
        base.fillStyle = wood;
        base.fillRect(0, 0, width, canvas.height);
        for (let i = 0; i < 120; i += 1) {
          const y = i * (width / 118);
          base.beginPath();
          base.moveTo(0, y);
          base.bezierCurveTo(width * .35, y + Math.sin(i * 3.1) * 22,
            width * .65, y - Math.cos(i * 2.7) * 22, width, y);
          base.lineWidth = i % 6 === 0 ? 2.4 : 1.1;
          base.strokeStyle = i % 2 === 0 ? 'rgba(38,14,8,0.18)' : 'rgba(214,158,108,0.08)';
          base.stroke();
        }
        base.strokeStyle = 'rgba(219,179,115,0.68)';
        base.lineWidth = 3.2;
        base.strokeRect(14, 14, width - 28, width - 28);
        base.lineWidth = 1.5;
        base.strokeRect(24, 24, width - 48, width - 48);
        const corners = [[24, 24, 1, 1], [width - 24, 24, -1, 1], [24, width - 24, 1, -1], [width - 24, width - 24, -1, -1]];
        base.lineWidth = 2.2;
        for (const [cx, cy, sx, sy] of corners) {
          base.beginPath();
          base.moveTo(cx, cy + sy * 34);
          base.lineTo(cx + sx * 18, cy + sy * 34);
          base.lineTo(cx + sx * 18, cy + sy * 18);
          base.lineTo(cx + sx * 34, cy + sy * 18);
          base.lineTo(cx + sx * 34, cy);
          base.stroke();
        }
        drawGridAndStars(g, 'rgba(229,192,134,0.74)', 'rgba(235,204,152,0.9)', '#e6c387', 'ring');
      } else if (styleKey === 'porcelain') {
        const glaze = base.createRadialGradient(width * .28, width * .24, width * .05, width * .5, width * .5, width * .85);
        glaze.addColorStop(0, '#fbfdff');
        glaze.addColorStop(.55, '#edf3f8');
        glaze.addColorStop(1, '#dbe6f0');
        base.fillStyle = glaze;
        base.fillRect(0, 0, width, canvas.height);
        const sheen = base.createLinearGradient(0, 0, width, width);
        sheen.addColorStop(0, 'rgba(255,255,255,0.45)');
        sheen.addColorStop(.35, 'rgba(255,255,255,0)');
        sheen.addColorStop(.6, 'rgba(180,206,232,0.12)');
        sheen.addColorStop(1, 'rgba(255,255,255,0.22)');
        base.fillStyle = sheen;
        base.fillRect(0, 0, width, canvas.height);
        base.strokeStyle = '#1f4e8c';
        base.lineWidth = 4.2;
        base.strokeRect(14, 14, width - 28, width - 28);
        base.strokeStyle = 'rgba(31,78,140,0.45)';
        base.lineWidth = 1.6;
        base.strokeRect(24, 24, width - 48, width - 48);
        base.fillStyle = 'rgba(31,78,140,0.42)';
        for (let p = 44; p <= width - 44; p += 24) {
          for (const [bx, by] of [[p, 19], [p, width - 19], [19, p], [width - 19, p]]) {
            base.beginPath();
            base.arc(bx, by, 1.8, 0, Math.PI * 2);
            base.fill();
          }
        }
        const corners = [[28, 28, 1, 1], [width - 28, 28, -1, 1], [28, width - 28, 1, -1], [width - 28, width - 28, -1, -1]];
        base.strokeStyle = 'rgba(31,78,140,0.65)';
        base.lineWidth = 2.0;
        for (const [cx, cy, sx, sy] of corners) {
          base.beginPath();
          base.moveTo(cx, cy + sy * 38);
          base.quadraticCurveTo(cx + sx * 15, cy + sy * 32, cx + sx * 21, cy + sy * 21);
          base.quadraticCurveTo(cx + sx * 32, cy + sy * 15, cx + sx * 38, cy);
          base.stroke();
          base.beginPath();
          base.arc(cx + sx * 13, cy + sy * 13, 4.4, 0, Math.PI * 2);
          base.fillStyle = 'rgba(31,78,140,0.55)';
          base.fill();
        }
        drawGridAndStars(g, 'rgba(30,74,132,0.72)', '#1f4b85', '#1f4e8c', 'petal');
      } else if (styleKey === 'marble') {
        const stone = base.createLinearGradient(0, 0, width, width);
        stone.addColorStop(0, '#f5f4f0');
        stone.addColorStop(.5, '#ebeae4');
        stone.addColorStop(1, '#e0dfd8');
        base.fillStyle = stone;
        base.fillRect(0, 0, width, canvas.height);
        const rand = seededRand(2026);
        for (let i = 0; i < 14; i += 1) {
          const rx = rand() * width, ry = rand() * width, rr = 130 + rand() * 220;
          const cloud = base.createRadialGradient(rx, ry, 8, rx, ry, rr);
          cloud.addColorStop(0, i % 2 === 0 ? 'rgba(165,168,172,0.10)' : 'rgba(212,188,136,0.08)');
          cloud.addColorStop(1, 'rgba(255,255,255,0)');
          base.fillStyle = cloud;
          base.fillRect(0, 0, width, canvas.height);
        }
        const drawVein = (x0, y0, angle, steps, lw, color, depth) => {
          let x = x0, y = y0, a = angle;
          base.beginPath();
          base.moveTo(x, y);
          for (let i = 0; i < steps; i += 1) {
            a += (rand() - 0.5) * 0.45;
            x += Math.cos(a) * 30;
            y += Math.sin(a) * 30;
            base.lineTo(x, y);
            if (depth > 0 && rand() < 0.14) {
              base.strokeStyle = color;
              base.lineWidth = lw;
              base.stroke();
              drawVein(x, y, a + (rand() > 0.5 ? 0.55 : -0.55), Math.floor(steps * 0.45), lw * 0.6, color, depth - 1);
              base.beginPath();
              base.moveTo(x, y);
            }
          }
          base.strokeStyle = color;
          base.lineWidth = lw;
          base.stroke();
        };
        drawVein(0, width * .22, 0.32, 42, 3.2, 'rgba(130,134,140,0.22)', 2);
        drawVein(width * .15, 0, 1.15, 38, 2.0, 'rgba(196,162,92,0.30)', 1);
        drawVein(width * .65, 0, 1.85, 36, 2.8, 'rgba(120,124,132,0.18)', 2);
        drawVein(0, width * .78, -0.25, 36, 1.9, 'rgba(198,164,96,0.28)', 1);
        const metal = base.createLinearGradient(0, 0, width, width);
        metal.addColorStop(0, '#d8bd84');
        metal.addColorStop(.25, '#f2e1b6');
        metal.addColorStop(.5, '#b69454');
        metal.addColorStop(.75, '#ebd7a4');
        metal.addColorStop(1, '#9e7e42');
        base.strokeStyle = metal;
        base.lineWidth = 12;
        base.strokeRect(6, 6, width - 12, width - 12);
        base.strokeStyle = 'rgba(90,74,44,0.45)';
        base.lineWidth = 1.5;
        base.strokeRect(13, 13, width - 26, width - 26);
        drawGridAndStars(g, '#5b5c5e', '#595246', '#a88746', 'diamond');
      } else if (styleKey === 'lacquer') {
        const bg = base.createLinearGradient(0, 0, width, width);
        bg.addColorStop(0, '#242120');
        bg.addColorStop(.45, '#171515');
        bg.addColorStop(1, '#110f0f');
        base.fillStyle = bg;
        base.fillRect(0, 0, width, canvas.height);
        const sheen = base.createLinearGradient(0, 0, width * .8, width * .7);
        sheen.addColorStop(0, 'rgba(255,240,215,0.08)');
        sheen.addColorStop(.4, 'rgba(255,240,215,0)');
        sheen.addColorStop(1, 'rgba(218,172,96,0.05)');
        base.fillStyle = sheen;
        base.fillRect(0, 0, width, canvas.height);
        const rand = seededRand(888);
        for (let i = 0; i < 650; i += 1) {
          const gx = rand() * width, gy = rand() * width;
          const alpha = 0.05 + rand() * 0.16;
          base.fillStyle = i % 5 === 0 ? `rgba(242,208,132,${alpha})` : `rgba(196,154,78,${alpha * 0.7})`;
          base.fillRect(gx, gy, 2.2, 2.2);
        }
        base.strokeStyle = '#8f2c24';
        base.lineWidth = 9;
        base.strokeRect(10, 10, width - 20, width - 20);
        base.strokeStyle = '#d4ae62';
        base.lineWidth = 2.4;
        base.strokeRect(16, 16, width - 32, width - 32);
        base.strokeStyle = 'rgba(212,174,98,0.45)';
        base.lineWidth = 1.4;
        base.strokeRect(24, 24, width - 48, width - 48);
        drawGridAndStars(g, 'rgba(216,178,104,0.68)', 'rgba(228,194,126,0.86)', '#e3c27a', 'ring');
      } else {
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
        drawGridAndStars(g, '#694d34', '#66482e', '#624730', 'dot');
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
      const styleKey = currentStyle();
      const radius = g.step * .442;
      const blur = g.size === 19 ? 4 : 8;
      const offsetY = g.size === 19 ? 3 : 5;
      const key = `${styleKey}:${g.size}:${radius}:${black ? 1 : 0}`;
      if (stoneSprites[key]) return stoneSprites[key];

      const pad = Math.ceil(blur + Math.abs(offsetY) + 3);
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
      if (black) {
        if (styleKey === 'porcelain') {
          face.addColorStop(0, '#4a678f'); face.addColorStop(.52, '#192d4a'); face.addColorStop(1, '#0d1829');
        } else if (styleKey === 'marble') {
          face.addColorStop(0, '#6c6f75'); face.addColorStop(.40, '#26282c'); face.addColorStop(1, '#0f1012');
        } else if (styleKey === 'lacquer') {
          face.addColorStop(0, '#5e5852'); face.addColorStop(.58, '#242120'); face.addColorStop(1, '#121010');
        } else if (styleKey === 'rosewood') {
          face.addColorStop(0, '#46504b'); face.addColorStop(.60, '#1f2422'); face.addColorStop(1, '#101714');
        } else {
          face.addColorStop(0, '#4a453e'); face.addColorStop(.76, '#2b2926'); face.addColorStop(1, '#1b1a18');
        }
      } else {
        if (styleKey === 'porcelain') {
          face.addColorStop(0, '#ffffff'); face.addColorStop(.70, '#eef5fc'); face.addColorStop(1, '#c4d7ea');
        } else if (styleKey === 'marble') {
          face.addColorStop(0, '#ffffff'); face.addColorStop(.68, '#f4f1ea'); face.addColorStop(1, '#d1c9ba');
        } else if (styleKey === 'lacquer') {
          face.addColorStop(0, '#fffdf6'); face.addColorStop(.70, '#f3e9d2'); face.addColorStop(1, '#ceb98f');
        } else {
          face.addColorStop(0, '#fffbf0'); face.addColorStop(.76, '#f6eddf'); face.addColorStop(1, '#dfd0b8');
        }
      }
      sCtx.shadowColor = styleKey === 'lacquer' ? 'rgba(0,0,0,0.65)' : '#321b1271';
      sCtx.shadowBlur = blur;
      sCtx.shadowOffsetY = offsetY;
      sCtx.beginPath();
      sCtx.arc(cx, cy, radius, 0, Math.PI * 2);
      sCtx.fillStyle = face;
      sCtx.fill();
      sCtx.shadowBlur = 0;
      sCtx.shadowOffsetY = 0;
      if (black && styleKey === 'lacquer') {
        sCtx.strokeStyle = 'rgba(222,186,112,0.62)';
        sCtx.lineWidth = Math.max(1.4, radius * 0.06);
        sCtx.stroke();
      } else if (!black && (styleKey === 'porcelain' || styleKey === 'marble')) {
        sCtx.strokeStyle = styleKey === 'porcelain' ? 'rgba(31,78,140,0.38)' : 'rgba(120,112,98,0.32)';
        sCtx.lineWidth = 1.2;
        sCtx.stroke();
      }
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
      return [next.boardStyle || 'kaya', next.size, next.board.join(','), next.last == null ? '' : next.last,
        (next.marks || []).join(','), (next.dead || []).join(','), next.mode || '',
        next.ended ? 1 : 0, next.canPass ? 1 : 0,
        next.turn || 1, (next.pv || []).join(','), (next.movePoints || []).join(','),
        next.showMoveNumbers ? 1 : 0, next.showHeatmap ? 1 : 0,
        JSON.stringify(next.candidates || []), JSON.stringify(next.reviewCandidates || []),
        next.variationPreview ? 1 : 0,
        next.mode === 'practice' ? ((next.practice?.awaitingMove ?? next.awaitingMove) ? 1 : 0) : ''].join('|');
    }

    function redrawIfChanged() {
      const key = state ? `${state.boardStyle || 'kaya'}|${stateKey(state)}|${target == null ? '' : target}|${focused ? 1 : 0}|${pointerInside ? 1 : 0}|${canvas.width}x${canvas.height}` : '';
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
          awaitingMove: Boolean(next.practice?.awaitingMove),
          boardStyle: next.boardStyle || 'kaya'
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
