/**
 * Musa3ed (M3) — Companion Web App
 * ==================================
 * Single-page application connecting to the M3 backend over HTTP
 * and to the ESP32 device over USB (WebSerial).
 *
 */

const M3 = (() => {
  let backendUrl = '';
  let authToken = localStorage.getItem('m3_token') || '';
  let connected = false;
  let currentUser = null;
  let serialPort = null;
  let serialReader = null;
  let serialWriter = null;
  let lastResponseTs = 0;
  let isRecording = false;
  let mediaRecorder = null;
  let audioChunks = [];
  let lastAudioB64 = '';
  let pollIntervals = [];
  let _confirmResolver = null;
  let _modalType = '';
  let _cachedAppsData = {};
  let _activeFilters = {};

  const isSameOrigin = (() => {
    try {
      return window.location.protocol.startsWith('http') &&
             window.location.pathname.startsWith('/app');
    } catch { return false; }
  })();

  const $ = (id) => document.getElementById(id);
  const $$ = (sel) => document.querySelectorAll(sel);

  async function api(path, opts = {}) {
    if (!backendUrl) throw new Error('Not connected');
    const headers = { ...(opts.headers || {}) };
    if (authToken) headers['Authorization'] = `Bearer ${authToken}`;
    return fetch(backendUrl + path, { credentials: 'include', ...opts, headers });
  }

  async function apiJson(path, opts = {}) {
    const resp = await api(path, opts);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  function showToast(msg, type = 'info') {
    const el = $('toast');
    if (!el) return;
    el.textContent = msg;
    el.className = `toast show toast-${type}`;
    setTimeout(() => { el.className = 'toast'; }, 3000);
  }

  // ── Modal System ──────────────────────────────────
  function openModal(type) {
    _modalType = type;
    const overlay = $('modalOverlay');
    const title = $('modalTitle');
    const body = $('modalBody');
    const titles = {
      reminder: 'Add Reminder', alarm: 'Add Alarm', contact: 'Add Contact',
      note: 'Add Note', task: 'Add Task', knowledge: 'Add Memory',
    };
    title.textContent = titles[type] || 'Add Item';
    body.innerHTML = _getModalFields(type);
    overlay.classList.add('active');
    const first = body.querySelector('input,textarea,select');
    if (first) setTimeout(() => first.focus(), 100);
  }

  function _getModalFields(type) {
    const f = (label, id, inputType = 'text', placeholder = '', extra = '') =>
      `<div class="form-group"><label>${escHtml(label)}</label>` +
      `<input type="${inputType}" id="modal_${id}" placeholder="${escHtml(placeholder)}" ${extra}></div>`;
    const sel = (label, id, options) =>
      `<div class="form-group"><label>${escHtml(label)}</label><select id="modal_${id}">` +
      options.map(o => `<option value="${o[0]}">${escHtml(o[1])}</option>`).join('') + '</select></div>';
    const ta = (label, id, placeholder = '') =>
      `<div class="form-group"><label>${escHtml(label)}</label>` +
      `<textarea id="modal_${id}" rows="3" placeholder="${escHtml(placeholder)}"></textarea></div>`;

    switch (type) {
      case 'reminder':
        return f('Reminder text', 'text', 'text', 'e.g. Buy groceries') +
               f('Due date', 'due_date', 'date') +
               sel('Priority', 'priority', [['medium','Medium'],['high','High'],['low','Low']]);
      case 'alarm':
        return f('Time', 'time', 'time', '', 'required') +
               f('Label', 'text', 'text', 'Morning alarm') +
               sel('Repeat', 'repeat', [['none','None'],['daily','Daily'],['weekdays','Weekdays'],['weekends','Weekends'],['weekly','Weekly']]);
      case 'contact':
        return f('Name', 'name', 'text', 'Full name', 'required') +
               f('Phone', 'phone', 'tel', '+966 5XX XXX XXXX') +
               f('Email', 'email', 'email', 'user@example.com') +
               f('Birthday', 'birthday', 'date') +
               sel('Relationship', 'relationship', [['','Select...'],['family','Family'],['friend','Friend'],['colleague','Colleague'],['other','Other']]) +
               f('Link to user ID (optional)', 'user_id', 'text', 'Backend user ID to receive messages') +
               ta('Notes', 'notes', 'Additional notes...');
      case 'note':
        return f('Title', 'title', 'text', 'Note title') +
               ta('Content', 'content', 'Write your note here...') +
               sel('Category', 'category', [['general','General'],['personal','Personal'],['work','Work'],['ideas','Ideas'],['reference','Reference']]);
      case 'task':
        return f('Task title', 'title', 'text', 'e.g. Finish the report', 'required') +
               ta('Description', 'description', 'Details...') +
               f('Due date', 'due_date', 'date') +
               sel('Priority', 'priority', [['medium','Medium'],['high','High'],['low','Low']]) +
               sel('Category', 'category', [['general','General'],['personal','Personal'],['work','Work'],['study','Study']]);
      case 'knowledge':
        return f('Subject', 'subject', 'text', 'e.g. Favorite color') +
               ta('Content', 'content', 'What to remember...') +
               sel('Category', 'category', [['general','General'],['preference','Preference'],['fact','Fact'],['habit','Habit'],['health','Health']]) +
               f('Tags', 'tags', 'text', 'Comma-separated tags');
      default: return '';
    }
  }

  async function submitModal() {
    if (!connected) { showToast('Connect first', 'error'); return; }
    const v = (id) => { const el = $(`modal_${id}`); return el ? el.value.trim() : ''; };
    let body, endpoint;
    switch (_modalType) {
      case 'reminder':
        if (!v('text')) { showToast('Text required', 'error'); return; }
        body = { text: v('text'), due_date: v('due_date'), priority: v('priority') };
        endpoint = '/reminders'; break;
      case 'alarm':
        if (!v('time')) { showToast('Time required', 'error'); return; }
        body = { time: v('time'), text: v('text'), repeat: v('repeat') };
        endpoint = '/alarms'; break;
      case 'contact':
        if (!v('name')) { showToast('Name required', 'error'); return; }
        body = { name: v('name'), phone: v('phone'), email: v('email'),
                 birthday: v('birthday'), relationship: v('relationship'), notes: v('notes'),
                 user_id: v('user_id') || null };
        endpoint = '/contacts'; break;
      case 'note':
        if (!v('content')) { showToast('Content required', 'error'); return; }
        body = { title: v('title'), content: v('content'), category: v('category') };
        endpoint = '/notes'; break;
      case 'task':
        if (!v('title')) { showToast('Title required', 'error'); return; }
        body = { title: v('title'), description: v('description'), due_date: v('due_date'),
                 priority: v('priority'), category: v('category') };
        endpoint = '/tasks'; break;
      case 'knowledge':
        if (!v('content')) { showToast('Content required', 'error'); return; }
        body = { subject: v('subject'), content: v('content'), category: v('category'), tags: v('tags') };
        endpoint = '/knowledge'; break;
      default: return;
    }
    try {
      const resp = await api(endpoint, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!resp.ok) { const err = await resp.json().catch(() => ({})); throw new Error(err.error || 'Failed'); }
      closeModal();
      loadAppsData(); loadStats();
      if (_modalType === 'knowledge') loadMemory();
      showToast(`${_modalType} added`, 'success');
    } catch (e) { showToast('Failed: ' + e.message, 'error'); }
  }

  function closeModal() { $('modalOverlay').classList.remove('active'); }

  function showConfirm(msg) {
    return new Promise((resolve) => {
      _confirmResolver = resolve;
      $('confirmMsg').textContent = msg;
      $('confirmOverlay').classList.add('active');
    });
  }
  function doConfirm() { $('confirmOverlay').classList.remove('active'); if (_confirmResolver) { _confirmResolver(true); _confirmResolver = null; } }
  function cancelConfirm() { $('confirmOverlay').classList.remove('active'); if (_confirmResolver) { _confirmResolver(false); _confirmResolver = null; } }

  // ── Navigation ─────────────────────────────────────
  function showPage(pageId) {
    $$('.page').forEach((p) => p.classList.remove('active'));
    const page = $(`page-${pageId}`);
    if (page) page.classList.add('active');
    $$('.nav-btn').forEach((b) => b.classList.remove('active'));
    const btn = document.querySelector(`.nav-btn[data-page="${pageId}"]`);
    if (btn) btn.classList.add('active');
    if (pageId === 'apps' && connected) loadAppsData();
    if (pageId === 'profile') { if (connected) loadProfile(); else initProfileVolume(); }
    if (pageId === 'voice' && connected) loadHistory();
    if (pageId === 'memory' && connected) loadMemory();
    if (pageId === 'device' && connected) loadDevices();
    if (document.body.classList.contains('sidebar-open')) toggleSidebar();
  }

  function toggleSidebar() {
    document.body.classList.toggle('sidebar-open');
  }

  // ── Auth gate & login screen ───────────────────────
  function setLoggedIn(ok) {
    if (ok) {
      document.body.classList.add('logged-in');
      updateConnectionUI(true);
      updateDeviceAccountUI();
    } else {
      document.body.classList.remove('logged-in');
      updateConnectionUI(false);
      updateDeviceAccountUI();
    }
  }

  function updateDeviceAccountUI() {
    const connBlock = $('deviceAccountConnected');
    const diffBlock = $('deviceAccountDifferentServer');
    const toggleBtn = $('deviceToggleDifferentServer');
    const usernameEl = $('deviceAccountUsername');
    if (usernameEl) usernameEl.textContent = currentUser ? currentUser.username : '—';
    if (connBlock) connBlock.classList.toggle('hidden', !connected);
    if (diffBlock) diffBlock.classList.toggle('hidden', connected);
    if (toggleBtn) toggleBtn.style.display = connected ? 'inline-block' : 'none';
  }

  function toggleDifferentServer() {
    const connBlock = $('deviceAccountConnected');
    const diffBlock = $('deviceAccountDifferentServer');
    const toggleBtn = $('deviceToggleDifferentServer');
    if (!connBlock || !diffBlock) return;
    const showingDiff = !diffBlock.classList.contains('hidden');
    if (showingDiff) {
      diffBlock.classList.add('hidden');
      connBlock.classList.remove('hidden');
      if (toggleBtn) toggleBtn.textContent = 'Sign in to a different server';
    } else {
      connBlock.classList.add('hidden');
      diffBlock.classList.remove('hidden');
      const urlInput = $('backendUrl');
      if (urlInput && backendUrl) urlInput.value = backendUrl;
      if (toggleBtn) toggleBtn.textContent = 'Cancel';
    }
  }

  async function loginWithCredentials(targetUrl, user, pass) {
    const base = targetUrl.replace(/\/$/, '');
    const healthResp = await fetch(base + '/', { credentials: 'include' });
    if (!healthResp.ok) throw new Error('Server not reachable');
    if (authToken) {
      const meResp = await fetch(base + '/me', {
        headers: { 'Authorization': `Bearer ${authToken}` }, credentials: 'include',
      });
      if (meResp.ok) {
        currentUser = await meResp.json();
        backendUrl = base;
        localStorage.setItem('m3_backend', base);
        localStorage.setItem('m3_token', authToken);
        connected = true;
        startPolling();
        setLoggedIn(true);
        showToast(`Connected as ${currentUser.username}`, 'success');
        return;
      }
      authToken = '';
      localStorage.removeItem('m3_token');
    }
    if (!pass) throw new Error('Enter your password');
    const loginResp = await fetch(base + '/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: user, password: pass }),
      credentials: 'include',
    });
    const loginData = await loginResp.json();
    if (!loginResp.ok) throw new Error(loginData.error || 'Login failed');
    authToken = loginData.token;
    currentUser = loginData.user;
    localStorage.setItem('m3_token', authToken);
    const meResp = await fetch(base + '/me', {
      headers: { 'Authorization': `Bearer ${authToken}` },
      credentials: 'include',
    });
    if (meResp.ok) currentUser = await meResp.json();
    backendUrl = base;
    localStorage.setItem('m3_backend', base);
    connected = true;
    startPolling();
    setLoggedIn(true);
    showToast(`Connected as ${currentUser.username}`, 'success');
  }

  function submitLogin(event) {
    event.preventDefault();
    const errEl = $('loginError');
    const btn = $('loginSubmitBtn');
    if (errEl) errEl.textContent = '';
    const targetUrl = isSameOrigin ? window.location.origin : ($('loginServerUrl') && $('loginServerUrl').value.trim()) || window.location.origin;
    const user = ($('loginUsername') && $('loginUsername').value.trim()) || '';
    const pass = ($('loginPassword') && $('loginPassword').value) || '';
    if (!user) { if (errEl) errEl.textContent = 'Enter your username'; return; }
    if (!pass) { if (errEl) errEl.textContent = 'Enter your password'; return; }
    if (!targetUrl) { if (errEl) errEl.textContent = 'Enter the server URL'; return; }
    if (btn) { btn.disabled = true; }
    loginWithCredentials(targetUrl, user, pass).catch((e) => {
      if (errEl) errEl.textContent = e.message || 'Login failed';
      showToast(e.message, 'error');
    }).finally(() => { if (btn) btn.disabled = false; });
  }

  function submitRegister(event) {
    event.preventDefault();
    const errEl = $('registerError');
    const okEl = $('registerSuccess');
    const btn = $('registerSubmitBtn');
    if (errEl) errEl.textContent = '';
    if (okEl) okEl.textContent = '';
    const targetUrl = isSameOrigin ? window.location.origin : ($('registerServerUrl') && $('registerServerUrl').value.trim()) || window.location.origin;
    const user = ($('registerUsername') && $('registerUsername').value.trim()) || '';
    const pass = ($('registerPassword') && $('registerPassword').value) || '';
    const confirmPass = ($('registerPasswordConfirm') && $('registerPasswordConfirm').value) || '';
    if (!user) { if (errEl) errEl.textContent = 'Enter a username'; return; }
    if (!pass) { if (errEl) errEl.textContent = 'Enter a password'; return; }
    if (pass !== confirmPass) { if (errEl) errEl.textContent = 'Passwords do not match'; return; }
    if (!targetUrl) { if (errEl) errEl.textContent = 'Enter the server URL'; return; }
    if (btn) btn.disabled = true;
    fetch(targetUrl.replace(/\/$/, '') + '/api/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: user, password: pass }),
      credentials: 'include',
    })
      .then(async (r) => {
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || 'Registration failed');
        return data;
      })
      .then((data) => {
        const base = targetUrl.replace(/\/$/, '');
        if (data.token) {
          authToken = data.token;
          currentUser = data.user || { username: user };
          backendUrl = base;
          localStorage.setItem('m3_token', authToken);
          localStorage.setItem('m3_backend', base);
          connected = true;
          startPolling();
          setLoggedIn(true);
          showToast(`Welcome, ${currentUser.username}`, 'success');
        } else {
          if (okEl) okEl.textContent = 'Account created. Please sign in.';
          const regForm = $('registerForm');
          const loginForm = $('loginForm');
          if (regForm) regForm.classList.add('hidden');
          if (loginForm) loginForm.classList.remove('hidden');
          const u = $('loginUsername');
          if (u) u.value = user;
          const sub = $('loginSubtitle');
          if (sub) sub.textContent = 'Sign in to continue';
        }
      })
      .catch((e) => {
        if (errEl) errEl.textContent = e.message || 'Registration failed';
        showToast(e.message, 'error');
      })
      .finally(() => { if (btn) btn.disabled = false; });
  }

  // ── Backend Connection (Device page: different server) ─
  async function connectBackend() {
    const urlInput = $('backendUrl');
    const url = urlInput ? urlInput.value.trim().replace(/\/$/, '') : '';
    const user = $('backendUser') ? $('backendUser').value.trim() : '';
    const pass = $('backendPass') ? $('backendPass').value : '';
    const targetUrl = url || window.location.origin;
    if (!user) { showToast('Enter your username', 'error'); return; }
    if (!pass) { showToast('Enter your password', 'error'); return; }
    try {
      await loginWithCredentials(targetUrl, user, pass);
      const diffBlock = $('deviceAccountDifferentServer');
      const connBlock = $('deviceAccountConnected');
      if (diffBlock) diffBlock.classList.add('hidden');
      if (connBlock) connBlock.classList.remove('hidden');
      const toggleBtn = $('deviceToggleDifferentServer');
      if (toggleBtn) toggleBtn.textContent = 'Sign in to a different server';
    } catch (e) {
      showToast(e.message, 'error');
    }
  }

  function disconnectBackend() {
    connected = false;
    currentUser = null;
    authToken = '';
    backendUrl = '';
    localStorage.removeItem('m3_backend');
    localStorage.removeItem('m3_token');
    stopPolling();
    updateConnectionUI(false);
    updateDeviceAccountUI();
    setLoggedIn(false);
    showToast('Disconnected', 'info');
  }

  function updateConnectionUI(isConn) {
    const dot = document.querySelector('.conn-dot');
    const text = $('connText');
    if (dot) { if (isConn) dot.classList.add('connected'); else dot.classList.remove('connected'); }
    if (text) text.textContent = isConn ? `Connected${currentUser ? ' as ' + currentUser.username : ''}` : 'Disconnected';
    updateDeviceAccountUI();
  }

  // ── Polling ────────────────────────────────────────
  function startPolling() {
    stopPolling();
    pollIntervals.push(setInterval(() => {
      if (!connected) return;
      const img = $('oled');
      if (img) { img.src = `${backendUrl}/screen?t=${Date.now()}`; img.classList.add('visible'); }
      const ph = $('oledPlaceholder'); if (ph) ph.style.display = 'none';
    }, 800));
    pollIntervals.push(setInterval(async () => {
      if (!connected) return;
      try {
        const d = await apiJson('/last-response');
        if (d.timestamp > lastResponseTs) {
          lastResponseTs = d.timestamp;
          const el = $('lastResponse'); if (el) el.textContent = d.text || 'No response';
          const badge = $('respBadge');
          if (badge) { const mode = (d.mode || '').split(':')[0]; badge.className = `badge badge-${mode}`; badge.textContent = d.mode || ''; }
        }
      } catch (e) { /* ignore */ }
    }, 2000));
    pollIntervals.push(setInterval(loadStats, 8000));
    loadStats();
  }

  function stopPolling() { pollIntervals.forEach(clearInterval); pollIntervals = []; }

  async function loadStats() {
    if (!connected) return;
    const safe = async (path, ...ids) => {
      try {
        const data = await apiJson(path);
        const count = Array.isArray(data) ? data.length : 0;
        ids.forEach(id => { const el = $(id); if (el) el.textContent = count; });
      } catch (e) { /* ignore */ }
    };
    await Promise.all([
      safe('/history', 'statHist', 'profHistCount'),
      safe('/reminders?fmt=json', 'statRemind', 'profRemCount'),
      safe('/alarms?fmt=json', 'statAlarm', 'profAlmCount'),
      safe('/notes?fmt=json', 'statNotes', 'profNoteCount'),
      safe('/contacts?fmt=json', 'profConCount'),
      safe('/tasks?fmt=json', 'statTasks', 'profTaskCount'),
      (async () => {
        try { const s = await apiJson('/knowledge/stats'); const el = $('profMemCount'); if (el) el.textContent = s.total || 0; } catch {}
      })(),
    ]);
  }

  // ── Remote Control ─────────────────────────────────
  async function vbtn(btn) { if (!connected) return; try { await api(`/vbtn/${btn}`, { method: 'POST' }); } catch {} }
  async function trigger(mode) { if (!connected) return; try { await api(`/trigger/${mode}`, { method: 'POST' }); } catch {} }

  // ── Voice Recording ────────────────────────────────
  async function startRecording() {
    if (isRecording) return;
    if (!connected) { showToast('Connect to backend first', 'error'); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      audioChunks = [];
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus' : 'audio/webm';
      mediaRecorder = new MediaRecorder(stream, { mimeType });
      mediaRecorder.ondataavailable = (e) => { if (e.data.size > 0) audioChunks.push(e.data); };
      mediaRecorder.onstop = async () => { stream.getTracks().forEach((t) => t.stop()); await processRecording(); };
      mediaRecorder.start(100); isRecording = true;
      $('voiceVisual').className = 'voice-visual recording';
      $('voiceStatus').textContent = 'Listening...';
      $('btnRecord').classList.add('recording'); $('btnRecord').textContent = 'Recording...';
      $('btnToggleRecord').classList.add('recording'); $('btnToggleRecord').textContent = 'Press to Stop';
    } catch (e) { $('voiceStatus').textContent = 'Microphone access denied'; }
  }

  function stopRecording() {
    if (!isRecording || !mediaRecorder) return;
    isRecording = false; mediaRecorder.stop();
    $('voiceVisual').className = 'voice-visual processing';
    $('voiceStatus').textContent = 'Processing...';
    $('btnRecord').classList.remove('recording'); $('btnRecord').textContent = 'Hold to Record';
    $('btnToggleRecord').classList.remove('recording'); $('btnToggleRecord').textContent = 'Press to Record / Stop';
  }

  function toggleRecording() { if (isRecording) stopRecording(); else startRecording(); }

  async function processRecording() {
    try {
      const blob = new Blob(audioChunks, { type: 'audio/webm' });
      const wavBlob = await convertToWav(blob);
      $('voiceStatus').textContent = 'Sending to Musa3ed...';
      const resp = await api('/ask-web-audio', { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wavBlob });
      if (!resp.ok) throw new Error(`Server error ${resp.status}`);
      const data = await resp.json();
      $('voiceResponseText').textContent = data.text || 'No response';
      $('voiceVisual').className = 'voice-visual idle';
      $('voiceStatus').textContent = 'Press and hold to record';
      if (data.audio) { lastAudioB64 = data.audio; const btn = $('btnPlayResponse'); if (btn) btn.style.display = 'inline-block'; playAudioB64(data.audio); }
      loadHistory();
    } catch (e) { $('voiceVisual').className = 'voice-visual idle'; $('voiceStatus').textContent = 'Error: ' + e.message; }
  }

  async function convertToWav(blob) {
    const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    try {
      const arrayBuffer = await blob.arrayBuffer();
      const audioBuffer = await audioCtx.decodeAudioData(arrayBuffer);
      const sampleRate = audioBuffer.sampleRate;
      const channelData = audioBuffer.getChannelData(0);
      const length = channelData.length;
      const buffer = new ArrayBuffer(44 + length * 2);
      const view = new DataView(buffer);
      writeString(view, 0, 'RIFF'); view.setUint32(4, 36 + length * 2, true);
      writeString(view, 8, 'WAVE'); writeString(view, 12, 'fmt ');
      view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
      view.setUint32(24, sampleRate, true); view.setUint32(28, sampleRate * 2, true);
      view.setUint16(32, 2, true); view.setUint16(34, 16, true);
      writeString(view, 36, 'data'); view.setUint32(40, length * 2, true);
      let offset = 44;
      for (let i = 0; i < length; i++) {
        const s = Math.max(-1, Math.min(1, channelData[i]));
        view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7FFF, true); offset += 2;
      }
      return new Blob([buffer], { type: 'audio/wav' });
    } finally { audioCtx.close(); }
  }

  function writeString(view, offset, str) { for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i)); }

  function getVolume() {
    const v = localStorage.getItem('m3_volume');
    if (v == null) return 1;
    const n = parseFloat(v);
    return Number.isFinite(n) && n >= 0 && n <= 1 ? n : 1;
  }

  function playAudioB64(b64) {
    if (!b64) return;
    try {
      const raw = atob(b64); const len = raw.length;
      const audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
      const buffer = audioCtx.createBuffer(1, len, 24000);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < len; i++) data[i] = (raw.charCodeAt(i) - 128) / 128;
      const gainNode = audioCtx.createGain();
      gainNode.gain.value = getVolume();
      gainNode.connect(audioCtx.destination);
      const source = audioCtx.createBufferSource();
      source.buffer = buffer; source.connect(gainNode); source.start();
      source.onended = () => audioCtx.close();
    } catch (e) { console.error('Audio playback error:', e); }
  }

  function playLastAudio() { if (lastAudioB64) playAudioB64(lastAudioB64); }

  // ── History ────────────────────────────────────────
  async function loadHistory() {
    if (!connected) return;
    try {
      const items = await apiJson('/history');
      const el = $('historyList'); if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No conversation yet. Start talking!</div>'; return; }
      el.innerHTML = items.map((h) => `<div class="history-msg ${escAttr(h.role)}"><div class="msg-role">${escHtml(h.role === 'user' ? 'You' : 'Musa3ed')}</div><div>${escHtml(h.text)}</div></div>`).join('');
      el.scrollTop = el.scrollHeight;
    } catch (e) { /* ignore */ }
  }

  async function clearHistory() {
    if (!connected) return;
    const ok = await showConfirm('Clear all conversation history?');
    if (!ok) return;
    try { await api('/history', { method: 'DELETE' }); loadHistory(); showToast('History cleared', 'success'); }
    catch (e) { showToast('Failed to clear history', 'error'); }
  }

  // ── Apps Data ──────────────────────────────────────
  async function loadAppsData() {
    if (!connected) return;
    await Promise.all([loadReminders(), loadAlarms(), loadContacts(), loadMessages(), loadNotes(), loadTasks()]);
  }

  async function loadMessages() {
    try {
      const items = await apiJson('/messages');
      const el = $('messagesList');
      if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No messages yet</div>'; return; }
      el.innerHTML = items.map((m) => {
        const from = m.from_user_id ? `User ${String(m.from_user_id).slice(0, 8)}` : 'Device';
        const date = m.created_at ? new Date(m.created_at * 1000).toLocaleString() : '';
        const unread = !m.read_at ? ' item-unread' : '';
        return `<div class="item-row${unread}" data-id="${escAttr(m.id)}" onclick="M3.markMessageRead('${escAttr(m.id)}');this.classList.remove('item-unread')">
          <div class="item-text"><strong>${escHtml(from)}</strong> <span class="item-sub">${escHtml(date)}</span><div class="item-sub">${escHtml((m.body || '').substring(0, 120))}</div></div>
        </div>`;
      }).join('');
    } catch (e) {
      const el = $('messagesList');
      if (el) el.innerHTML = '<div class="empty-state">Sign in to see messages</div>';
    }
  }

  async function markMessageRead(mid) {
    if (!connected || !mid) return;
    try {
      await api(`/messages/${encodeURIComponent(mid)}/read`, { method: 'POST' });
    } catch (e) { /* ignore */ }
  }

  async function loadReminders() {
    try {
      const items = await apiJson('/reminders?fmt=json');
      _cachedAppsData.reminders = items;
      renderReminders(items);
    } catch (e) { setListError('remindersList'); }
  }

  function renderReminders(items) {
    const filter = _activeFilters.reminder || 'all';
    let filtered = items;
    if (filter === 'active') filtered = items.filter(i => !i.completed);
    else if (filter === 'completed') filtered = items.filter(i => i.completed);
    const el = $('remindersList'); if (!el) return;
    if (!filtered.length) { el.innerHTML = '<div class="empty-state">No reminders</div>'; return; }
    el.innerHTML = filtered.map(i => {
      const checked = i.completed ? 'checked' : '';
      const doneClass = i.completed ? ' item-done' : '';
      const priClass = `priority-${i.priority || 'medium'}`;
      const due = i.due_date ? `<span class="item-badge">${escHtml(i.due_date)}</span>` : '';
      return `<div class="item-row${doneClass}">
        <label class="item-check"><input type="checkbox" ${checked} onchange="M3.toggleItem('reminder','${escAttr(i.id)}')"><span class="checkmark"></span></label>
        <div class="item-text"><span class="${priClass}">${escHtml(i.text)}</span>${due}</div>
        <button class="item-del" onclick="M3.deleteItem('reminder','${escAttr(i.id)}')">&times;</button>
      </div>`;
    }).join('');
  }

  async function loadAlarms() {
    try {
      const items = await apiJson('/alarms?fmt=json');
      _cachedAppsData.alarms = items;
      const el = $('alarmsList'); if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No alarms</div>'; return; }
      el.innerHTML = items.map(i => {
        const enabledClass = i.enabled ? '' : ' item-disabled';
        const repeat = i.repeat && i.repeat !== 'none' ? `<span class="item-badge">${escHtml(i.repeat)}</span>` : '';
        return `<div class="item-row${enabledClass}">
          <label class="toggle-switch"><input type="checkbox" ${i.enabled ? 'checked' : ''} onchange="M3.toggleAlarm('${escAttr(i.id)}')"><span class="toggle-slider"></span></label>
          <div class="item-text"><strong>${escHtml(i.time)}</strong> ${escHtml(i.text || '')} ${repeat}</div>
          <button class="item-del" onclick="M3.deleteItem('alarm','${escAttr(i.id)}')">&times;</button>
        </div>`;
      }).join('');
    } catch (e) { setListError('alarmsList'); }
  }

  async function loadContacts() {
    try {
      const items = await apiJson('/contacts?fmt=json');
      _cachedAppsData.contacts = items;
      const el = $('contactsList'); if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No contacts</div>'; return; }
      el.innerHTML = items.map(i => {
        const rel = i.relationship ? `<span class="item-badge">${escHtml(i.relationship)}</span>` : '';
        const linked = i.user_id ? '<span class="item-badge warm">Linked</span>' : '';
        const details = [i.phone, i.email].filter(Boolean).map(d => escHtml(d)).join(' &middot; ');
        return `<div class="item-row item-expandable" onclick="this.classList.toggle('expanded')">
          <div class="item-text"><strong>${escHtml(i.name)}</strong> ${rel} ${linked}
            <div class="item-sub">${details || 'No details'}</div>
            <div class="item-expand-content">${i.birthday ? '<div>Birthday: ' + escHtml(i.birthday) + '</div>' : ''}${i.notes ? '<div>' + escHtml(i.notes) + '</div>' : ''}</div>
          </div>
          <button class="item-del" onclick="event.stopPropagation();M3.deleteItem('contact','${escAttr(i.id)}')">&times;</button>
        </div>`;
      }).join('');
    } catch (e) { setListError('contactsList'); }
  }

  async function loadNotes() {
    try {
      const items = await apiJson('/notes?fmt=json');
      _cachedAppsData.notes = items;
      const el = $('notesList'); if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No notes</div>'; return; }
      el.innerHTML = items.map(i => {
        const cat = i.category && i.category !== 'general' ? `<span class="item-badge">${escHtml(i.category)}</span>` : '';
        const pin = i.pinned ? '<span class="pin-icon">&#128204;</span>' : '';
        return `<div class="item-row">
          <div class="item-text">${pin}<strong>${escHtml(i.title || 'Untitled')}</strong> ${cat}<div class="item-sub">${escHtml((i.content || '').substring(0, 80))}</div></div>
          <button class="item-del" onclick="M3.deleteItem('note','${escAttr(i.id)}')">&times;</button>
        </div>`;
      }).join('');
    } catch (e) { setListError('notesList'); }
  }

  async function loadTasks() {
    try {
      const items = await apiJson('/tasks?fmt=json');
      _cachedAppsData.tasks = items;
      renderTasks(items);
    } catch (e) { setListError('tasksList'); }
  }

  function renderTasks(items) {
    const filter = _activeFilters.task || 'all';
    let filtered = items;
    if (filter === 'active') filtered = items.filter(i => !i.completed);
    else if (filter === 'completed') filtered = items.filter(i => i.completed);
    const el = $('tasksList'); if (!el) return;
    if (!filtered.length) { el.innerHTML = '<div class="empty-state">No tasks</div>'; return; }
    el.innerHTML = filtered.map(i => {
      const checked = i.completed ? 'checked' : '';
      const doneClass = i.completed ? ' item-done' : '';
      const priClass = `priority-${i.priority || 'medium'}`;
      const due = i.due_date ? `<span class="item-badge">${escHtml(i.due_date)}</span>` : '';
      const cat = i.category && i.category !== 'general' ? `<span class="item-badge">${escHtml(i.category)}</span>` : '';
      return `<div class="item-row${doneClass}">
        <label class="item-check"><input type="checkbox" ${checked} onchange="M3.toggleItem('task','${escAttr(i.id)}')"><span class="checkmark"></span></label>
        <div class="item-text"><span class="${priClass}">${escHtml(i.title)}</span> ${due} ${cat}${i.description ? '<div class="item-sub">' + escHtml(i.description.substring(0, 60)) + '</div>' : ''}</div>
        <button class="item-del" onclick="M3.deleteItem('task','${escAttr(i.id)}')">&times;</button>
      </div>`;
    }).join('');
  }

  function filterItems(type, filter, btn) {
    _activeFilters[type] = filter;
    const parent = btn.parentElement;
    parent.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    if (type === 'reminder' && _cachedAppsData.reminders) renderReminders(_cachedAppsData.reminders);
    if (type === 'task' && _cachedAppsData.tasks) renderTasks(_cachedAppsData.tasks);
  }

  async function toggleItem(type, id) {
    const endpoints = { reminder: '/reminders', task: '/tasks' };
    try {
      await api(endpoints[type], { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, toggle: true }) });
      loadAppsData(); loadStats();
    } catch (e) { showToast('Failed to update', 'error'); }
  }

  async function toggleAlarm(id) {
    try {
      const item = (_cachedAppsData.alarms || []).find(a => a.id === id);
      if (!item) return;
      await api('/alarms', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, enabled: !item.enabled }) });
      loadAlarms();
    } catch (e) { showToast('Failed to update', 'error'); }
  }

  function setListError(elId) { const el = $(elId); if (el) el.innerHTML = '<div class="empty-state">Connect and log in to view data</div>'; }

  async function deleteItem(type, id) {
    const ok = await showConfirm(`Delete this ${type}?`);
    if (!ok) return;
    const endpoints = { reminder: '/reminders', alarm: '/alarms', contact: '/contacts', note: '/notes', task: '/tasks' };
    try {
      await api(`${endpoints[type]}?id=${encodeURIComponent(id)}`, { method: 'DELETE' });
      loadAppsData(); loadStats(); showToast(`${type} deleted`, 'success');
    } catch (e) { showToast('Failed to delete', 'error'); }
  }

  // ── Memory / Knowledge ─────────────────────────────
  async function loadMemory() {
    if (!connected) return;
    try {
      const stats = await apiJson('/knowledge/stats');
      const el = $('memTotal'); if (el) el.textContent = stats.total || 0;
      const catEl = $('memCategories');
      if (catEl && stats.categories) {
        catEl.innerHTML = Object.entries(stats.categories).map(([k, v]) =>
          `<div class="stat-item"><span>${escHtml(k)}</span><span>${v}</span></div>`
        ).join('');
      }
      const items = await apiJson('/knowledge');
      renderKnowledge(items);
    } catch (e) { /* ignore */ }
  }

  function renderKnowledge(items) {
    const el = $('knowledgeList'); if (!el) return;
    if (!items.length) { el.innerHTML = '<div class="empty-state">No memories yet. Chat with Musa3ed to build knowledge!</div>'; return; }
    el.innerHTML = items.map(i => {
      const cat = `<span class="item-badge">${escHtml(i.category || 'general')}</span>`;
      const imp = Math.round((i.importance || 0.5) * 100);
      return `<div class="item-row">
        <div class="item-text"><strong>${escHtml(i.subject || 'Memory')}</strong> ${cat}
          <div class="item-sub">${escHtml(i.content || '')}</div>
          <div class="item-meta">Importance: ${imp}% &middot; Accessed: ${i.access_count || 0}x</div>
        </div>
        <button class="item-del" onclick="M3.deleteKnowledge('${escAttr(i.id)}')">&times;</button>
      </div>`;
    }).join('');
  }

  async function searchMemory() {
    if (!connected) return;
    const q = $('memSearch').value.trim();
    try {
      const items = q ? await apiJson(`/knowledge/search?q=${encodeURIComponent(q)}`) : await apiJson('/knowledge');
      renderKnowledge(items);
    } catch (e) { /* ignore */ }
  }

  async function deleteKnowledge(id) {
    const ok = await showConfirm('Delete this memory?');
    if (!ok) return;
    try { await api(`/knowledge?id=${encodeURIComponent(id)}`, { method: 'DELETE' }); loadMemory(); showToast('Memory deleted', 'success'); }
    catch (e) { showToast('Failed to delete', 'error'); }
  }

  // ── Profile ────────────────────────────────────────
  function initProfileVolume() {
    const volEl = $('profileVolume');
    if (!volEl) return;
    volEl.value = Math.round(getVolume() * 100);
    const lbl = $('profileVolumeLabel'); if (lbl) lbl.textContent = volEl.value + '%';
    volEl.oninput = function() {
      localStorage.setItem('m3_volume', String(Number(this.value) / 100));
      const l = $('profileVolumeLabel'); if (l) l.textContent = this.value + '%';
    };
  }

  async function loadProfile() {
    if (!connected) return;
    try {
      const p = await apiJson('/profile');
      const set = (id, val) => { const el = $(id); if (el) el.value = val; };
      set('profName', p.name || ''); set('profLang', p.language || 'English');
      set('profInterests', (p.interests || []).join(', ')); set('profNotes', p.notes || '');
    } catch (e) { /* ignore */ }
    initProfileVolume();
  }

  async function saveProfile(event) {
    event.preventDefault(); if (!connected) return;
    const body = { name: $('profName').value, language: $('profLang').value,
      interests: $('profInterests').value.split(',').map(s => s.trim()).filter(Boolean),
      notes: $('profNotes').value };
    try {
      await api('/profile', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      showToast('Profile saved!', 'success');
    } catch (e) { showToast('Failed to save profile', 'error'); }
  }

  // ── Devices ────────────────────────────────────────
  async function loadDevices() {
    if (!connected) return;
    try {
      const items = await apiJson('/devices');
      const el = $('devicesList'); if (!el) return;
      if (!items.length) { el.innerHTML = '<div class="empty-state">No devices</div>'; return; }
      el.innerHTML = items.map(i => `<div class="item-row">
        <div class="item-text"><strong>${escHtml(i.name)}</strong>
          <div class="item-sub">ID: ${escHtml(i.id)} &middot; Key: <code>${escHtml(i.api_key)}</code></div>
        </div>
      </div>`).join('');
    } catch (e) { /* ignore */ }
  }

  // ── USB Serial ─────────────────────────────────────
  async function toggleSerial() {
    if (serialPort) { await disconnectSerial(); return; }
    if (!navigator.serial) { showToast('WebSerial not supported. Use Chrome 89+ or Edge 89+.', 'error'); return; }
    try {
      serialPort = await navigator.serial.requestPort();
      await serialPort.open({ baudRate: 115200 });
      const encoder = new TextEncoderStream();
      encoder.readable.pipeTo(serialPort.writable);
      serialWriter = encoder.writable.getWriter();
      const decoder = new TextDecoderStream();
      serialPort.readable.pipeTo(decoder.writable);
      serialReader = decoder.readable.getReader();
      $('btnSerial').textContent = 'Disconnect USB';
      $('serialStatus').textContent = 'Connected (115200 baud)';
      $('serialConfigCard').style.opacity = '1'; $('serialConfigCard').style.pointerEvents = 'auto';
      $('serialInput').disabled = false;
      readSerialLoop();
    } catch (e) { consolePrint('Connection failed: ' + e.message, 'err'); serialPort = null; serialWriter = null; serialReader = null; }
  }

  async function disconnectSerial() {
    try { if (serialReader) { await serialReader.cancel(); } if (serialWriter) { await serialWriter.close(); } if (serialPort) { await serialPort.close(); } } catch {}
    serialReader = null; serialWriter = null; serialPort = null;
    $('btnSerial').textContent = 'Connect USB'; $('serialStatus').textContent = 'Not connected';
    $('serialConfigCard').style.opacity = '0.5'; $('serialConfigCard').style.pointerEvents = 'none';
    $('serialInput').disabled = true;
  }

  async function readSerialLoop() {
    let partial = '';
    while (serialReader) {
      try {
        const { value, done } = await serialReader.read();
        if (done) break;
        if (value) {
          partial += value;
          const lines = partial.split('\n'); partial = lines.pop();
          for (const line of lines) { const t = line.trim(); if (t) { consolePrint(t, 'rx'); if (t.includes('CONFIG_SAVED')) showToast('Configuration saved! Device is rebooting.', 'success'); } }
        }
      } catch (e) { consolePrint('Serial error: ' + e.message, 'err'); await disconnectSerial(); break; }
    }
  }

  async function sendSerialData(data) { if (!serialWriter) return; await serialWriter.write(data + '\n'); consolePrint('> ' + data, 'tx'); }
  function sendSerialCmd(event) { event.preventDefault(); const inp = $('serialInput'); const cmd = inp.value.trim(); if (cmd) { sendSerialData(cmd); inp.value = ''; } }
  function sendSerialConfig(event) {
    event.preventDefault();
    const ssid = $('cfgSSID').value, pass = $('cfgPass').value, host = $('cfgHost').value, key = $('cfgKey').value;
    if (!ssid || !host || !key) { showToast('SSID, Host, and Key are required.', 'error'); return; }
    sendSerialData(`CFG|${ssid}|${pass}|${host}|${key}`);
  }
  function consolePrint(msg, type = 'info') {
    const el = $('serialConsole'); if (!el) return;
    const line = document.createElement('div'); line.textContent = msg;
    if (type === 'rx') line.style.color = '#a5f3fc';
    if (type === 'tx') line.style.color = '#f093fb';
    if (type === 'err') line.style.color = '#f5576c';
    el.appendChild(line); el.scrollTop = el.scrollHeight;
  }
  function clearConsole() { const el = $('serialConsole'); if (el) el.innerHTML = ''; }

  // ── Utility ────────────────────────────────────────
  function escHtml(str) { if (str == null) return ''; const div = document.createElement('div'); div.textContent = String(str); return div.innerHTML; }
  function escAttr(str) { if (str == null) return ''; return String(str).replace(/&/g, '&amp;').replace(/'/g, '&#39;').replace(/"/g, '&quot;'); }

  // ── Initialization ─────────────────────────────────
  function init() {
    $$('.nav-btn').forEach(btn => btn.addEventListener('click', () => showPage(btn.dataset.page)));
    $$('.tab').forEach(tab => {
      tab.addEventListener('click', () => {
        const tabId = tab.dataset.tab;
        $$('.tab').forEach(t => t.classList.remove('active')); tab.classList.add('active');
        $$('.tab-content').forEach(c => c.classList.remove('active'));
        const content = $(`tab-${tabId}`); if (content) content.classList.add('active');
      });
    });

    // Login / Register form toggles
    const toRegister = $('loginToRegister');
    const toLogin = $('registerToLogin');
    if (toRegister) toRegister.addEventListener('click', (e) => { e.preventDefault(); $('loginForm').classList.add('hidden'); $('registerForm').classList.remove('hidden'); $('loginError').textContent = ''; const sub = $('loginSubtitle'); if (sub) sub.textContent = 'Create an account'; });
    if (toLogin) toLogin.addEventListener('click', (e) => { e.preventDefault(); $('registerForm').classList.add('hidden'); $('loginForm').classList.remove('hidden'); $('registerError').textContent = ''; $('registerSuccess').textContent = ''; const sub = $('loginSubtitle'); if (sub) sub.textContent = 'Sign in to continue'; });

    // Same-origin: hide Server URL on login/register (backend is this origin)
    if (isSameOrigin) {
      const wrap1 = $('loginServerUrlWrap'); if (wrap1) wrap1.classList.add('hidden');
      const wrap2 = $('registerServerUrlWrap'); if (wrap2) wrap2.classList.add('hidden');
    }

    const savedUrl = localStorage.getItem('m3_backend') || '';
    const effectiveUrl = isSameOrigin ? window.location.origin : savedUrl;
    const urlInput = $('backendUrl');
    if (urlInput && effectiveUrl) urlInput.value = effectiveUrl;
    const loginUrl = $('loginServerUrl'); if (loginUrl && effectiveUrl) loginUrl.value = effectiveUrl;
    const regUrl = $('registerServerUrl'); if (regUrl && effectiveUrl) regUrl.value = effectiveUrl;

    if (effectiveUrl && authToken) {
      fetch(effectiveUrl.replace(/\/$/, '') + '/me', { headers: { 'Authorization': `Bearer ${authToken}` }, credentials: 'include' })
        .then(async (r) => {
          if (r.ok) {
            currentUser = await r.json();
            backendUrl = effectiveUrl;
            connected = true;
            startPolling();
            setLoggedIn(true);
            showToast(`Connected as ${currentUser.username}`, 'success');
          } else {
            setLoggedIn(false);
          }
        })
        .catch(() => { setLoggedIn(false); });
    } else {
      setLoggedIn(false);
    }

    if (!navigator.serial) { const btn = $('btnSerial'); if (btn) { btn.textContent = 'USB Not Supported'; btn.disabled = true; } }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  return {
    showPage, toggleSidebar, connectBackend, disconnectBackend,
    submitLogin, submitRegister, toggleDifferentServer,
    vbtn, trigger, startRecording, stopRecording, toggleRecording, playLastAudio,
    clearHistory, loadAppsData, deleteItem, toggleItem, toggleAlarm, filterItems,
    openModal, closeModal, submitModal, showConfirm, doConfirm, cancelConfirm,
    saveProfile, loadDevices, deleteKnowledge, searchMemory, loadMemory,
    loadMessages, markMessageRead,
    toggleSerial, sendSerialCmd, sendSerialConfig, clearConsole,
  };
})();
