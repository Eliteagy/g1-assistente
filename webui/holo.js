// G1 hologram, v2 — matches Gui's reference (19/12/2026): a frontal bust made of
// glowing contour lines. Neon blue rim, wavy orange face, dome-shaped lines on
// the shoulders around a white chest light, orange lightning in the neck, blue
// dust sprayed off the outline, bloom. Canvas 2D, no dependencies.
(function () {
  const TAU = Math.PI * 2;
  const sm = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
  function rng(a) { return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

  // Right half of the silhouette, top -> bottom (unit space; chin ~ y 0.15).
  const HALF = [[0, -1.34], [0.2, -1.31], [0.36, -1.22], [0.47, -1.07], [0.53, -0.88], [0.55, -0.68],
    [0.55, -0.55], [0.6, -0.54], [0.64, -0.46], [0.64, -0.33], [0.6, -0.22], [0.55, -0.18],
    [0.52, -0.06], [0.46, 0.05], [0.37, 0.14], [0.3, 0.2], [0.29, 0.3], [0.3, 0.44], [0.36, 0.56],
    [0.55, 0.66], [0.85, 0.75], [1.18, 0.86], [1.48, 1.0], [1.7, 1.18], [1.86, 1.4], [1.96, 1.66]];
  const CHEST = [0, 1.46];

  function catmull(pts, seg) {
    const out = [];
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(0, i - 1)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(pts.length - 1, i + 2)];
      for (let s = 0; s < seg; s++) {
        const t = s / seg, t2 = t * t, t3 = t2 * t;
        out.push([0, 1].map(k => 0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2 + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3)));
      }
    }
    out.push(pts[pts.length - 1]);
    return out;
  }
  const RIGHT = catmull(HALF, 8);
  const OUTLINE = [...RIGHT.map(([x, y]) => [-x, y]).reverse(), ...RIGHT.slice(1)]; // left bottom -> top -> right bottom

  // half-width of the silhouette at height y (head/neck part)
  function halfW(y) {
    for (let i = 1; i < RIGHT.length; i++) {
      const [xa, ya] = RIGHT[i - 1], [xb, yb] = RIGHT[i];
      if (y >= ya && y <= yb) return xa + (xb - xa) * ((y - ya) / ((yb - ya) || 1));
    }
    return 0;
  }

  function makeVeins(seed) {
    const r = rng(seed), out = [];
    const grow = (x, y, dir, len, depth) => {
      const path = [[x, y]];
      for (let i = 0; i < len; i++) {
        x += Math.sin(dir) * 0.035 + (r() - 0.5) * 0.03; y -= Math.cos(dir) * 0.035;
        dir = dir * 0.9 + (r() - 0.5) * 0.35;
        x = Math.max(-0.26 - Math.max(0, y - 0.6) * 0.9, Math.min(0.26 + Math.max(0, y - 0.6) * 0.9, x));
        path.push([x, y]);
        if (depth < 2 && r() < 0.14) grow(x, y, dir + (r() < 0.5 ? -0.45 : 0.45), Math.floor(len * 0.45), depth + 1);
        if (y < 0.18) break;
      }
      out.push({ path, w: depth ? 0.9 : 1.6 });
    };
    for (let i = 0; i < 8; i++) grow((r() - 0.5) * 0.08, CHEST[1] - 0.08, (i - 3.5) * 0.06, 26 + Math.floor(r() * 10), 0);
    return out;
  }

  const H = {
    cv: null, ctx: null, buf: null, bctx: null, glow: null, gctx: null,
    w: 0, h: 0, dpr: 1, run: false, t0: 0, born: 0, progress: 0, onProgress: null,
    level: 0, lvl: 0, busy: 0, bz: 0, yaw: 0, tyaw: 0, cx: 0.5, tcx: 0.5, small: 1, sz: 1,
    parts: [], veins: makeVeins(11),

    mount(canvas) {
      this.cv = canvas; this.ctx = canvas.getContext('2d');
      this.buf = document.createElement('canvas'); this.bctx = this.buf.getContext('2d');
      this.glow = document.createElement('canvas'); this.gctx = this.glow.getContext('2d');
      this._fit = () => {
        this.dpr = Math.min(2, window.devicePixelRatio || 1);
        this.w = canvas.clientWidth || innerWidth; this.h = canvas.clientHeight || innerHeight;
        canvas.width = this.buf.width = Math.round(this.w * this.dpr);
        canvas.height = this.buf.height = Math.round(this.h * this.dpr);
        this.glow.width = Math.ceil(canvas.width / 4); this.glow.height = Math.ceil(canvas.height / 4);
      };
      this._fit(); window.addEventListener('resize', this._fit);
      const r = rng(5);
      for (let i = 0; i < 3600; i++) this.parts.push(this._spawn(r, true));
    },
    _spawn(r, init) {
      // spawn on the outline, more on the head top and shoulders
      let i = Math.floor(r() * OUTLINE.length);
      if (r() < 0.35) i = Math.floor(OUTLINE.length / 2 + (r() - 0.5) * OUTLINE.length * 0.45);
      const a = OUTLINE[Math.max(0, i - 1)], b = OUTLINE[Math.min(OUTLINE.length - 1, i + 1)];
      let nx = b[1] - a[1], ny = -(b[0] - a[0]); const L = Math.hypot(nx, ny) || 1; nx /= L; ny /= L;
      const [x, y] = OUTLINE[i];
      if (nx * x + ny * (y - 0.2) < 0) { nx = -nx; ny = -ny; } // point outward
      const off = r() * 0.06;
      return { x: x + nx * off, y: y + ny * off, vx: nx * (0.002 + r() * 0.006) + (r() - 0.5) * 0.002,
        vy: ny * (0.002 + r() * 0.006) - 0.002 * r(), life: init ? r() : 1, d: 0.004 + r() * 0.01, s: 0.6 + r() * 1.6 };
    },
    start() {
      if (!this.cv) return;
      this._fit(); this.born = performance.now(); this.progress = 0;
      if (this.run) return;
      this.run = true; this.t0 = performance.now();
      const loop = (now) => { if (!this.run) return; this.frame(now); requestAnimationFrame(loop); };
      requestAnimationFrame(loop);
    },
    stop() { this.run = false; },
    setLevel(v) { this.level = Math.max(0, Math.min(1, +v || 0)); },
    setBusy(b) { this.busy = b ? 1 : 0; },
    look(dx) { this.tyaw = Math.max(-1, Math.min(1, dx)); },
    setCenter(fx) { this.tcx = fx; },

    frame(now) {
      const d = this.dpr, W = this.w, Hh = this.h, t = (now - this.t0) / 1000;
      this.lvl += (this.level - this.lvl) * 0.3;
      this.bz += (this.busy - this.bz) * 0.06;
      this.yaw += (this.tyaw * 0.6 + Math.sin(t * 0.4) * 0.15 - this.yaw) * 0.05;
      this.cx += (this.tcx - this.cx) * 0.08;
      this.sz += (this.small - this.sz) * 0.08;
      const p = Math.min(1, (now - this.born) / 3600);
      this.progress = p; if (this.onProgress) this.onProgress(p);

      const S = Math.min(W * 0.19, Hh * 0.25) * this.sz;
      const ox = W * this.cx, oy = Hh * 0.4;
      const X = (x, par = 1) => ox + (x + this.yaw * 0.035 * par) * S, Y = (y) => oy + y * S;
      const c = this.bctx;
      c.setTransform(d, 0, 0, d, 0, 0);
      c.clearRect(0, 0, W, Hh);
      c.globalCompositeOperation = 'lighter';
      c.lineCap = 'round';

      // assemble from the centre outwards; the front is a band of dots
      const ep = Math.pow(p, 1.25);
      const RC = [0, 0.35], R = ep * 3.3;           // centre (neck) and radius, figure units
      const revealY = -99;
      const sil = new Path2D();
      OUTLINE.forEach(([x, y], i) => i ? sil.lineTo(X(x, 0.6), Y(y)) : sil.moveTo(X(x, 0.6), Y(y)));
      sil.closePath();
      const rim = new Path2D();  // open outline: no line across the bottom
      OUTLINE.forEach(([x, y], i) => i ? rim.lineTo(X(x, 0.6), Y(y)) : rim.moveTo(X(x, 0.6), Y(y)));
      const fadeG = (a) => { const fg = c.createLinearGradient(0, Y(0.9), 0, Y(1.66)); fg.addColorStop(0, a); fg.addColorStop(1, 'rgba(60,150,255,0)'); return fg; };

      c.save();
      if (p < 1) { c.beginPath(); c.arc(X(RC[0]), Y(RC[1]), Math.max(0.001, R * S), 0, Math.PI * 2); c.clip(); }

      // chest light glow
      const chx = X(CHEST[0], 0.3), chy = Y(CHEST[1]);
      const pulse = 1 + this.lvl * 0.5 + this.bz * 0.3 + Math.sin(t * 2.2) * 0.05;
      let g = c.createRadialGradient(chx, chy, 0, chx, chy, S * 0.6 * pulse);
      g.addColorStop(0, 'rgba(255,255,255,0.95)'); g.addColorStop(0.035, 'rgba(210,235,255,0.8)');
      g.addColorStop(0.16, 'rgba(60,150,255,0.35)'); g.addColorStop(1, 'rgba(20,80,220,0)');
      c.fillStyle = g; c.fillRect(chx - S * 2, chy - S * 2, S * 4, S * 4);

      // inside the silhouette
      c.save(); c.clip(sil);
      // warm face glow
      const fx = X(0), fy = Y(-0.5);
      g = c.createRadialGradient(fx, fy, 0, fx, fy, S * (0.55 + this.lvl * 0.12));
      g.addColorStop(0, `rgba(255,150,40,${0.35 + this.lvl * 0.3})`); g.addColorStop(1, 'rgba(255,110,20,0)');
      c.fillStyle = g; c.fillRect(fx - S, fy - S, S * 2, S * 2);

      // head + neck: wavy horizontal lines
      for (let y = -1.3; y < 0.62; y += 0.024) {
        const hw = halfW(y) + 0.02; if (hw < 0.05) continue;
        const warmRow = Math.exp(-(((y + 0.5) / 0.36) ** 2)) * (y < 0.12 ? 1 : 0.15);
        const lg = c.createLinearGradient(X(-hw), 0, X(hw), 0);
        const wa = Math.min(1, warmRow * (0.9 + this.lvl * 0.5));
        lg.addColorStop(0, 'rgba(90,180,255,0.95)');
        lg.addColorStop(0.28, `rgba(${90 + 165 * wa},${180 - 30 * wa},${255 - 215 * wa},${0.35 + 0.55 * wa})`);
        lg.addColorStop(0.5, `rgba(${90 + 165 * wa},${180 - 20 * wa},${255 - 215 * wa},${0.3 + 0.7 * wa})`);
        lg.addColorStop(0.72, `rgba(${90 + 165 * wa},${180 - 30 * wa},${255 - 215 * wa},${0.35 + 0.55 * wa})`);
        lg.addColorStop(1, 'rgba(90,180,255,0.95)');
        c.strokeStyle = lg; c.lineWidth = y < 0.15 ? 1.3 : 1.0;
        c.beginPath();
        const mouth = Math.exp(-(((y + 0.02) / 0.09) ** 2));
        for (let k = 0; k <= 48; k++) {
          const x = -hw + (2 * hw * k) / 48;
          const amp = 0.006 + 0.012 * warmRow + mouth * this.lvl * 0.03 * Math.exp(-((x / 0.22) ** 2));
          const yy = y + amp * Math.sin(x * 9 + t * 2.4 + y * 14) + mouth * this.lvl * 0.02 * Math.sin(t * 26 + x * 18);
          k ? c.lineTo(X(x), Y(yy)) : c.moveTo(X(x), Y(yy));
        }
        c.stroke();
      }
      // shoulders: dome arcs around the chest light
      for (let k = 1; k <= 34; k++) {
        const r = k * 0.06 + 0.04 * Math.sin(t * 0.8 + k * 0.5) * 0.2;
        const a = Math.max(0.12, 0.75 - k * 0.012);
        c.strokeStyle = `rgba(80,170,255,${a})`; c.lineWidth = 1.1;
        c.beginPath();
        for (let s = 0; s <= 60; s++) {
          const th = Math.PI * (s / 60);
          const x = -Math.cos(th) * r * 1.35, y = CHEST[1] - Math.sin(th) * r * 0.62 + 0.04 * Math.sin(th * 5 + t + k);
          if (y < 0.4) { c.moveTo(X(x, 0.5), Y(y)); continue; }
          s ? c.lineTo(X(x, 0.5), Y(y)) : c.moveTo(X(x, 0.5), Y(y));
        }
        c.stroke();
      }
      c.restore(); // silhouette clip

      // neon rim (drawn wide + thin)
      c.strokeStyle = fadeG('rgba(40,140,255,0.55)'); c.lineWidth = 9; c.stroke(rim);
      c.strokeStyle = fadeG('rgba(110,200,255,0.95)'); c.lineWidth = 2.6; c.stroke(rim);
      c.strokeStyle = fadeG('rgba(235,248,255,0.9)'); c.lineWidth = 1; c.stroke(rim);

      // orange lightning in the neck
      const vb = 0.45 + 0.55 * Math.max(this.bz, this.lvl);
      for (let v = 0; v < this.veins.length; v++) {
        const { path, w } = this.veins[v];
        const fl = 0.55 + 0.45 * Math.sin(t * 5 + v * 1.7);
        c.strokeStyle = `rgba(255,${140 + Math.round(fl * 60)},50,${vb * fl})`; c.lineWidth = w;
        c.beginPath();
        path.forEach(([x, y], i) => i ? c.lineTo(X(x, 0.4), Y(y)) : c.moveTo(X(x, 0.4), Y(y)));
        c.stroke();
      }
      c.restore(); // reveal clip

      // dotted assembly front: sparks inside the figure along the growing circle
      if (p < 1) {
        const rr = Math.random;
        for (let i = 0; i < 2600; i++) {
          const a = rr() * Math.PI * 2, rad = R + (rr() - 0.65) * 0.32;
          const x = RC[0] + Math.cos(a) * rad, y = RC[1] + Math.sin(a) * rad;
          const px = X(x, 0.6), py = Y(y);
          if (!c.isPointInPath(sil, px * d, py * d)) continue;
          const k = 1 - Math.abs(rad - R) / 0.3;
          c.fillStyle = rr() < 0.25 ? `rgba(255,190,90,${k})` : `rgba(140,210,255,${k})`;
          const sz = 1 + rr() * 2;
          c.fillRect(px, py, sz, sz);
        }
      }

      // dust
      const r = Math.random;
      for (let i = 0; i < this.parts.length; i++) {
        const q = this.parts[i];
        q.x += q.vx * (1 + this.lvl * 1.5); q.y += q.vy * (1 + this.lvl * 1.5); q.life -= q.d;
        if (q.life <= 0) { this.parts[i] = this._spawn(r, false); continue; }
        if (p < 1 && Math.hypot(q.x - RC[0], q.y - RC[1]) > R + 0.15) continue;
        const a = Math.min(1, q.life * 1.4);
        c.fillStyle = `rgba(120,200,255,${a})`;
        c.fillRect(X(q.x, 0.6), Y(q.y), q.s, q.s);
      }

      // compose: bloom (blurred quarter-size copy) + sharp layer
      const m = this.ctx, gc = this.gctx;
      gc.globalCompositeOperation = 'copy';
      gc.drawImage(this.buf, 0, 0, this.glow.width, this.glow.height);
      m.setTransform(1, 0, 0, 1, 0, 0);
      m.clearRect(0, 0, this.cv.width, this.cv.height);
      m.globalCompositeOperation = 'lighter';
      m.filter = 'blur(6px)'; m.globalAlpha = 0.95;
      m.drawImage(this.glow, 0, 0, this.cv.width, this.cv.height);
      m.filter = 'blur(18px)'; m.globalAlpha = 0.6;
      m.drawImage(this.glow, 0, 0, this.cv.width, this.cv.height);
      m.filter = 'none'; m.globalAlpha = 1;
      m.drawImage(this.buf, 0, 0);
      m.globalCompositeOperation = 'source-over';
    },
  };
  window.G1Holo = H;
})();
