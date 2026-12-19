// G1 orb — design B "Personagem" (glass sphere, iridescent fluid, two eyes).
// States: SLEEPING, LISTENING, THINKING, SPEAKING, ERROR, MUTED.
(function () {
  const cv = document.getElementById('orb'), ctx = cv.getContext('2d');
  const W = cv.width, C = W / 2;
  const NO_HALO = cv.dataset.halo === '0';  // the floating bubble is clipped to the sphere
  const RF = parseFloat(cv.dataset.r) || 150 / 840;  // sphere radius as a fraction of the canvas
  const S = { state: 'SLEEPING', target: 0, level: 0, t0: performance.now(), look: [0, 0], lookUntil: 0 };
  // Per-state tuning, blended smoothly.
  const P = {
    SLEEPING:  { bright: .42, speed: .45, eyeOpen: .10, halo: .16, hue: 0 },
    LISTENING: { bright: 1.0, speed: 1.0, eyeOpen: 1.0, halo: .38, hue: 0 },
    THINKING:  { bright: 1.0, speed: 2.4, eyeOpen: .80, halo: .42, hue: 1 },
    SPEAKING:  { bright: 1.0, speed: 1.4, eyeOpen: 1.0, halo: .45, hue: 0 },
    ERROR:     { bright: .70, speed: .60, eyeOpen: .70, halo: .22, hue: 2 },
    MUTED:     { bright: .55, speed: .55, eyeOpen: .55, halo: .18, hue: 0 },
  };
  const cur = Object.assign({}, P.SLEEPING);

  window.G1Orb = {
    setState(s) { S.state = P[s] ? s : 'LISTENING'; },
    setLevel(v) { S.target = Math.max(0, Math.min(1, +v || 0)); },
    glance(dx, dy, hold = 1.1) { S.look = [dx, dy]; S.lookUntil = performance.now() + hold * 1000; },
  };

  function blob(x, y, r, col) {
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, col); g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
  }
  const pal = [
    ['rgba(40,90,255,.75)', 'rgba(170,70,255,.55)', 'rgba(40,220,255,.55)', 'rgba(120,180,255,.45)'],   // blue
    ['rgba(120,60,255,.75)', 'rgba(220,80,255,.6)', 'rgba(60,140,255,.55)', 'rgba(200,150,255,.45)'],  // thinking: violet
    ['rgba(255,150,40,.65)', 'rgba(255,90,60,.45)', 'rgba(255,200,90,.45)', 'rgba(255,180,90,.45)'],  // error: amber
  ];
  let ft = 0, last = performance.now();

  // Eyes follow the mouse anywhere on the screen. The page only sees the
  // mouse inside the window, so Python reports the global cursor position.
  const mouse = { x: 0, y: 0, on: false }, eye = { x: 0, y: 0 };
  function aim(clientX, clientY) {
    const r = cv.getBoundingClientRect();
    const dx = clientX - (r.left + r.width / 2), dy = clientY - (r.top + r.height / 2);
    const d = Math.hypot(dx, dy) || 1, m = Math.min(1, d / (r.width * .45));
    mouse.x = dx / d * m; mouse.y = dy / d * m; mouse.on = true;
  }
  window.addEventListener('mousemove', e => aim(e.clientX, e.clientY));
  let polling = false;
  setInterval(async () => {
    const api = window.pywebview && window.pywebview.api;
    if (polling || !api || !api.cursor) return;
    polling = true;
    try {
      const c = await api.cursor();
      if (c && c[2] > 0) { const k = window.innerWidth / c[2]; aim(c[0] * k, c[1] * k); }
    } catch (_) { /* window closing */ }
    polling = false;
  }, 40);

  function frame(now) {
    const dt = Math.min(.05, (now - last) / 1000); last = now;
    const p = P[S.state];
    for (const k in cur) cur[k] += (p[k] - cur[k]) * Math.min(1, dt * 4);
    // voice level: real level when speaking/listening, gentle idle otherwise
    const t = (now - S.t0) / 1000;
    const idle = S.state === 'THINKING' ? .12 + .06 * Math.sin(t * 5) : .04 + .03 * Math.sin(t * 1.3);
    const tgt = (S.state === 'SPEAKING' || S.state === 'LISTENING') ? Math.max(idle, S.target) : idle;
    S.level += (tgt - S.level) * Math.min(1, dt * 12);
    const a = S.level;
    ft += dt * cur.speed * (1 + a * 1.5);

    ctx.clearRect(0, 0, W, W);
    const breathe = S.state === 'SLEEPING' ? .03 * Math.sin(t * 1.1) : .015 * Math.sin(t * 2);
    const R = W * RF * (1 + a * .07 + breathe);
    const col = pal[Math.round(cur.hue)] || pal[0];

    // halo
    const halo = ctx.createRadialGradient(C, C, R * .9, C, C, R * 1.75);
    const hc = cur.hue > 1.5 ? '255,160,60' : cur.hue > .5 ? '150,90,255' : '60,120,255';
    halo.addColorStop(0, `rgba(${hc},${(cur.halo + a * .3) * cur.bright})`); halo.addColorStop(1, 'rgba(0,0,0,0)');
    if (!NO_HALO) { ctx.fillStyle = halo; ctx.fillRect(0, 0, W, W); }

    // sphere
    ctx.save(); ctx.beginPath(); ctx.arc(C, C, R, 0, 7); ctx.clip();
    ctx.fillStyle = '#05060f'; ctx.fillRect(0, 0, W, W);
    ctx.globalAlpha = cur.bright; ctx.globalCompositeOperation = 'lighter';
    blob(C + Math.cos(ft * .7) * R * .35, C + Math.sin(ft * .9) * R * .3, R * .9, col[0]);
    blob(C + Math.cos(ft * 1.1 + 2) * R * .4, C + Math.sin(ft * .6 + 1) * R * .35, R * .7, col[1]);
    blob(C + Math.cos(ft * .5 + 4) * R * .3, C + Math.sin(ft * 1.2 + 3) * R * .4, R * .6, col[2]);
    blob(C + Math.cos(ft * 1.4 + 1) * R * .2, C + Math.sin(ft * .8 + 5) * R * .2, R * .45, 'rgba(255,255,255,.25)');
    ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
    const rim = ctx.createRadialGradient(C, C, R * .75, C, C, R);
    rim.addColorStop(0, 'rgba(0,0,0,0)'); rim.addColorStop(1, col[3].replace(/[\d.]+\)$/, (.45 * cur.bright) + ')'));
    ctx.fillStyle = rim; ctx.fillRect(0, 0, W, W);
    const hi = ctx.createRadialGradient(C - R * .35, C - R * .45, 0, C - R * .35, C - R * .45, R * .6);
    hi.addColorStop(0, `rgba(255,255,255,${.35 * cur.bright})`); hi.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = hi; ctx.fillRect(0, 0, W, W);
    ctx.restore();

    // eyes
    let lx, ly;
    let tx, ty;
    if (now < S.lookUntil) { tx = S.look[0] * R * .12; ty = S.look[1] * R * .08; }
    else if (mouse.on) { tx = mouse.x * R * .14; ty = mouse.y * R * .10; }
    else if (S.state === 'THINKING') { tx = R * .10 + Math.sin(t * 1.7) * R * .03; ty = -R * .10; }
    else { tx = Math.sin(t * .6) * R * .08; ty = Math.cos(t * .45) * R * .05; }
    const ek = Math.min(1, dt * 10);
    eye.x += (tx - eye.x) * ek; eye.y += (ty - eye.y) * ek;
    lx = eye.x; ly = eye.y;
    const cyc = t % 4.2, blink = S.state !== 'SLEEPING' && cyc > 4.05 ? Math.abs(Math.sin((cyc - 4.05) / .15 * Math.PI)) : 1;
    const bounce = S.state === 'SPEAKING' ? Math.sin(t * 9) * a * R * .03 : 0;
    const open = Math.max(.07, cur.eyeOpen * blink) * (1 + (S.state === 'SPEAKING' ? a * .15 : 0));
    const ew = R * .15, eh = R * .30 * open;
    const eyeCol = cur.hue > 1.5 ? 'rgba(255,190,110,.95)' : `rgba(255,255,255,${.55 + .45 * cur.bright})`;
    ctx.fillStyle = eyeCol; ctx.shadowColor = cur.hue > 1.5 ? 'rgba(255,170,80,.9)' : 'rgba(180,210,255,.9)'; ctx.shadowBlur = 18 * cur.bright;
    const sides = S.state === 'ERROR' ? [1] : [-1, 1];
    for (const s of sides) {
      const x = C + s * R * .24 + lx, y = C - R * .05 + ly + bounce;
      ctx.beginPath(); ctx.roundRect(x - ew / 2, y - Math.max(eh, ew * .35) / 2, ew, Math.max(eh, ew * .35), ew / 2); ctx.fill();
    }
    ctx.shadowBlur = 0;
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
