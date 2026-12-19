// G1 web UI — talks to Python through pywebview's js_api (window.pywebview.api)
// and receives events from Python via window.G1.dispatch(batch).
(function () {
  const $ = (id) => document.getElementById(id);
  const body = document.body;
  const LABEL = {
    SLEEPING: 'Diz "Ei G1"', ONLINE: 'Pronto', LISTENING: 'A ouvir…', THINKING: 'A pensar…',
    SPEAKING: 'A falar…', PROCESSING: 'A pensar…', ERROR: 'Sem ligação', MUTED: 'Microfone desligado', INIT: 'A iniciar…',
  };
  const history = [];
  let assistant = 'G1', muted = false, lastState = 'INIT';

  const api = () => (window.pywebview && window.pywebview.api) || null;
  const call = (fn, ...args) => { const a = api(); return a && a[fn] ? a[fn](...args) : Promise.resolve(null); };

  function setState(s) {
    s = String(s || '').toUpperCase();
    if (s === 'ONLINE') s = 'LISTENING';
    if (s === 'PROCESSING') s = 'THINKING';
    lastState = s;
    const shown = muted && s !== 'SPEAKING' && s !== 'THINKING' ? 'MUTED' : s;
    body.dataset.state = shown;
    $('stateText').textContent = LABEL[shown] || shown;
    window.G1Orb && G1Orb.setState(shown);
  }

  function swap(el, text) {
    if (el.textContent === text) return;
    el.classList.add('fade');
    setTimeout(() => { el.textContent = text; el.classList.remove('fade'); }, 180);
  }

  function addHistory(kind, who, text) {
    history.push({ kind, who, text, at: new Date() });
    if (history.length > 400) history.shift();
    if (!$('histCard').classList.contains('hidden')) renderHistory();
  }
  function renderHistory() {
    const hb = $('histBody'); hb.textContent = '';
    for (const h of history.slice(-200)) {
      const d = document.createElement('div'); d.className = 'h ' + h.kind;
      const s = document.createElement('small');
      s.textContent = `${h.who} · ${h.at.toLocaleTimeString('pt-PT', { hour: '2-digit', minute: '2-digit' })}`;
      d.appendChild(s); d.appendChild(document.createTextNode(h.text)); hb.appendChild(d);
    }
    hb.scrollTop = hb.scrollHeight;
  }

  function log(text) {
    text = String(text || '');
    const m = text.match(/^([^:]{1,24}):\s*([\s\S]*)$/);
    const who = m ? m[1].trim() : '', msg = m ? m[2] : text;
    if (/^(you|tu|gui)$/i.test(who)) { swap($('youLine'), msg); swap($('g1Line'), ''); addHistory('you', 'Tu', msg); }
    else if (who && who.toLowerCase().startsWith(assistant.toLowerCase())) { swap($('g1Line'), msg); addHistory('g1', assistant, msg); }
    else if (/^err/i.test(who)) { addHistory('sys', 'Erro', msg); $('taskLine').textContent = msg.slice(0, 120); }
    else { addHistory('sys', 'Sistema', msg); }
  }

  function showCard(id) { ['contentCard', 'histCard', 'setCard'].forEach(c => $(c).classList.toggle('hidden', c !== id)); }
  function hideCard(id) { $(id).classList.add('hidden'); }
  document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => hideCard(b.dataset.close));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { ['contentCard', 'histCard', 'setCard'].forEach(hideCard); if (!$('confirmScrim').classList.contains('hidden')) answer(false); }
  });

  function answer(ok) { $('confirmScrim').classList.add('hidden'); call('confirm', ok); }
  $('confYes').onclick = () => answer(true);
  $('confNo').onclick = () => answer(false);

  // events from Python
  const handlers = {
    state: (e) => setState(e.v),
    level: (e) => window.G1Orb && G1Orb.setLevel(e.v),
    log: (e) => log(e.v),
    content: (e) => { $('contentTitle').textContent = e.title || ''; $('contentBody').textContent = e.text || ''; showCard('contentCard'); },
    confirm: (e) => { $('confTitle').textContent = e.title || 'Confirmar?'; $('confDetail').textContent = e.detail || ''; $('confirmScrim').classList.remove('hidden'); $('confYes').focus(); },
    confirm_hide: () => $('confirmScrim').classList.add('hidden'),
    task: (e) => { $('taskLine').textContent = e.label || ''; },
    task_clear: () => { $('taskLine').textContent = ''; },
    muted: (e) => { muted = !!e.v; body.classList.toggle('muted', muted); setState(lastState); },
    setup: (e) => { $('setup').classList.toggle('hidden', !e.v); if (e.v) setTimeout(() => $('keyInput').focus(), 50); },
    name: (e) => { assistant = e.v || 'G1'; document.querySelector('.name').textContent = assistant; },
    glance: (e) => { window.G1Orb && G1Orb.glance(e.dx, e.dy, e.hold); if (transformed) G1Holo.look(e.dx, e.dy); },
    view: (e) => setView(e.v),
    panel: (e) => panel(e),
  };
  // mirror talk + state into the HUD
  const _state = handlers.state, _level = handlers.level, _log = handlers.log, _task = handlers.task, _tclear = handlers.task_clear;
  handlers.state = (e) => { _state(e); $('hudState').textContent = (LABEL[body.dataset.state] || body.dataset.state); };
  handlers.level = (e) => { _level(e); G1Holo.setLevel(e.v); };
  handlers.log = (e) => {
    _log(e);
    const m = String(e.v || '').match(/^([^:]{1,24}):\s*([\s\S]*)$/);
    const who = m ? m[1].trim() : '', msg = m ? m[2] : String(e.v || '');
    if (/^(you|tu|gui)$/i.test(who)) { $('hudYou').textContent = msg; $('hudG1').textContent = ''; }
    else if (who && who.toLowerCase().startsWith(assistant.toLowerCase())) $('hudG1').textContent = msg;
    else hudLog(msg);
  };
  handlers.task = (e) => { _task(e); G1Holo.setBusy(true); hudLog(e.label || 'task'); };
  handlers.task_clear = (e) => { _tclear(e); G1Holo.setBusy(false); };
  handlers.cam = (e) => {
    const box = $('cam');
    if (e.src) { $('camImg').src = e.src; box.classList.remove('hidden'); }
    if (e.on === true) { box.classList.remove('hidden'); hudLog('câmara ligada'); }
    if (e.on === false) { box.classList.add('hidden'); $('camImg').removeAttribute('src'); hudLog('câmara desligada'); }
  };
  $('camX').onclick = () => call('stop_camera');
  // ── transform mode ───────────────────────────────────────────────────
  let transformed = false, clockT = null;
  function hudLog(text) {
    const box = $('hudLog'); const d = document.createElement('div');
    d.textContent = String(text).slice(0, 90); box.appendChild(d);
    while (box.children.length > 9) box.firstChild.remove();
  }
  let holoOn = false;
  function setView(v) {
    // Normal window and bubble keep the orb; only transform mode becomes the hologram.
    const wantHolo = v === 'transform';   // hologram only in full-screen transform mode
    transformed = v === 'transform';
    body.classList.toggle('transform', transformed);
    body.classList.toggle('holo', wantHolo);
    $('hud').classList.toggle('hidden', !wantHolo);
    if (wantHolo && !holoOn) {
      holoOn = true;
      if (!G1Holo.cv) G1Holo.mount($('holo'));
      $('hudAssemble').classList.remove('done');
      G1Holo.onProgress = (p) => {
        $('hudPct').textContent = Math.round(p * 100) + '%';
        if (p >= 1) { $('hudAssemble').classList.add('done'); $('hudAssemble').firstChild.textContent = 'ONLINE · '; G1Holo.onProgress = null; }
      };
      $('hudAssemble').firstChild.textContent = 'ASSEMBLING… ';
      G1Holo.start();
      const tick = () => { $('hudClock').textContent = new Date().toLocaleTimeString('pt-PT'); };
      tick(); clearInterval(clockT); clockT = setInterval(tick, 1000);
      hudLog('G1 · online');
    } else if (!wantHolo && holoOn) {
      holoOn = false; G1Holo.stop(); clearInterval(clockT);
    }
    if (!transformed) panel(null);
    setTimeout(() => G1Holo._fit && G1Holo._fit(), 120);
  }
  // Blue frame around the side panel (a Brave/Ecosystem window placed by Python).
  function panel(e) {
    const p = $('hudPanel');
    if (!e || !e.rect) { body.classList.remove('has-panel'); p.classList.add('hidden'); G1Holo.setCenter(0.5); G1Holo.small = 1; return; }
    const [x, y, w, h] = e.rect, s = 1 / (window.devicePixelRatio || 1);
    Object.assign(p.style, { left: (x * s - 8) + 'px', top: (y * s - 8) + 'px', width: (w * s + 16) + 'px', height: (h * s + 16) + 'px' });
    $('hudPanelLabel').textContent = e.label || '';
    p.classList.remove('hidden'); body.classList.add('has-panel');
    const mid = (x + w / 2) * s / window.innerWidth;
    G1Holo.setCenter(e.full ? 0.89 : (mid > 0.5 ? 0.25 : 0.75)); G1Holo.small = e.full ? 0.42 : 0.8;
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && transformed) call('set_view', 'full'); });
  // eyes follow the mouse while transformed
  document.addEventListener('mousemove', (e) => {
    if (transformed) G1Holo.look((e.clientX / innerWidth - 0.5) * 2, (e.clientY / innerHeight - 0.5) * 2);
  });

  window.G1 = {
    dispatch(batch) { for (const e of batch || []) { try { (handlers[e.t] || (() => {}))(e); } catch (err) { console.error(err); } } },
  };

  // input bar
  $('textIn').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const v = e.target.value.trim(); if (!v) return;
      e.target.value = ''; log('Tu: ' + v); call('send_text', v);
    }
  });
  $('micBtn').onclick = () => call('toggle_mute');
  $('histBtn').onclick = () => { renderHistory(); showCard('histCard'); };

  // settings
  $('gearBtn').onclick = async () => {
    showCard('setCard');
    const s = await call('get_settings'); if (!s) return;
    $('setUser').value = s.user_name || '';
    const fill = (sel, list, cur) => { sel.textContent = ''; for (const o of list) { const op = document.createElement('option'); op.value = o.id; op.textContent = o.label; op.selected = o.id === cur; sel.appendChild(op); } };
    fill($('setVoice'), s.voices || [], s.voice);
    fill($('setMic'), s.mics || [], s.mic);
    $('setWake').checked = !!s.wake;
    $('setNote').textContent = s.note || '';
  };
  $('setUser').onchange = (e) => call('set_setting', 'user_name', e.target.value);
  $('setVoice').onchange = (e) => call('set_setting', 'voice', e.target.value);
  $('setMic').onchange = (e) => call('set_setting', 'mic', e.target.value);
  $('setWake').onchange = async (e) => { const r = await call('set_setting', 'wake', e.target.checked); if (r) $('setNote').textContent = r; };

  // setup
  $('keyLink').onclick = (e) => { e.preventDefault(); call('open_url', 'https://aistudio.google.com/app/apikey'); };
  async function saveKey() {
    const k = $('keyInput').value.trim();
    const r = await call('save_key', k);
    if (r === 'ok') { $('keyInput').value = ''; $('setup').classList.add('hidden'); $('keyErr').textContent = ''; }
    else $('keyErr').textContent = r || 'Não consegui guardar a chave.';
  }
  $('keySave').onclick = saveKey;
  $('keyInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') saveKey(); });

  setState('INIT');
  setView('full');
  window.addEventListener('pywebviewready', () => call('ready'));
})();
