/*
 * Web-to-Video Studio · 演播覆盖层（非侵入式，零靶标硬编码）
 *
 * - 全部可见元素挂在 #__w2v_overlay_root__：position:fixed、pointer-events:none、最高 z-index，
 *   绝不拦截真实点击；
 * - 虚拟光标（三阶贝塞尔 + 缓动）、双层点击波纹、圆角聚光灯（镂空暗场 + 发光框，动态跟随元素）、
 *   滚动条隐藏、重绘心跳（防止 VFR 录屏在静止期丢帧）；
 * - 舒适滚动：目标必须落在「顶部粘性栏之下、底部字幕保留带之上」的舒适带内；页面触底时按需在滚动根
 *   末尾追加 #__w2v_tail__ 呼吸留白，保证目标能被滚到字幕带上方（不改动原布局）；
 * - 命中检测（elementFromPoint）+ disabled 探测，供「可信交互」校验；
 * - window.__DIRECTOR__ 桥：hello/ready 握手、命令分发、生命周期钩子、getAnchor，全部带有界超时。
 */
(() => {
  if (window.__W2V__ && window.__W2V__.installed) return true;

  const STYLE_ID = '__w2v_overlay_style__';
  const ROOT_ID = '__w2v_overlay_root__';
  const TAIL_ID = '__w2v_tail__';
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

  const CSS = `
    html, body, * { scrollbar-width: none !important; -ms-overflow-style: none !important; }
    html::-webkit-scrollbar, body::-webkit-scrollbar, *::-webkit-scrollbar { display: none !important; width: 0 !important; height: 0 !important; }
    #${ROOT_ID} { position: fixed !important; inset: 0 !important; width: 100vw !important; height: 100vh !important;
      pointer-events: none !important; z-index: 2147483647 !important; overflow: hidden !important; user-select: none !important; }
    #${ROOT_ID} * { pointer-events: none !important; box-sizing: border-box; }
    #__w2v_spot_layer__ { position: fixed !important; inset: 0 !important; opacity: 0; transition: opacity 220ms cubic-bezier(0.22, 1, 0.36, 1); }
    #__w2v_spot_layer__.active { opacity: 1; }
    #__w2v_spot_svg__ { position: fixed !important; inset: 0 !important; width: 100vw !important; height: 100vh !important; display: block; }
    #__w2v_spot_ring__ { position: fixed !important; border-radius: 14px; border: 2.5px solid rgba(56,189,248,0.95);
      box-shadow: 0 0 0 1px rgba(255,255,255,0.24), 0 0 28px rgba(56,189,248,0.55), inset 0 0 14px rgba(56,189,248,0.14); }
    #__w2v_cursor__ { position: fixed !important; left: 0; top: 0; width: 30px; height: 30px; margin-left: -4px; margin-top: -3px; opacity: 0;
      transform: translate3d(-100px,-100px,0) scale(1); transform-origin: 4px 3px; transition: opacity 220ms ease-out;
      filter: drop-shadow(0 3px 8px rgba(0,0,0,0.52)); will-change: transform, opacity; }
    #__w2v_cursor__.visible { opacity: 1; }
    .__w2v_ripple__ { position: fixed !important; left: 0; top: 0; border-radius: 9999px; transform: translate(-50%,-50%) scale(0.2);
      opacity: 0.95; will-change: transform, opacity; }
    #__w2v_heartbeat__ { position: fixed !important; right: 0 !important; bottom: 0 !important; width: 2px !important; height: 2px !important;
      background: rgba(148,163,184,0.02); }
  `;

  const S = { x: -200, y: -200, scale: 1, visible: false, spotSel: null, spotEl: null, spotRect: null, spotPad: 10, spotRaf: 0,
              cursorSize: 30, beat: 0, root: null };
  let cursorEl, ripplesEl, spotLayer, spotCutout, spotRing, heartbeatEl;

  function build() {
    if (S.root && S.root.isConnected) return true;
    const host = document.documentElement;
    if (!host) return false;
    if (!document.getElementById(STYLE_ID)) {
      const st = document.createElement('style');
      st.id = STYLE_ID;
      st.textContent = CSS;
      (document.head || host).appendChild(st);
    }
    const root = document.createElement('div');
    root.id = ROOT_ID;
    root.innerHTML = `
      <div id="__w2v_spot_layer__">
        <svg id="__w2v_spot_svg__" xmlns="http://www.w3.org/2000/svg">
          <defs><mask id="__w2v_spot_mask__">
            <rect x="0" y="0" width="100%" height="100%" fill="white"/>
            <rect id="__w2v_spot_cutout__" x="0" y="0" width="0" height="0" rx="14" ry="14" fill="black"/>
          </mask></defs>
          <rect x="0" y="0" width="100%" height="100%" fill="rgba(4,9,22,0.48)" mask="url(#__w2v_spot_mask__)"/>
        </svg>
        <div id="__w2v_spot_ring__"></div>
      </div>
      <div id="__w2v_ripples__"></div>
      <div id="__w2v_cursor__"><svg viewBox="0 0 32 32" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">
        <path d="M5.5 3.5 L25.2 15.8 L16.2 18.2 L12.0 26.8 Z" fill="#0F172A" stroke="#F8FAFC" stroke-width="2.2" stroke-linejoin="round"/>
        <path d="M7.6 6.4 L21.4 15.0 L15.2 16.7 L12.3 22.8 Z" fill="#38BDF8" fill-opacity="0.28"/></svg></div>
      <div id="__w2v_heartbeat__"></div>`;
    host.appendChild(root);
    S.root = root;
    cursorEl = root.querySelector('#__w2v_cursor__');
    ripplesEl = root.querySelector('#__w2v_ripples__');
    spotLayer = root.querySelector('#__w2v_spot_layer__');
    spotCutout = root.querySelector('#__w2v_spot_cutout__');
    spotRing = root.querySelector('#__w2v_spot_ring__');
    heartbeatEl = root.querySelector('#__w2v_heartbeat__');
    S.cursorSize = window.innerHeight > window.innerWidth ? 36 : 30;
    cursorEl.style.width = cursorEl.style.height = S.cursorSize + 'px';
    renderCursor();
    return true;
  }

  function renderCursor() {
    if (!cursorEl) return;
    cursorEl.style.transform = `translate3d(${S.x.toFixed(1)}px, ${S.y.toFixed(1)}px, 0) scale(${S.scale.toFixed(3)})`;
    cursorEl.classList.toggle('visible', !!S.visible);
  }

  // ---- 心跳：每帧都有微小重绘，防止 VFR 录屏在静态期丢帧 -------------------------------
  function startHeartbeat() {
    if (S.beating) return;
    S.beating = true;
    let last = 0;
    const beat = (now) => {
      if (!S.root || !S.root.isConnected) build();
      if (heartbeatEl && now - last >= 24) {
        last = now;
        S.beat ^= 1;
        heartbeatEl.style.background = S.beat ? 'rgba(148,163,184,0.015)' : 'rgba(154,169,190,0.025)';
      }
      requestAnimationFrame(beat);
    };
    requestAnimationFrame(beat);
  }

  // ---- 光标 ------------------------------------------------------------------------
  function setCursor(x, y, visible) {
    build();
    S.x = x; S.y = y;
    if (visible !== undefined) S.visible = !!visible;
    renderCursor();
  }

  function moveTo(tx, ty, ms) {
    build();
    return new Promise((resolve) => {
      if (!S.visible) {  // 首次出现：从目标附近滑入，避免横穿整个屏幕
        S.x = clamp(tx + (tx > innerWidth * 0.5 ? -140 : 140), 24, innerWidth - 24);
        S.y = clamp(ty + (ty > innerHeight * 0.5 ? -90 : 90), 24, innerHeight - 24);
        S.visible = true;
        renderCursor();
      }
      const x0 = S.x, y0 = S.y, dx = tx - x0, dy = ty - y0, dist = Math.hypot(dx, dy);
      if (dist < 2 || !(ms > 16)) { S.x = tx; S.y = ty; renderCursor(); resolve(); return; }
      const nx = -dy / dist, ny = dx / dist;
      const arc = Math.min(dist * 0.16, 72) * (dx >= 0 ? -1 : 1);
      const c1x = x0 + dx * 0.30 + nx * arc * 0.85, c1y = y0 + dy * 0.30 + ny * arc * 0.85;
      const c2x = x0 + dx * 0.72 + nx * arc * 0.45, c2y = y0 + dy * 0.72 + ny * arc * 0.45;
      let t0 = null;
      const step = (now) => {
        if (t0 === null) t0 = now;
        const raw = Math.min(1, (now - t0) / ms), t = easeInOutCubic(raw), u = 1 - t;
        S.x = u * u * u * x0 + 3 * u * u * t * c1x + 3 * u * t * t * c2x + t * t * t * tx;
        S.y = u * u * u * y0 + 3 * u * u * t * c1y + 3 * u * t * t * c2y + t * t * t * ty;
        renderCursor();
        if (raw < 1) requestAnimationFrame(step); else { S.x = tx; S.y = ty; renderCursor(); resolve(); }
      };
      requestAnimationFrame(step);
    });
  }

  function press(down) {
    S.scale = down ? 0.84 : 1;
    renderCursor();
  }

  function ripple(x, y) {
    build();
    [{ size: 46, border: '3px solid rgba(56,189,248,0.95)', bg: 'rgba(56,189,248,0.20)', dur: 460 },
     { size: 78, border: '2px solid rgba(248,250,252,0.72)', bg: 'transparent', dur: 560 }].forEach((cfg) => {
      const el = document.createElement('div');
      el.className = '__w2v_ripple__';
      el.style.cssText = `left:${x}px;top:${y}px;width:${cfg.size}px;height:${cfg.size}px;border:${cfg.border};background:${cfg.bg};`;
      ripplesEl.appendChild(el);
      const t0 = performance.now();
      const anim = (now) => {
        const p = Math.min(1, (now - t0) / cfg.dur), eased = 1 - Math.pow(1 - p, 3);
        el.style.transform = `translate(-50%,-50%) scale(${(0.22 + eased * 1.08).toFixed(3)})`;
        el.style.opacity = Math.max(0, 1 - Math.pow(p, 1.4)).toFixed(3);
        if (p < 1) requestAnimationFrame(anim); else el.remove();
      };
      requestAnimationFrame(anim);
    });
  }

  // ---- 聚光灯 ------------------------------------------------------------------------
  function currentTargetRect() {
    if (S.spotRect) return S.spotRect;
    if (!S.spotEl && S.spotSel) S.spotEl = document.querySelector(S.spotSel);
    if (!S.spotEl || !S.spotEl.isConnected) return null;
    const r = S.spotEl.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? { left: r.left, top: r.top, width: r.width, height: r.height } : null;
  }

  function layoutSpot() {
    const r = currentTargetRect();
    if (!r) return null;
    const pad = S.spotPad, vw = innerWidth, vh = innerHeight;
    const x1 = clamp(r.left - pad, 8, vw - 16), y1 = clamp(r.top - pad, 8, vh - 16);
    const x2 = clamp(r.left + r.width + pad, x1 + 12, vw - 8), y2 = clamp(r.top + r.height + pad, y1 + 12, vh - 8);
    const w = x2 - x1, h = y2 - y1, radius = Math.min(14, Math.floor(Math.min(w, h) / 3));
    spotCutout.setAttribute('x', x1.toFixed(1)); spotCutout.setAttribute('y', y1.toFixed(1));
    spotCutout.setAttribute('width', w.toFixed(1)); spotCutout.setAttribute('height', h.toFixed(1));
    spotCutout.setAttribute('rx', String(radius)); spotCutout.setAttribute('ry', String(radius));
    Object.assign(spotRing.style, { left: x1.toFixed(1) + 'px', top: y1.toFixed(1) + 'px', width: w.toFixed(1) + 'px',
                                    height: h.toFixed(1) + 'px', borderRadius: radius + 'px' });
    return { x: x1, y: y1, w, h };
  }

  /** target: Element | {left,top,width,height}。返回聚光框的屏幕像素矩形 {x,y,w,h}；目标无面积时返回 null。 */
  function spotlightIn(target, opts) {
    build();
    cancelAnimationFrame(S.spotRaf);
    S.spotPad = (opts && opts.padding) != null ? opts.padding : 10;
    S.spotEl = null; S.spotSel = null; S.spotRect = null;
    if (target instanceof Element) S.spotEl = target; else S.spotRect = target;
    const rect = layoutSpot();
    if (!rect) return null;
    spotLayer.classList.add('active');
    const track = () => { if (!spotLayer.classList.contains('active')) return; layoutSpot(); S.spotRaf = requestAnimationFrame(track); };
    S.spotRaf = requestAnimationFrame(track);
    return rect;
  }

  function spotRectNow() { return layoutSpot(); }

  function spotlightOut() {
    if (!spotLayer) return;
    spotLayer.classList.remove('active');
    cancelAnimationFrame(S.spotRaf);
    S.spotEl = null; S.spotRect = null;
  }

  // ---- 舒适滚动 ----------------------------------------------------------------------
  function isFixed(el) {
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) {
      if (getComputedStyle(p).position === 'fixed') return true;
    }
    return false;
  }

  function stickyAncestorOf(el) {
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) {
      if (getComputedStyle(p).position === 'sticky') return p;
    }
    return null;
  }

  function isPinned(el) {
    if (isFixed(el)) return true;
    const st = stickyAncestorOf(el);
    return !!(st && st.getBoundingClientRect().top <= 16);
  }

  function scrollerOf(el) {
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (/(auto|scroll|overlay)/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 8) return { sc: p, isDoc: false };
    }
    return { sc: document.scrollingElement || document.documentElement, isDoc: true };
  }

  function ensureTail(sc, isDoc, px) {
    let sp = document.getElementById(TAIL_ID);
    const host = isDoc ? document.documentElement : sc;
    if (!sp) {
      sp = document.createElement('div');
      sp.id = TAIL_ID;
      sp.setAttribute('aria-hidden', 'true');
      host.appendChild(sp);
    } else if (sp.parentElement !== host) {
      host.appendChild(sp);
    }
    const cur = parseFloat(sp.style.height) || 0;
    if (px > cur) sp.style.cssText = `display:block;flex:none;width:1px;height:${Math.ceil(px)}px;visibility:hidden;pointer-events:none;`;
  }

  /** cfg: {top, bottomReserve}。舒适带 = [top, innerHeight - bottomReserve]。 */
  function scrollPlan(el, cfg) {
    cfg = cfg || {};
    const top = cfg.top != null ? cfg.top : 84, reserve = cfg.bottomReserve != null ? cfg.bottomReserve : 260;
    if (isFixed(el)) return { need: false, pinned: true, from: 0, to: 0, band: [top, innerHeight - reserve] };
    const { sc, isDoc } = scrollerOf(el);
    const cr = isDoc ? { top: 0, bottom: innerHeight } : sc.getBoundingClientRect();
    const bandTop = Math.max(top, cr.top + 8);
    const bandBottom = Math.max(bandTop + 160, Math.min(innerHeight - reserve, cr.bottom - 8));
    const band = bandBottom - bandTop;
    const r = el.getBoundingClientRect();
    const from = sc.scrollTop;
    const info = { sc: null, isDoc, from, to: from, need: false, pinned: false, band: [bandTop, bandBottom], tail: 0 };
    const st = stickyAncestorOf(el);
    // 若元素位于 sticky 容器内：矮控件保证顶部不被导航栏遮住；高大画布优先保证底部（含聚光外框）远离字幕区
    const subSafeBottom = innerHeight - Math.max(232, reserve - 26);
    if (st) {
      const fitsWithTop = r.height + 36 <= subSafeBottom - bandTop;
      if (fitsWithTop && r.top < bandTop - 1) {
        info.to = clamp(from + (r.top - (bandTop + 10)), 0, Math.max(0, sc.scrollHeight - sc.clientHeight));
        info.need = Math.abs(info.to - from) >= 2;
        return info;
      }
      if (r.bottom <= subSafeBottom - 16) return info;
      const cb = st.parentElement;
      const sr = st.getBoundingClientRect();
      const cbr = cb ? cb.getBoundingClientRect() : sr;
      const slack = Math.max(0, cbr.bottom - sr.bottom);
      const lift = r.bottom - (subSafeBottom - 24);
      const want = from + slack + lift;
      let max = Math.max(0, sc.scrollHeight - sc.clientHeight);
      if (want > max + 0.5) {
        ensureTail(sc, isDoc, Math.min(want - max + 12 + (parseFloat((document.getElementById(TAIL_ID) || {style: {}}).style.height) || 0), innerHeight));
        max = Math.max(0, sc.scrollHeight - sc.clientHeight);
        info.tail = want - max;
      }
      info.to = clamp(want, 0, max);
      info.need = Math.abs(info.to - from) >= 2;
      return info;
    }
    const tall = r.height > band;
    const inBand = r.top >= bandTop - 1 && r.bottom <= bandBottom + 1;
    const tallOk = tall && r.top >= bandTop - 1 && r.bottom <= subSafeBottom;
    if (inBand || tallOk) return info;
    let desiredTop;
    if (tall) {
      desiredTop = Math.min(bandTop + 12, subSafeBottom - r.height - 12);
    } else if (r.top < bandTop) {
      // 仅略高于舒适带上沿时做最小下移，避免把下方画布/卡片猛推入底部字幕保留带
      desiredTop = bandTop + 10;
    } else {
      desiredTop = Math.min(
        bandBottom - r.height - 20,
        Math.max(bandTop + 12, bandBottom - Math.max(r.height + 24, band * 0.55))
      );
    }
    const want = from + (r.top - desiredTop);
    let max = Math.max(0, sc.scrollHeight - sc.clientHeight);
    if (want > max + 0.5) {  // 页面触底：追加呼吸留白，让目标能被滚到字幕带之上
      ensureTail(sc, isDoc, Math.min(want - max + 12 + (parseFloat((document.getElementById(TAIL_ID) || {style: {}}).style.height) || 0), innerHeight));
      max = Math.max(0, sc.scrollHeight - sc.clientHeight);
      info.tail = want - max;
    }
    info.to = clamp(want, 0, max);
    info.need = Math.abs(info.to - from) >= 2;
    return info;
  }

  function scrollComfort(el, ms, cfg) {
    build();
    const plan = scrollPlan(el, cfg);
    const dist = Math.abs(plan.to - plan.from);
    if (!plan.need) return Promise.resolve({ dist: 0, pinned: !!plan.pinned });
    const { sc, isDoc } = scrollerOf(el);
    const setTop = (v) => { (isDoc ? window : sc).scrollTo({ top: v, behavior: 'instant' }); };  // instant：不被页面的 scroll-behavior:smooth 干扰
    if (!(ms > 16)) { setTop(plan.to); return Promise.resolve({ dist }); }
    return new Promise((resolve) => {
      let t0 = null;
      const step = (now) => {
        if (t0 === null) t0 = now;
        const raw = Math.min(1, (now - t0) / ms);
        setTop(plan.from + (plan.to - plan.from) * easeInOutCubic(raw));
        if (raw < 1) requestAnimationFrame(step); else resolve({ dist });
      };
      requestAnimationFrame(step);
    });
  }

  /** 等待滚动位置与目标矩形连续 3 帧不变（页面自己的平滑滚动/布局过渡结束），最多 maxMs。 */
  function settle(el, maxMs) {
    return new Promise((resolve) => {
      const t0 = performance.now();
      let last = null, same = 0;
      const tick = () => {
        const r = el && el.isConnected ? el.getBoundingClientRect() : null;
        const sig = [window.scrollY, r ? r.top : 0, r ? r.left : 0, r ? r.width : 0, r ? r.height : 0].map((v) => Math.round(v * 2) / 2).join(',');
        if (sig === last) same++; else { same = 0; last = sig; }
        const waited = Math.round(performance.now() - t0);
        if (same >= 3 || waited > maxMs) resolve({ stable: same >= 3, ms: waited }); else requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }

  // ---- 命中检测 / 元素状态 -------------------------------------------------------------
  function brief(el) {
    if (!el) return 'null';
    const cls = typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/)[0] : '';
    return el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + cls;
  }

  function hitOk(el, hit) { return hit && (el === hit || el.contains(hit) || hit.contains(el)); }

  function aim(el) {
    const vw = innerWidth, vh = innerHeight, r = el.getBoundingClientRect();
    const l = clamp(r.left, 0, vw), t = clamp(r.top, 0, vh), rr = clamp(r.right, 0, vw), b = clamp(r.bottom, 0, vh);
    const info = { rect: { x: r.left, y: r.top, w: r.width, h: r.height }, visibleArea: Math.max(0, rr - l) * Math.max(0, b - t) };
    if (r.width < 1 || r.height < 1 || info.visibleArea < 4) return { ...info, ok: false, x: null, y: null, reason: 'size-zero-or-offscreen' };
    const cands = [[0.5, 0.5], [0.35, 0.5], [0.65, 0.5], [0.5, 0.3], [0.5, 0.7], [0.25, 0.3], [0.75, 0.7], [0.2, 0.5], [0.8, 0.5]];
    let first = null;
    for (const [fx, fy] of cands) {
      const x = l + (rr - l) * fx, y = t + (b - t) * fy;
      if (!first) first = { x, y };
      if (hitOk(el, document.elementFromPoint(x, y))) return { ...info, ok: true, x, y };
    }
    const hit = document.elementFromPoint(first.x, first.y);
    return { ...info, ok: false, x: first.x, y: first.y, occluder: brief(hit), occluderPinned: hit ? isPinned(hit) : false,
             reason: 'occluded-by ' + brief(hit) };
  }

  function aimPoint(x, y) {
    const hit = document.elementFromPoint(x, y);
    return { ok: !!hit, x, y, occluder: brief(hit) };
  }

  function describe(el) {
    const cs = getComputedStyle(el);
    let dis = !!el.disabled || el.getAttribute('aria-disabled') === 'true';
    for (let p = el.parentElement; p && !dis; p = p.parentElement) if (p.tagName === 'FIELDSET' && p.disabled) dis = true;
    return { tag: el.tagName.toLowerCase(), disabled: dis, display: cs.display, visibility: cs.visibility, opacity: cs.opacity,
             pointerEvents: cs.pointerEvents, pinned: isPinned(el) };
  }

  function rectOf(el) {
    const r = el.getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height };
  }

  // ---- window.__DIRECTOR__ 桥（全部有界超时） ----------------------------------------------
  const RESERVED = new Set(['version', 'hello', 'capabilities', 'getCapabilities', 'ready', 'supports', 'getAnchor', 'dispatch', 'exec',
    'invoke', 'reset', 'setTimeScale', 'pauseAnimations', 'seek', 'stepFrame', 'onRecordStart', 'onRecordStop', 'onRecordEnd',
    'onSceneEnter', 'onSceneExit', 'onSceneStart', 'onSceneEnd', 'onStageEnter', 'onStageExit']);

  function bounded(value, ms, label) {
    let timer;
    const limit = new Promise((_, rej) => { timer = setTimeout(() => { const e = new Error(label + ' 超过 ' + ms + 'ms'); e.w2vTimeout = true; rej(e); }, ms); });
    return Promise.race([Promise.resolve(value), limit]).finally(() => clearTimeout(timer));
  }

  function jsonSafe(v) {
    if (v === undefined) return null;
    try { return JSON.parse(JSON.stringify(v)); } catch (e) { return String(v); }
  }

  const errMsg = (e) => String((e && e.message) || e);
  const fnOf = (D, name) => (D && typeof D[name] === 'function' ? D[name].bind(D) : null);

  /** hello(ctx)/getCapabilities() 能力协商 → 等待 ready。整体共用一个超时。 */
  async function handshake(ctx, timeoutMs) {
    const D = window.__DIRECTOR__;
    if (!D || typeof D !== 'object') return { status: 'absent' };
    const t0 = performance.now();
    const left = () => Math.max(1, timeoutMs - (performance.now() - t0));
    try {
      let caps = null, via = null;
      for (const name of ['hello', 'getCapabilities', 'capabilities']) {
        const fn = fnOf(D, name);
        if (fn) { caps = await bounded(fn(name === 'hello' ? ctx : undefined), left(), name); via = name; break; }
      }
      let r = typeof D.ready === 'function' ? D.ready.bind(D)() : D.ready;
      let readyVia = r === undefined ? 'none' : (r && typeof r.then === 'function' ? 'promise' : 'value');
      if (r && typeof r.then === 'function') await bounded(r, left(), 'ready');
      else if (r === false) {  // 布尔就绪标志：轮询到 true
        while (performance.now() - t0 < timeoutMs) {
          await new Promise((res) => setTimeout(res, 50));
          const v = typeof D.ready === 'function' ? D.ready() : D.ready;
          if (v !== false) { r = v; break; }
        }
        if (r === false) throw Object.assign(new Error('ready 超过 ' + timeoutMs + 'ms'), { w2vTimeout: true });
        readyVia = 'poll';
      }
      return { status: 'ok', version: jsonSafe(D.version), caps: jsonSafe(caps), via, readyVia, ms: Math.round(performance.now() - t0) };
    } catch (e) {
      return { status: e && e.w2vTimeout ? 'timeout' : 'error', message: errMsg(e), ms: Math.round(performance.now() - t0) };
    }
  }

  /** 执行 director 命令。状态：absent | unsupported | timeout | error | failed | ok。 */
  async function director(cmd, args, timeoutMs) {
    const D = window.__DIRECTOR__;
    if (!D || typeof D !== 'object') return { status: 'absent' };
    const t0 = performance.now();
    try {
      const sup = fnOf(D, 'supports');
      if (sup) {
        let s;
        try { s = await bounded(sup(cmd), Math.min(1000, timeoutMs), 'supports'); } catch (e) { s = undefined; }
        if (s === false) return { status: 'unsupported', message: 'supports() 返回 false' };
      }
      let call = null, via = null;
      if (!RESERVED.has(cmd) && typeof D[cmd] === 'function') { call = () => D[cmd](args); via = 'method'; }
      else if (fnOf(D, 'dispatch')) { call = () => D.dispatch(cmd, args); via = 'dispatch'; }
      else if (fnOf(D, 'exec')) { call = () => D.exec(cmd, args); via = 'exec'; }
      else if (fnOf(D, 'invoke')) { call = () => D.invoke(cmd, args, { recording: true }); via = 'invoke'; }
      if (!call) return { status: 'unsupported', message: '既无同名方法也无 dispatch/exec/invoke' };
      const res = await bounded(call(), timeoutMs, 'director.' + cmd);
      if (res && typeof res === 'object' && res.ok === false) {
        return { status: 'failed', via, message: String(res.error || 'ok:false'), ms: Math.round(performance.now() - t0) };
      }
      return { status: 'ok', via, result: jsonSafe(res), ms: Math.round(performance.now() - t0) };
    } catch (e) {
      return { status: e && e.w2vTimeout ? 'timeout' : 'error', message: errMsg(e), ms: Math.round(performance.now() - t0) };
    }
  }

  /** 生命周期钩子：依次尝试 names 里第一个存在的方法；有界超时；失败只记录不抛出。 */
  async function hook(names, payload, timeoutMs) {
    const D = window.__DIRECTOR__;
    if (!D || typeof D !== 'object') return { status: 'absent' };
    for (const name of names) {
      const fn = fnOf(D, name);
      if (!fn) continue;
      const t0 = performance.now();
      try {
        await bounded(fn(payload), timeoutMs, name);
        return { status: 'ok', name, ms: Math.round(performance.now() - t0) };
      } catch (e) {
        return { status: e && e.w2vTimeout ? 'timeout' : 'error', name, message: errMsg(e), ms: Math.round(performance.now() - t0) };
      }
    }
    return { status: 'absent' };
  }

  /** getAnchor(name) → {selector} | {rect:{x,y,width,height}} （兼容字符串选择器与扁平矩形）。 */
  async function anchor(name, timeoutMs) {
    const D = window.__DIRECTOR__;
    const fn = fnOf(D, 'getAnchor');
    if (!fn) return { status: D ? 'unsupported' : 'absent' };
    try {
      const a = await bounded(fn(name), timeoutMs, 'getAnchor');
      if (a == null) return { status: 'null' };
      const out = { status: 'ok' };
      if (typeof a === 'string') out.selector = a;
      else if (typeof a === 'object') {
        if (typeof a.selector === 'string' && a.selector) out.selector = a.selector;
        const rr = a.rect && typeof a.rect === 'object' ? a.rect : a;
        const x = rr.x != null ? rr.x : rr.left, y = rr.y != null ? rr.y : rr.top;
        const w = rr.width != null ? rr.width : rr.w, h = rr.height != null ? rr.height : rr.h;
        if ([x, y, w, h].every((v) => typeof v === 'number' && isFinite(v)) && w > 0 && h > 0) out.rect = { x, y, width: w, height: h };
        if (typeof a.padding === 'number') out.padding = a.padding;
      }
      if (!out.selector && !out.rect) return { status: 'invalid', message: 'getAnchor 返回值既无 selector 也无有效矩形' };
      return out;
    } catch (e) {
      return { status: e && e.w2vTimeout ? 'timeout' : 'error', message: errMsg(e) };
    }
  }

  function install() {
    const ok = build();
    startHeartbeat();
    return ok;
  }

  window.__W2V__ = {
    installed: true, install, setCursor, moveTo, press, ripple, spotlightIn, spotRectNow, spotlightOut,
    scrollPlan, scrollComfort, settle, aim, aimPoint, describe, rectOf, isPinned,
    handshake, director, hook, anchor,
    getCursor: () => ({ x: S.x, y: S.y, visible: S.visible }),
    showCursor: (v) => { S.visible = !!v; renderCursor(); },
    viewport: () => ({ w: innerWidth, h: innerHeight, scrollY: window.scrollY, scrollH: document.documentElement.scrollHeight }),
  };
  const boot = () => { try { install(); } catch (e) { /* 页面尚未就绪，稍后重试 */ } };
  if (document.documentElement) boot();
  document.addEventListener('DOMContentLoaded', boot, { once: true });
  return true;
})();
