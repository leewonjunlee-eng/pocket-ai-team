/*
 * Hermes Office — cast layer (t_c33321c3, 방 통합판)
 *
 * Pixel Agents 전신 스프라이트(16x32, 7열 3행)로 에이전트 8명을 그린다.
 * 캐릭터 원본: pixel-agents-hq/pixel-agents @ 2c7ac9ff3e3ac903fe154350688620f06fe91483
 *              webview-ui/public/assets/characters/char_0..5.png (MIT, cast/NOTICE.md 참고)
 *
 * 이 파일은 상태를 판정하지 않는다. office-core가 판정한 상태 문자열만 받아 그린다.
 * Hermes 총괄석은 건드리지 않는다(mount('hermes')는 null을 돌려준다).
 *
 * 시트 구조: 112x96 = 7 프레임 x 16px, 3 방향 행 x 32px
 *   행: 0=down(정면), 1=up, 2=right
 *   열: walk1, walk2, walk3, type1, type2, read1, read2
 *   타이핑 프레임 간격 0.3초, 타이핑 중 6px 아래로 앉음
 *
 * 로고: 책상 모니터에 한 번만 붙인다. 파일명은 mount의 opts.logo 또는 handle.setLogo(file)로
 * 받는다(오피스 UI가 office-icons/manifest.json 검증 결과를 넘긴다). opts가 없으면 LOGOS 기본표.
 */
(function (root, factory) {
  'use strict';
  var api = factory(root);
  if (typeof module === 'object' && module.exports) { module.exports = api; }
  if (root && root.document) { root.HermesOfficeCast = api; }
})(typeof window !== 'undefined' ? window : globalThis, function (root) {
  'use strict';

  const VERSION = '20261223-room1';

  const SHEET = Object.freeze({ width: 112, height: 96, frameW: 16, frameH: 32, cols: 7, rows: 3 });
  const ROW = Object.freeze({ down: 0, up: 1, right: 2 });
  const COL = Object.freeze({ walk1: 0, walk2: 1, walk3: 2, type1: 3, type2: 4, read1: 5, read2: 6 });
  const TYPE_FRAME_MS = 300;
  const SIT_OFFSET = 6;
  const HEAD_BOTTOM_ROW = 18;

  const SCENE_W = 32;
  const CHAR_X = 8;
  const DESK_H = 8;
  const HAND_FALLBACK_ROW = 24;
  const HAND_MAX_SPAN = 12;

  const CAST = Object.freeze({
    'claude':      Object.freeze({ sheet: 0 }),
    'codex':       Object.freeze({ sheet: 1 }),
    'free':        Object.freeze({ sheet: 2 }),
    'pickle':      Object.freeze({ sheet: 3 }),
    'muse':        Object.freeze({ sheet: 4 }),
    'gemini':      Object.freeze({ sheet: 5 }),
    'claude-duet': Object.freeze({ sheet: 0, variant: 'duet' }),
    'bird':        Object.freeze({ sheet: 4, variant: 'bird' })
  });

  const VARIANTS = Object.freeze({
    duet: Object.freeze({ hair: { hue: 280, satMin: 0.35 }, clothes: { hue: 12, satMin: 0.55 }, exact: {} }),
    bird: Object.freeze({ hair: { hue: 45, satMin: 0.5 }, clothes: { hue: 198, satMin: 0.5 }, exact: {} })
  });

  // 기본표(단독 미리보기용). 오피스 화면은 매니페스트 값을 setLogo로 넘긴다.
  const LOGOS = Object.freeze({
    'claude': 'claude.png',
    'pickle': 'pickle.png',
    'claude-duet': 'claude-duet.png',
    'gemini': 'gemini.png',
    'bird': 'bird.png'
  });
  const LOGO_FILE_RE = /^[a-z0-9][a-z0-9-]{0,40}\.(png|webp)$/;

  const AGENT_ALIASES = Object.freeze({
    'duet': 'claude-duet',
    'claudeduet': 'claude-duet',
    'openrouter': 'free',
    'openrouter-free': 'free',
    'meta-muse': 'muse'
  });

  // office-core가 내는 판정 결과만 받는다. 모르는 값은 unknown(타이핑 안 함).
  const STATE_ALIASES = Object.freeze({
    working: ['working', '작업 중', '실제 작업 중'],
    waiting: ['waiting', 'queued', 'delivered', '전달 대기', '대기', '착수 대기'],
    done: ['done', 'done-unsynced', 'done_unsynced', '완료', '완료 · 보드 미반영'],
    help: ['help', 'needs-help', 'needs_help', '도움 필요'],
    rest: ['rest', 'resting', '휴식'],
    unknown: ['unknown', 'unconfirmed', 'stale', 'offline', '연결 미확인', '미확인', '활동 미확인']
  });

  const PROTECT = Object.freeze({
    outlineMaxL: 0.16,
    whiteMinL: 0.86, whiteMaxS: 0.12,
    skinHue: [5, 48], skinSat: [0.18, 0.9], skinL: [0.5, 0.92]
  });

  const PAL = Object.freeze({
    chair: '#6b4a3a', chairEdge: '#3e2a20',
    deskEdge: '#d9a56f', deskTop: '#b9824f', deskShadow: '#5a3a22', deskFront: '#8c5c36',
    monitor: '#2f3542', monitorEdge: '#1c2029', glow: '#8fd3ff',
    ledOn: '#5ee08a', ledOff: '#151a22'
  });

  // ---------- 순수 함수 ----------

  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }

  function normalizeAgentId(name) {
    const k = String(name == null ? '' : name).trim().toLowerCase().replace(/[\s_]+/g, '-');
    return AGENT_ALIASES[k] || AGENT_ALIASES[k.replace(/-/g, '')] || k;
  }

  function normalizeState(s) {
    const k = String(s == null ? '' : s).trim().toLowerCase();
    for (const canon of Object.keys(STATE_ALIASES)) {
      if (STATE_ALIASES[canon].indexOf(k) !== -1) { return canon; }
    }
    return 'unknown';
  }

  function frameRect(row, col) {
    if (row < 0 || row >= SHEET.rows || col < 0 || col >= SHEET.cols) { throw new RangeError('frame out of sheet'); }
    return { sx: col * SHEET.frameW, sy: row * SHEET.frameH, w: SHEET.frameW, h: SHEET.frameH };
  }

  // 실제 작업 중이고 움직임 줄이기가 꺼져 있을 때만 type1/type2를 번갈아 쓴다.
  function pickFrame(state, tick, reducedMotion) {
    if (state === 'working' && !reducedMotion) { return (tick & 1) ? COL.type2 : COL.type1; }
    return COL.type1;
  }

  function rgbToHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    const l = (max + min) / 2;
    let h = 0, s = 0;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === r) { h = (g - b) / d + (g < b ? 6 : 0); }
      else if (max === g) { h = (b - r) / d + 2; }
      else { h = (r - g) / d + 4; }
      h *= 60;
    }
    return [h, s, l];
  }

  function hslToRgb(h, s, l) {
    h = (((h % 360) + 360) % 360) / 360;
    if (s === 0) { const v = Math.round(l * 255); return [v, v, v]; }
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    function f(t) {
      if (t < 0) { t += 1; }
      if (t > 1) { t -= 1; }
      if (t < 1 / 6) { return p + (q - p) * 6 * t; }
      if (t < 1 / 2) { return q; }
      if (t < 2 / 3) { return p + (q - p) * (2 / 3 - t) * 6; }
      return p;
    }
    return [Math.round(f(h + 1 / 3) * 255), Math.round(f(h) * 255), Math.round(f(h - 1 / 3) * 255)];
  }

  function toHex(r, g, b) {
    return '#' + [r, g, b].map(function (v) { return v.toString(16).padStart(2, '0'); }).join('');
  }

  function classifyPixel(r, g, b, a, frameY) {
    if (a < 16) { return 'empty'; }
    const hsl = rgbToHsl(r, g, b);
    const P = PROTECT;
    if (hsl[2] <= P.outlineMaxL) { return 'outline'; }
    if (hsl[2] >= P.whiteMinL && hsl[1] <= P.whiteMaxS) { return 'white'; }
    if (hsl[0] >= P.skinHue[0] && hsl[0] <= P.skinHue[1] &&
        hsl[1] >= P.skinSat[0] && hsl[1] <= P.skinSat[1] &&
        hsl[2] >= P.skinL[0] && hsl[2] <= P.skinL[1]) { return 'skin'; }
    return frameY < HEAD_BOTTOM_ROW ? 'hair' : 'clothes';
  }

  function applyTone(r, g, b, tone) {
    const hsl = rgbToHsl(r, g, b);
    const s = clamp(Math.max(hsl[1] * (tone.satMul == null ? 1 : tone.satMul), tone.satMin || 0), 0, 1);
    const l = clamp(hsl[2] * (tone.lightMul == null ? 1 : tone.lightMul), 0, 1);
    return hslToRgb(tone.hue, s, l);
  }

  function recolorPixels(data, width, height, variant) {
    const counts = { empty: 0, outline: 0, white: 0, skin: 0, hair: 0, clothes: 0, exact: 0, changed: 0 };
    const exact = (variant && variant.exact) || {};
    for (let y = 0; y < height; y++) {
      const fy = y % SHEET.frameH;
      for (let x = 0; x < width; x++) {
        const i = (y * width + x) * 4;
        const r = data[i], g = data[i + 1], b = data[i + 2], a = data[i + 3];
        if (a < 16) { counts.empty++; continue; }
        const hex = toHex(r, g, b);
        if (Object.prototype.hasOwnProperty.call(exact, hex)) {
          const t = String(exact[hex]);
          data[i] = parseInt(t.slice(1, 3), 16); data[i + 1] = parseInt(t.slice(3, 5), 16); data[i + 2] = parseInt(t.slice(5, 7), 16);
          counts.exact++; counts.changed++;
          continue;
        }
        const cls = classifyPixel(r, g, b, a, fy);
        counts[cls]++;
        const tone = (cls === 'hair' || cls === 'clothes') ? variant && variant[cls] : null;
        if (!tone) { continue; }
        const out = applyTone(r, g, b, tone);
        if (out[0] !== r || out[1] !== g || out[2] !== b) { counts.changed++; }
        data[i] = out[0]; data[i + 1] = out[1]; data[i + 2] = out[2];
      }
    }
    return counts;
  }

  function detectHandRows(data, width, row) {
    const r0 = row == null ? ROW.down : row;
    let min = -1, max = -1;
    for (let y = 0; y < SHEET.frameH; y++) {
      for (let x = 0; x < SHEET.frameW; x++) {
        const sy = r0 * SHEET.frameH + y;
        const ia = (sy * width + COL.type1 * SHEET.frameW + x) * 4;
        const ib = (sy * width + COL.type2 * SHEET.frameW + x) * 4;
        if (data[ia] !== data[ib] || data[ia + 1] !== data[ib + 1] || data[ia + 2] !== data[ib + 2] || data[ia + 3] !== data[ib + 3]) {
          if (min < 0) { min = y; }
          max = y;
          break;
        }
      }
    }
    return min < 0 ? null : { min: min, max: max };
  }

  function firstOpaqueRow(data, width, row, col) {
    for (let y = 0; y < SHEET.frameH; y++) {
      for (let x = 0; x < SHEET.frameW; x++) {
        const i = ((row * SHEET.frameH + y) * width + col * SHEET.frameW + x) * 4;
        if (data[i + 3] >= 16) { return y; }
      }
    }
    return null;
  }

  function sceneMetrics(hands, headTop) {
    const reliable = !!hands && (hands.max - hands.min) <= HAND_MAX_SPAN && hands.max >= 10;
    const handBottom = reliable ? hands.max : HAND_FALLBACK_ROW;
    const deskAbs = clamp(handBottom + SIT_OFFSET + 1, 20, SHEET.frameH + SIT_OFFSET - 4);
    const cropTop = clamp((headTop == null ? 0 : headTop) + SIT_OFFSET - 2, 0, deskAbs - 12);
    const deskTop = deskAbs - cropTop;
    return {
      width: SCENE_W,
      height: deskTop + DESK_H,
      charX: CHAR_X,
      charY: SIT_OFFSET - cropTop,
      deskTop: deskTop,
      cropTop: cropTop,
      handsDetected: reliable
    };
  }

  function monitorRect(m) { return { x: 25, y: m.deskTop - 9, w: 7, h: 8 }; }
  function logoRect(m) { const mon = monitorRect(m); return { x: mon.x + 1, y: mon.y + 1, w: 5, h: 5 }; }

  function fill(ctx, color, x, y, w, h) {
    if (w <= 0 || h <= 0) { return; }
    ctx.fillStyle = color;
    ctx.fillRect(x, y, w, h);
  }

  // 상태가 바뀌어도 캐릭터 색은 그대로(필터·투명도 없음). 작업 중일 때만 프레임이 바뀐다.
  function drawScene(ctx, sheet, m, col, state) {
    const W = m.width, H = m.height;
    ctx.clearRect(0, 0, W, H);
    ctx.imageSmoothingEnabled = false;

    const chairTop = Math.max(0, m.charY + HEAD_BOTTOM_ROW - 4);
    if (chairTop < m.deskTop) {
      fill(ctx, PAL.chairEdge, m.charX, chairTop, SHEET.frameW, m.deskTop - chairTop);
      fill(ctx, PAL.chair, m.charX + 1, chairTop + 1, SHEET.frameW - 2, m.deskTop - chairTop - 1);
    }

    const fr = frameRect(ROW.down, col);
    ctx.drawImage(sheet, fr.sx, fr.sy, fr.w, fr.h, m.charX, m.charY, fr.w, fr.h);

    const mon = monitorRect(m);
    fill(ctx, PAL.monitorEdge, mon.x, mon.y, mon.w, mon.h);
    fill(ctx, PAL.monitor, mon.x + 1, mon.y + 1, mon.w - 2, mon.h - 3);
    fill(ctx, PAL.monitorEdge, mon.x + 3, mon.y + mon.h, 1, m.deskTop - (mon.y + mon.h));
    if (state === 'working') { fill(ctx, PAL.glow, mon.x - 1, mon.y + 1, 1, mon.h - 3); }
    fill(ctx, state === 'working' ? PAL.ledOn : PAL.ledOff, mon.x + mon.w - 2, mon.y + mon.h - 2, 1, 1);

    fill(ctx, PAL.deskEdge, 0, m.deskTop, W, 1);
    fill(ctx, PAL.deskTop, 0, m.deskTop + 1, W, 2);
    fill(ctx, PAL.deskShadow, 0, m.deskTop + 3, W, 1);
    fill(ctx, PAL.deskFront, 0, m.deskTop + 4, W, H - m.deskTop - 4);
  }

  function withVersion(url, version) {
    const v = encodeURIComponent(version || VERSION);
    return url + (url.indexOf('?') === -1 ? '?' : '&') + 'v=' + v;
  }

  function isSameOrigin(url, pageHref) {
    try { return new URL(url, pageHref).origin === new URL(pageHref).origin; }
    catch (e) { return false; }
  }

  // ---------- 브라우저 부분 ----------

  const doc = root && root.document ? root.document : null;
  const scriptSrc = doc && doc.currentScript && doc.currentScript.src ? doc.currentScript.src : '';
  const scriptDir = scriptSrc ? scriptSrc.slice(0, scriptSrc.lastIndexOf('/') + 1) : '';

  const config = {
    castBaseUrl: scriptDir + 'cast/',
    logoBaseUrl: scriptDir + 'office-icons/',
    reducedMotion: null
  };

  const sheetCache = new Map();
  const handles = new Set();
  let timer = null;
  let tick = 0;
  const mql = root && root.matchMedia ? root.matchMedia('(prefers-reduced-motion: reduce)') : null;

  function configure(opts) {
    opts = opts || {};
    ['castBaseUrl', 'logoBaseUrl'].forEach(function (k) {
      if (typeof opts[k] === 'string') { config[k] = opts[k].replace(/\/?$/, '/'); }
    });
    if ('reducedMotion' in opts) { config.reducedMotion = opts.reducedMotion; }
    refreshAll();
  }

  function isReducedMotion() {
    if (config.reducedMotion !== null && config.reducedMotion !== undefined) { return !!config.reducedMotion; }
    return !!(mql && mql.matches);
  }

  function shouldAnimate(h) { return h.ready && h.state === 'working' && !isReducedMotion(); }

  function syncTimer() {
    let any = false;
    handles.forEach(function (h) { if (shouldAnimate(h)) { any = true; } });
    const hidden = !!(doc && doc.hidden);
    if (any && !hidden && timer === null) {
      timer = root.setInterval(onTick, TYPE_FRAME_MS);
    } else if ((!any || hidden) && timer !== null) {
      root.clearInterval(timer);
      timer = null;
    }
  }

  function onTick() {
    tick = (tick + 1) & 1;
    handles.forEach(function (h) { if (shouldAnimate(h)) { render(h); } });
  }

  function render(h) {
    if (!h.ready || h.destroyed) { return; }
    const ctx = h.canvas.getContext('2d');
    drawScene(ctx, h.sheet.canvas, h.sheet.metrics, pickFrame(h.state, tick, isReducedMotion()), h.state);
  }

  function refreshAll() {
    handles.forEach(render);
    syncTimer();
  }

  function loadSheet(index, variantName) {
    const key = index + ':' + (variantName || '');
    if (sheetCache.has(key)) { return sheetCache.get(key); }
    const src = withVersion(config.castBaseUrl + 'char_' + index + '.png');
    const p = new Promise(function (resolve, reject) {
      if (root.location && !isSameOrigin(src, root.location.href)) { reject(new Error('cross-origin sheet blocked')); return; }
      const img = new root.Image();
      img.decoding = 'async';
      img.onload = function () {
        try {
          if (img.naturalWidth !== SHEET.width || img.naturalHeight !== SHEET.height) {
            throw new Error('unexpected sheet size ' + img.naturalWidth + 'x' + img.naturalHeight);
          }
          const c = doc.createElement('canvas');
          c.width = SHEET.width; c.height = SHEET.height;
          const ctx = c.getContext('2d', { willReadFrequently: true });
          ctx.drawImage(img, 0, 0);
          const id = ctx.getImageData(0, 0, SHEET.width, SHEET.height);
          const hands = detectHandRows(id.data, SHEET.width, ROW.down);
          const headTop = firstOpaqueRow(id.data, SHEET.width, ROW.down, COL.type1);
          let recolor = null;
          if (variantName) {
            const v = VARIANTS[variantName];
            if (!v) { throw new Error('unknown variant ' + variantName); }
            recolor = recolorPixels(id.data, SHEET.width, SHEET.height, v);
            ctx.putImageData(id, 0, 0);
          }
          resolve({ canvas: c, metrics: sceneMetrics(hands, headTop), hands: hands, recolor: recolor });
        } catch (e) { reject(e); }
      };
      img.onerror = function () { reject(new Error('sheet load failed: char_' + index)); };
      img.src = src;
    });
    sheetCache.set(key, p);
    return p;
  }

  function placeLogo(h) {
    if (!h.logo || !h.sheet) { return; }
    const m = h.sheet.metrics, r = logoRect(m);
    h.logo.style.left = (r.x / m.width * 100) + '%';
    h.logo.style.top = (r.y / m.height * 100) + '%';
    h.logo.style.width = (r.w / m.width * 100) + '%';
    h.logo.style.height = (r.h / m.height * 100) + '%';
  }

  // 로고 파일을 바꾼다(null이면 로고 없음). 같은 출처·검증된 파일명만 허용.
  function setLogo(h, file) {
    if (h.destroyed) { return; }
    if (h.logo) { h.logo.remove(); h.logo = null; }
    h.wrap.classList.add('ho-cast--no-logo');
    if (typeof file !== 'string' || !LOGO_FILE_RE.test(file)) { return; }
    const logoSrc = withVersion(config.logoBaseUrl + file);
    if (root.location && !isSameOrigin(logoSrc, root.location.href)) { return; }
    const img = doc.createElement('img');
    img.className = 'ho-cast__logo';
    img.alt = '';
    img.decoding = 'async';
    img.addEventListener('error', function () {
      if (h.logo === img) { h.logo = null; }
      img.remove();
      h.wrap.classList.add('ho-cast--no-logo');
    });
    img.addEventListener('load', function () { if (h.logo === img) { h.wrap.classList.remove('ho-cast--no-logo'); } });
    img.src = logoSrc;
    h.wrap.appendChild(img);
    h.logo = img;
    placeLogo(h);
  }

  // container 안에 캐릭터 장면을 붙이고 핸들을 돌려준다.
  // opts.logo: 파일명 | null(없음). 생략하면 LOGOS 기본표.
  function mount(container, agentName, opts) {
    if (!doc || !container) { return null; }
    const id = normalizeAgentId(agentName);
    if (id === 'hermes') { return null; }
    const spec = CAST[id];

    const wrap = doc.createElement('div');
    wrap.className = 'ho-cast ho-cast--loading';
    wrap.setAttribute('data-agent', id);
    wrap.setAttribute('data-state', 'unknown');
    wrap.setAttribute('aria-hidden', 'true');
    const canvas = doc.createElement('canvas');
    canvas.className = 'ho-cast__canvas';
    wrap.appendChild(canvas);

    const h = { id: id, wrap: wrap, canvas: canvas, logo: null, state: 'unknown', ready: false, sheet: null, destroyed: false };

    container.appendChild(wrap);
    handles.add(h);

    const hasOpt = !!opts && Object.prototype.hasOwnProperty.call(opts, 'logo');
    setLogo(h, hasOpt ? opts.logo : (LOGOS[id] || null));

    if (!spec) {
      wrap.classList.remove('ho-cast--loading');
      wrap.classList.add('ho-cast--missing');
    } else {
      loadSheet(spec.sheet, spec.variant).then(function (s) {
        if (h.destroyed) { return; }
        h.sheet = s;
        h.ready = true;
        canvas.width = s.metrics.width;
        canvas.height = s.metrics.height;
        wrap.style.setProperty('--ho-cast-w', String(s.metrics.width));
        wrap.style.setProperty('--ho-cast-h', String(s.metrics.height));
        wrap.style.setProperty('--ho-cast-desk', String(s.metrics.deskTop));
        if (!s.metrics.handsDetected) { wrap.setAttribute('data-hands', 'fallback'); }
        placeLogo(h);
        wrap.classList.remove('ho-cast--loading');
        render(h);
        syncTimer();
      }).catch(function () {
        if (h.destroyed) { return; }
        wrap.classList.remove('ho-cast--loading');
        wrap.classList.add('ho-cast--missing');
        if (container.classList) { container.classList.add('ho-avatar--nocast'); }
      });
    }

    return {
      element: wrap,
      get state() { return h.state; },
      update: function (state) { update(h, state); },
      setLogo: function (file) { setLogo(h, file); },
      destroy: function () { destroy(h); }
    };
  }

  function update(h, state) {
    if (h.destroyed) { return; }
    const s = normalizeState(state);
    h.state = s;
    h.wrap.setAttribute('data-state', s);
    h.wrap.classList.toggle('ho-cast--working', s === 'working');
    render(h);
    syncTimer();
  }

  function destroy(h) {
    h.destroyed = true;
    handles.delete(h);
    if (h.wrap.parentNode) { h.wrap.parentNode.removeChild(h.wrap); }
    syncTimer();
  }

  if (mql) {
    const onChange = function () { refreshAll(); };
    if (mql.addEventListener) { mql.addEventListener('change', onChange); } else if (mql.addListener) { mql.addListener(onChange); }
  }
  if (doc) { doc.addEventListener('visibilitychange', syncTimer); }

  return Object.freeze({
    VERSION: VERSION,
    SHEET: SHEET, ROW: ROW, COL: COL,
    TYPE_FRAME_MS: TYPE_FRAME_MS, SIT_OFFSET: SIT_OFFSET, HEAD_BOTTOM_ROW: HEAD_BOTTOM_ROW,
    CAST: CAST, VARIANTS: VARIANTS, LOGOS: LOGOS, PROTECT: PROTECT,
    normalizeAgentId: normalizeAgentId,
    normalizeState: normalizeState,
    frameRect: frameRect,
    pickFrame: pickFrame,
    rgbToHsl: rgbToHsl, hslToRgb: hslToRgb,
    classifyPixel: classifyPixel,
    recolorPixels: recolorPixels,
    detectHandRows: detectHandRows,
    firstOpaqueRow: firstOpaqueRow,
    sceneMetrics: sceneMetrics,
    monitorRect: monitorRect, logoRect: logoRect,
    drawScene: drawScene,
    withVersion: withVersion,
    isSameOrigin: isSameOrigin,
    configure: configure,
    mount: mount
  });
});
