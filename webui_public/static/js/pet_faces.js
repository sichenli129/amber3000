/**
 * pet_faces.js — vector (pixel-grid) robot faces for amber3000 pendant.
 * Simple hard-edged shapes, real eyelid blink tween, sleepy stair-zzz.
 */
(function (global) {
  'use strict';

  const GRID = 32;

  const SHARD_EMOTIONS = [
    'angry', 'comforting', 'confused', 'flustered', 'focus', 'happy',
    'neutral', 'proud', 'sad', 'shy', 'skeptical', 'smug',
    'speechless', 'surprised', 'thinking', 'worried',
  ];
  const PET_ONLY = ['sleepy'];
  const EMOTIONS = SHARD_EMOTIONS.concat(PET_ONLY);

  const LABELS = {
    angry: '生气', comforting: '安慰', confused: '困惑', flustered: '慌张',
    focus: '专注', happy: '开心', neutral: '平静', proud: '得意',
    sad: '难过', shy: '害羞', skeptical: '怀疑', smug: '坏笑',
    speechless: '无语', surprised: '惊讶', thinking: '思考', worried: '担心',
    sleepy: '睡眠',
  };

  const C = {
    bg:     '#060d0a',
    eye:    '#5ce5ff',
    mouth:  '#b6ff3c',
    dim:    '#8a9e8c',
    accent: '#ff8eb8',
    heart:  '#ff5c7a',
    sleep:  '#7ec8ff',
  };

  /* ── pixel patterns (# = on) ─────────────────────────────────────────── */
  const P = {
    sq3:    ['###', '###', '###'],
    rectV:  ['##', '##', '##', '##', '##'],   /* 2×5 vertical bar eyes */
    rectV2: ['####', '####', '####', '####', '####',
             '####', '####', '####', '####', '####'], /* 4×10 — 2× scale */
    sq4:    ['####', '####', '####', '####'],
    chevL:  ['  #', ' # ', '#  '],
    chevR:  ['#  ', ' # ', '  #'],
    bar3:   ['###'],
    bar5:   ['#####'],
    dot:    ['#'],
    dot2:   ['##', '##'],
    caret:  [' # ', '# #'],
    w:      ['#   #', ' # # '],   /* actual w — not the same as v */
    W:      ['#   #', ' # # ', '  #  '],
    v:      ['# #', ' # '],       /* ∨ single point bottom */
    v2:     ['##  ##', '##  ##', '  ##  ', '  ##  '], /* V mouth 2× scale */
    n:      ['#  #', '# # ', ' ## '],
    flat:   ['___'],
    flat5:  ['#####'],
    wave:   [' # ', '# #', ' # '],
    slash:  [' #', '# '],
    slash3:  ['  #', ' # ', '#  '],
    slash3R: ['#  ', ' # ', '  #'],
    bang:   ['#', '#'],
    blush:  ['##', '##'],
    quest:  [' # ', '#  ', ' # '],
    heart:  [' # # ', '#####', ' ### ', '  #  '],
  };

  /** @typedef {{ pat: string[], x: number, y: number, c?: string, eye?: boolean }} Layer */

  /**
   * Vector specs mirroring the text-emoticon designs (robot primitives).
   * eye:true layers participate in blink squash.
   */
  const SPECS = {
    angry: {
      eyes: [
        { pat: P.chevR, x: 8,  y: 9, eye: false },
        { pat: P.chevL, x: 21, y: 9, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.caret, x: 14, y: 21, c: C.eye },
    },
    comforting: {
      eyes: [
        { pat: P.chevL, x: 5,  y: 9, eye: false },
        { pat: P.chevR, x: 24, y: 9, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.v, x: 14, y: 21, c: C.eye },
    },
    confused: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: { pat: P.dot, x: 16, y: 22, c: C.eye },
      floatDecor: [{ text: '?', x: 16, y: 2, c: C.eye, size: 6.8 }],
    },
    flustered: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: [
        { pat: P.slash, x: 12, y: 17, c: C.accent },
        { pat: P.slash, x: 15, y: 17, c: C.accent },
        { pat: P.slash, x: 18, y: 17, c: C.accent },
      ],
      
    },
    focus: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: { pat: P.caret, x: 14, y: 21, c: C.eye },
    },
    happy: {
      eyes: [
        { pat: P.caret, x: 7,  y: 7, eye: false },
        { pat: P.caret, x: 20, y: 7, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.v, x: 14, y: 21, c: C.eye },
    },
    neutral: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: { pat: P.v, x: 14, y: 21, c: C.eye },
    },
    proud: {
      eyes: [
        { pat: P.caret, x: 7,  y: 6, eye: false },
        { pat: P.caret, x: 20, y: 6, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.W, x: 12, y: 20, c: C.eye },
    },
    sad: {
      eyes: [
        { pat: P.chevL, x: 6,  y: 8, eye: false },
        { pat: P.chevR, x: 23, y: 8, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.caret, x: 14, y: 21, c: C.eye },
      tearDrop: true,
    },
    shy: {
      eyes: [
        { pat: P.chevL, x: 5,  y: 9, eye: false },
        { pat: P.chevR, x: 24, y: 9, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: [
        { pat: P.v, x: 14, y: 23, c: C.eye },
        { pat: P.slash, x: 12, y: 19, c: C.accent },
        { pat: P.slash, x: 15, y: 19, c: C.accent },
        { pat: P.slash, x: 18, y: 19, c: C.accent },
      ],
    },
    skeptical: {
      eyes: [
        { pat: P.bar3,  x: 7,  y: 9, eye: false },
        { pat: P.caret, x: 21, y: 7, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.bar3, x: 14, y: 22, c: C.dim },
      floatDecor: [{ text: '?', x: 14, y: 2, c: C.eye, size: 6.8 }],
    },
    smug: {
      eyes: [
        { pat: P.caret, x: 7,  y: 7, eye: false },
        { pat: P.bar3,  x: 21, y: 9, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.v, x: 15, y: 21, c: C.eye },
      decor: [{ pat: P.dot, x: 23, y: 22, c: C.eye }],
    },
    speechless: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: { pat: P.bar5, x: 13, y: 22, c: C.dim },
    },
    surprised: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: [
        { pat: P.dot, x: 15, y: 22, c: C.eye },
        { pat: P.dot, x: 15, y: 23, c: C.eye },
      ],
      
    },
    thinking: {
      eyes: [
        { pat: P.rectV2, x: 6,  y: 8, eye: true },
        { pat: P.rectV2, x: 22, y: 8, eye: true },
      ],
      mouth: { pat: P.caret, x: 13, y: 21, c: C.dim },
      dotCycle: { x: 11, y: 2, c: C.eye, size: 4.2 },
    },
    worried: {
      eyes: [
        { pat: P.chevR, x: 8,  y: 9, eye: false },
        { pat: P.chevL, x: 21, y: 9, eye: false },
        { pat: P.rectV2, x: 6,  y: 11, eye: true },
        { pat: P.rectV2, x: 22, y: 11, eye: true },
      ],
      mouth: { pat: P.caret, x: 13, y: 21, c: C.eye },
      floatDecor: [{ text: '!', x: 15, y: 2, c: C.accent, size: 6.8 }],
    },
    sleepy: {
      noBlink: true,
      sleepyZzz: true,
      eyes: [
        
        { pat: P.bar3, x: 19, y: 13, eye: false },
        { pat: P.bar3, x: 7,  y: 13, eye: false },
        
        
      ],
      mouth: [
        { pat: P.v, x: 12, y: 14, c: C.eye },
        { pat: P.v, x: 14, y: 14, c: C.eye },
      ],
    },
  };

  const BLINK_CLOSE_MS = 90;
  const BLINK_OPEN_MS  = 90;
  const BLINK_IDLE_MS  = 3000;   /* open eyes, then blink */
  const DOUBLE_BLINK_P = 0.5;    /* coin flip: once vs twice per cycle */
  const SLEEPY_Z_MS    = 400;
  const FLOAT_AMP      = 0.55;   /* grid cells up/down */
  const FLOAT_PERIOD   = 2600;   /* ms per full bob cycle */
  const TEAR_DROP_MS   = 1000;   /* one step per second (tears + thinking dots) */
  /** y positions for each drop stage (0–2); stage 3 = off-screen pause */
  const TEAR_DROP_Y    = [15, 17, 19];
  const TEAR_DROP_X    = [5, 26]; /* left and right */

  /** Stair positions for ascending z's (x, y in grid cells). */
  const Z_STAIR = [
    [11, 9],
    [14, 7],
    [17, 5],
    [20, 3],
  ];

  let _idle = null;

  function px(ctx, x, y, color, s) {
    ctx.fillStyle = color;
    ctx.fillRect(x * s, y * s, s, s);
  }

  /**
   * Stamp a pattern; if blinkT > 0 and isEye, squash from top+bottom (eyelids).
   */
  function stamp(ctx, pat, ox, oy, color, s, blinkT, isEye) {
    const rows = pat.length;
    let r0 = 0;
    let r1 = rows;
    if (isEye && blinkT > 0) {
      const shut = Math.ceil(rows * blinkT * 0.5);
      r0 = shut;
      r1 = rows - shut;
      if (r0 >= r1) return;
    }
    for (let r = r0; r < r1; r++) {
      const row = pat[r];
      for (let c = 0; c < row.length; c++) {
        if (row[c] === '#') px(ctx, ox + c, oy + r, color, s);
      }
    }
  }

  function drawLayers(ctx, layers, s, blinkT, defaultColor, floatDy) {
    if (!layers) return;
    const list = Array.isArray(layers) ? layers : [layers];
    list.forEach(function (L) {
      const col = L.c || defaultColor;
      const oy  = L.y + (L.float ? (floatDy || 0) : 0);
      stamp(ctx, L.pat, L.x, oy, col, s, blinkT, !!L.eye);
    });
  }

  function drawDecor(ctx, decor, s) {
    if (!decor) return;
    const list = Array.isArray(decor) ? decor : [decor];
    list.forEach(function (D) {
      if (D.text) {
        const fontPx = Math.max(8, (D.size || 3) * s);
        ctx.font = '700 ' + fontPx + 'px "JetBrains Mono", monospace';
        ctx.fillStyle = D.c || C.eye;
        ctx.textBaseline = 'top';
        ctx.fillText(D.text, D.x * s, D.y * s);
        return;
      }
      stamp(ctx, D.pat, D.x, D.y, D.c || C.eye, s, 0, false);
    });
  }

  function drawFloatDecor(ctx, items, s, floatDy) {
    if (!items) return;
    const list = Array.isArray(items) ? items : [items];
    const dy = floatDy || 0;
    list.forEach(function (D) {
      const y = D.y + dy;
      if (D.text) {
        const fontPx = Math.max(8, (D.size || 3) * s);
        ctx.font = '700 ' + fontPx + 'px "JetBrains Mono", monospace';
        ctx.fillStyle = D.c || C.eye;
        ctx.textBaseline = 'top';
        ctx.fillText(D.text, D.x * s, y * s);
        return;
      }
      stamp(ctx, D.pat, D.x, y, D.c || C.eye, s, 0, false);
    });
  }

  function drawSadTears(ctx, stage, s) {
    if (stage < 0 || stage >= TEAR_DROP_Y.length) return;
    const y = TEAR_DROP_Y[stage];
    TEAR_DROP_X.forEach(function (x) {
      stamp(ctx, P.bang, x, y, C.sleep, s, 0, false);
    });
  }

  function drawDotCycle(ctx, stage, cfg, s) {
    if (!cfg) return;
    const n = (stage % 3) + 1;
    const fontPx = Math.max(8, (cfg.size || 3) * s);
    ctx.font = '700 ' + fontPx + 'px "JetBrains Mono", monospace';
    ctx.fillStyle = cfg.c || C.eye;
    ctx.textBaseline = 'top';
    ctx.fillText('.'.repeat(n), cfg.x * s, cfg.y * s);
  }

  function drawSleepyZzz(ctx, count, s) {
    const n = Math.min(4, Math.max(1, count));
    const fontPx = Math.max(6, 2 * s);
    ctx.font = '700 ' + fontPx + 'px "JetBrains Mono", monospace';
    ctx.fillStyle = C.sleep;
    ctx.textBaseline = 'top';
    for (let i = 0; i < n; i++) {
      const pos = Z_STAIR[i];
      ctx.fillText('z', pos[0] * s, pos[1] * s);
    }
  }

  /**
   * @param {object} [opts]
   * @param {number}  [opts.blinkT]       0=open … 1=closed
   * @param {number}  [opts.sleepyZCount]  1–4 stair z's
   * @param {number}  [opts.floatDy]       vertical bob for floatDecor layers
   * @param {number}  [opts.tearStage]     0–2 drop; absent on static thumbs
   * @param {number}  [opts.dotStage]      0–2 → 1–3 dots (thinking)
   */
  function render(emotion, canvas, scale, opts) {
    opts = opts || {};
    const s = scale || 8;
    const blinkT = opts.blinkT || 0;
    const floatDy = opts.floatDy || 0;
    const key = EMOTIONS.includes(emotion) ? emotion : 'neutral';
    const spec = SPECS[key] || SPECS.neutral;

    const ctx = canvas.getContext('2d');
    canvas.width = GRID * s;
    canvas.height = GRID * s;
    ctx.imageSmoothingEnabled = false;

    ctx.fillStyle = C.bg;
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    if (spec.decor) drawDecor(ctx, spec.decor, s);
    if (spec.floatDecor) drawFloatDecor(ctx, spec.floatDecor, s, floatDy);
    if (spec.tearDrop) drawSadTears(ctx, opts.tearStage != null ? opts.tearStage : 0, s);
    if (spec.dotCycle) drawDotCycle(ctx, opts.dotStage != null ? opts.dotStage : 0, spec.dotCycle, s);
    if (spec.sleepyZzz) drawSleepyZzz(ctx, opts.sleepyZCount || 1, s);

    drawLayers(ctx, spec.eyes, s, blinkT, C.eye, 0);
    if (spec.mouth) drawLayers(ctx, spec.mouth, s, 0, C.mouth, 0);

    return key;
  }

  function _clearIdle() {
    if (!_idle) return;
    clearTimeout(_idle.blinkTimer);
    clearTimeout(_idle.doubleTimer);
    clearInterval(_idle.sleepyTimer);
    clearInterval(_idle.tearTimer);
    clearInterval(_idle.dotTimer);
    if (_idle.rafId) cancelAnimationFrame(_idle.rafId);
    if (_idle.floatRaf) cancelAnimationFrame(_idle.floatRaf);
    _idle = null;
  }

  function _drawFrame() {
    if (!_idle) return;
    const opts = { blinkT: _idle.blinkT || 0 };
    if (_idle.emotion === 'sleepy') opts.sleepyZCount = _idle.sleepyZ;
    if (_idle.floatDy != null) opts.floatDy = _idle.floatDy;
    if (_idle.tearStage != null) opts.tearStage = _idle.tearStage;
    if (_idle.dotStage != null) opts.dotStage = _idle.dotStage;
    render(_idle.emotion, _idle.canvas, _idle.scale, opts);
  }

  function _startFloatLoop() {
    _idle.floatT0 = performance.now();
    _idle.floatDy = 0;
    function tick(now) {
      if (!_idle || !_idle.floatT0) return;
      const spec = SPECS[_idle.emotion];
      if (!spec || !spec.floatDecor) {
        _idle.floatRaf = null;
        return;
      }
      const phase = (now - _idle.floatT0) / FLOAT_PERIOD;
      _idle.floatDy = Math.sin(phase * Math.PI * 2) * FLOAT_AMP;
      _drawFrame();
      _idle.floatRaf = requestAnimationFrame(tick);
    }
    _idle.floatRaf = requestAnimationFrame(tick);
  }

  function _startTearDropLoop() {
    _idle.tearStage = 0;
    _idle.tearTimer = setInterval(function () {
      if (!_idle) return;
      _idle.tearStage = (_idle.tearStage + 1) % (TEAR_DROP_Y.length + 1);
      _drawFrame();
    }, TEAR_DROP_MS);
  }

  function _startDotCycleLoop() {
    _idle.dotStage = 0;
    _idle.dotTimer = setInterval(function () {
      if (!_idle) return;
      _idle.dotStage = (_idle.dotStage + 1) % 3;
      _drawFrame();
    }, TEAR_DROP_MS);
  }

  function _tween(from, to, ms, done) {
    const t0 = performance.now();
    function step(now) {
      if (!_idle) return;
      const t = Math.min(1, (now - t0) / ms);
      _idle.blinkT = from + (to - from) * t;
      _drawFrame();
      if (t < 1) {
        _idle.rafId = requestAnimationFrame(step);
      } else {
        _idle.blinkT = to;
        _drawFrame();
        _idle.rafId = null;
        if (done) done();
      }
    }
    _idle.rafId = requestAnimationFrame(step);
  }

  function _blinkCloseOpen(done) {
    _tween(0, 1, BLINK_CLOSE_MS, function () {
      _tween(1, 0, BLINK_OPEN_MS, done);
    });
  }

  function _triggerBlink() {
    if (!_idle) return;
    const wantDouble = Math.random() < DOUBLE_BLINK_P;
    _blinkCloseOpen(function () {
      if (wantDouble) {
        _idle.doubleTimer = setTimeout(function () {
          _blinkCloseOpen(_scheduleBlink);
        }, 160);
      } else {
        _scheduleBlink();
      }
    });
  }

  function _scheduleBlink() {
    if (!_idle) return;
    const spec = SPECS[_idle.emotion];
    if (!spec || spec.noBlink) return;

    _idle.blinkTimer = setTimeout(_triggerBlink, BLINK_IDLE_MS);
  }

  function startIdleAnimation(canvas, emotion, scale) {
    _clearIdle();
    const key = EMOTIONS.includes(emotion) ? emotion : 'neutral';
    _idle = {
      canvas: canvas,
      emotion: key,
      scale: scale || 8,
      sleepyZ: 1,
      blinkT: 0,
    };

    _drawFrame();

    if (key === 'sleepy') {
      _idle.sleepyTimer = setInterval(function () {
        if (!_idle) return;
        _idle.sleepyZ = (_idle.sleepyZ % 4) + 1;
        _drawFrame();
      }, SLEEPY_Z_MS);
      return;
    }

    if (SPECS[key] && SPECS[key].floatDecor) _startFloatLoop();
    if (SPECS[key] && SPECS[key].tearDrop) _startTearDropLoop();
    if (SPECS[key] && SPECS[key].dotCycle) _startDotCycleLoop();

    _scheduleBlink();
  }

  function stopIdleAnimation() {
    _clearIdle();
  }

  global.PetFaces = {
    EMOTIONS,
    SHARD_EMOTIONS,
    PET_ONLY,
    LABELS,
    SPECS,
    render,
    startIdleAnimation,
    stopIdleAnimation,
    default: 'neutral',
    offline: 'sleepy',
  };
})(typeof window !== 'undefined' ? window : globalThis);
