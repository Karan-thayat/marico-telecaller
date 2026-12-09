/* Evaluator view. Thin client: all facts and decisions come from the backend.
   Voice modes:
     local   - microphone audio is cut into utterances here (energy VAD), sent as WAV to /audio (server Whisper STT),
               and each agent utterance is played from /api/calls/{id}/utterances/{n}/audio (server Piper TTS).
               The microphone stays open while the agent speaks, so the retailer can interrupt (barge-in).
     browser - Chrome Web Speech API for recognition and speechSynthesis for output (needs Chrome + internet).
               No barge-in here: use "Stop speaking / Correct order".
     text    - typing only; for functional checks, never counted as a voice test.
   Turn safety: every retailer turn says which agent utterance it answers (in_reply_to) and carries a one-time id;
   the page reports what happened to each agent utterance's audio (completed / interrupted / failed).
   The page never decides that an order is confirmed, and it never stores or uploads audio except the one utterance
   being recognised. */
const $ = (id) => document.getElementById(id);
const app = { retailers: [], selected: null, session: null, result: null, micState: 'idle', mode: 'text', channel: 'text', health: null, tab: 'orders', events: [],
  playing: null, detail: null, calls: [], voiceTest: { microphone: null, speaker: null, recognition: null }, noBargeFor: null };
window.__app = app;
const STORE = { call: 'marico.call', calls: 'marico.testCalls', checks: 'marico.voiceChecks' };

async function api(path, options = {}) {
  const response = await fetch(path, { headers: options.body && !(options.body instanceof Blob) ? { 'content-type': 'application/json' } : {}, ...options });
  const data = await response.json().catch(() => ({}));
  return { status: response.status, data };
}
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const rupees = (paise) => (paise / 100).toFixed(2);
const turnId = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : 't-' + Date.now() + '-' + Math.random().toString(16).slice(2));
const store = { get: (k, d) => { try { return JSON.parse(sessionStorage.getItem(k)) ?? d; } catch (e) { return d; } }, set: (k, v) => { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }, del: (k) => { try { sessionStorage.removeItem(k); } catch (e) {} } };
function setMic(state) { app.micState = state; $('micState').textContent = 'mic ' + state; $('micState').className = 'tag ' + (state === 'listening' ? 'good' : state === 'error' ? 'bad' : ''); app.events.push(['mic', state, Date.now()]); }

/* ------------------------------------------------------------------ boot */
async function boot() {
  const { data } = await api('/api/health');
  app.health = data;
  const info = data.nlu_info || {};
  $('nluTag').textContent = 'Understanding: ' + (info.model ? info.model : 'rule parser');
  $('nluTag').title = info.note || '';
  renderVoiceAvailability();
  $('mode').onchange = () => { app.mode = $('mode').value; stopListening(); stopSpeaking('interrupted'); renderVoiceAvailability(true); if (app.session && !app.result?.ended) afterAgent(); };
  $('clock').value = data.now.slice(0, 16);
  app.calls = store.get(STORE.calls, []);
  app.voiceTest = store.get(STORE.checks, app.voiceTest);
  renderTabs(); renderReadiness(); renderChecks();
  await refreshRetailers();
  await refreshState();
  const saved = store.get(STORE.call, null);
  if (saved && saved.sid) offerResume(saved);
}

/* ------------------------------------------------------------------ voice availability: say why, say how to fix, never pass typing off as voice */
function renderVoiceAvailability(keepMode = false) {
  const v = app.health?.voice || {};
  const hasWebSpeech = !!(window.SpeechRecognition || window.webkitSpeechRecognition);
  $('voiceTag').textContent = v.available ? 'Local voice: ' + v.stt : 'Local voice: NOT available — see panel 2';
  $('voiceTag').className = 'tag ' + (v.available ? 'good' : 'bad');
  $('voiceTag').title = v.available ? '' : (v.reason || '');
  if (!keepMode) {
    const options = [`<option value="local" ${v.available ? '' : 'disabled'}>Local speech (offline Whisper + Piper)${v.available ? '' : ' — unavailable, see the message below'}</option>`];
    if (hasWebSpeech) options.push('<option value="browser">Browser speech (Chrome Web Speech API; needs internet; not verified by the build)</option>');
    options.push('<option value="text">Typed test mode (no voice)</option>');
    $('mode').innerHTML = options.join('');
    app.mode = v.available ? 'local' : 'text';            // never switched to another speech engine behind the user's back
    $('mode').value = app.mode;
  }
  const banner = $('voiceBanner');
  if (v.available) {
    banner.hidden = app.mode !== 'text';
    banner.className = 'banner';
    banner.innerHTML = 'Typed test mode is selected. Typed turns exercise the ordering logic only; <b>this is not a voice test</b>. Choose “Local speech” to use the microphone.';
    return;
  }
  const steps = (v.fix_steps && v.fix_steps.length ? v.fix_steps : [v.fix]).filter(Boolean);
  banner.hidden = false; banner.className = 'banner bad';
  banner.innerHTML = `<b>Local voice is not available on this server, so this page is in typed test mode. This is not a voice demo.</b><br>
    Reason: ${esc(v.reason || 'unknown')}<br>
    ${steps.length ? 'Fix, in a terminal in the project folder:' + steps.map((x) => `<br><code>${esc(x)}</code>`).join('') + '<br>then restart the server and reload this page.' : ''}
    <br><span class="hint">Server Python: ${esc(v.python || '?')} · models folder: ${esc(v.models_dir || '?')}. Full step-by-step check: <code>python scripts/voice_doctor.py</code> or “Full voice check” in panel 4.</span>
    ${app.mode === 'browser' ? '<br><span class="hint">Browser speech is selected instead: it uses Google\'s service through Chrome and has not been verified by the build.</span>' : ''}`;
}
async function refreshVoiceStatus() {
  const { data } = await api('/api/health');
  if (data && data.voice) { app.health = data; renderVoiceAvailability(true); renderReadiness(); }
}

/* ------------------------------------------------------------------ call list */
async function refreshRetailers() {
  const { data } = await api('/api/retailers');
  app.retailers = data.retailers;
  renderRetailers();
}
function renderRetailers() {
  const filter = $('filter').value, q = $('search').value.toLowerCase();
  const rows = app.retailers.filter((r) => (filter === 'all' || (filter === 'eligible') === r.eligible) && (!q || `${r.retailer_id} ${r.name} ${r.city} ${r.language}`.toLowerCase().includes(q)));
  $('retailers').innerHTML = rows.map((r) => `<div class="ret ${app.selected === r.retailer_id ? 'sel' : ''}" data-id="${r.retailer_id}">
      <div><b>${r.retailer_id}</b> ${esc(r.name)} <small>· ${esc(r.city)} · ${esc(r.language)} · ${r.distributor_id}</small></div>
      <span class="tag ${r.eligible ? 'good' : r.blocked_by === 'do_not_call' ? 'bad' : 'warn'}">${r.eligible ? (r.callback_due ? 'callback due' : 'eligible') : r.blocked_by}</span>
      <small>window ${r.calling_window} · ${r.due_skus} SKU due · ₹${rupees(r.value_at_stake_paise)} at stake</small></div>`).join('') || '<div class="hint" style="padding:8px">No retailers match.</div>';
  document.querySelectorAll('.ret').forEach((el) => el.onclick = () => selectRetailer(el.dataset.id));
}
async function selectRetailer(id) {
  app.selected = id; renderRetailers();
  const { data } = await api('/api/retailers/' + id);
  const e = data.eligibility, p = data.profile;
  $('start').disabled = false; $('blocked').innerHTML = '';
  $('stDist').value = p.distributor_id;
  $('detail').innerHTML = `<div class="kv"><b>Retailer</b><span>${esc(p.name)}, ${esc(p.city)} (${esc(p.preferred_language)})</span>
    <b>Distributor</b><span>${p.distributor_id} · window ${p.calling_window} · every ${p.purchase_frequency_days} days</span>
    <b>Eligibility</b><span>${e.eligible ? 'eligible' : 'blocked: ' + e.blocked_by} — ${esc(e.reasons.join('; '))}</span>
    <b>Hint</b><span>${esc(p.cross_sell_opportunity)}</span></div>
    <table style="margin-top:6px"><tr><th>SKU</th><th>Product</th><th>Last</th><th>Avg/mo</th><th>Days</th><th>Stock</th></tr>
    ${data.history.map((h) => `<tr><td>${h.sku_id}</td><td>${esc(h.family)} · ${esc(h.pack_size)}</td><td>${h.last_qty}</td><td>${h.avg_monthly_qty}</td><td>${h.days_since}</td><td>${h.stock ?? 'unverified'}</td></tr>`).join('')}</table>
    <div class="hint">Evaluator-only view. The agent discloses none of this until the retailer is verified.</div>`;
}

/* ------------------------------------------------------------------ call control */
async function startCall() {
  if (!app.selected) return;
  stopListening(); stopSpeaking('interrupted');
  $('transcript').innerHTML = ''; $('blocked').innerHTML = ''; $('resumeBanner').hidden = true;
  app.channel = app.mode;
  const { status, data } = await api('/api/calls', { method: 'POST', body: JSON.stringify({ retailer_id: app.selected, demo_override: $('override').checked, channel: app.mode }) });
  if (status !== 200) {
    const e = data.eligibility || {};
    const next = e.next_allowed_at ? ` Next attempt allowed from ${esc(e.next_allowed_at.slice(11, 16))} (demo clock).` : '';
    $('blocked').innerHTML = `<div class="banner ${e.overridable ? '' : 'bad'}"><b>Call not started: ${esc(e.blocked_by || data.error)}</b> — ${esc((e.reasons || []).join('; '))}.${next}<br>
      ${esc(e.explanation || '')}
      ${e.overridable ? '<br><button id="overrideStart" class="primary">Start this call with the demo override</button> <span class="hint">Timing rules only. Do-not-call and opt-out are never overridden.</span>'
        : '<br><span class="hint">This block cannot be overridden.</span>'}
      <br><span class="hint">“Reset demo state” also clears call history, but it deletes this demo\'s records; use “Export evidence” first.</span></div>`;
    const b = $('overrideStart');
    if (b) b.onclick = () => { $('override').checked = true; startCall(); };
    return;
  }
  app.session = data.session_id; app.noBargeFor = null;
  store.set(STORE.call, { sid: data.session_id, retailer: app.selected, channel: app.channel });
  app.calls.push({ session_id: data.session_id, retailer_id: app.selected, channel: app.channel, started: new Date().toISOString(), tester_verdict: 'not judged', scenario: '', notes: '' });
  store.set(STORE.calls, app.calls); renderChecks();
  $('tvVerdict').value = 'not judged'; $('tvScenario').value = ''; $('tvNotes').value = '';
  addMessage('system', `Simulated outbound call to ${app.selected} started (${data.session_id}).`);
  await applyResult(data);
  refreshRetailers();
}
function turnMeta(extra = {}) {
  return { in_reply_to: app.result?.last_agent_utterance ?? undefined, client_turn_id: turnId(), ...extra };
}
async function sendText(text, extra = {}) {
  if (!app.session || app.result?.ended) return;
  addMessage('retailer', text || '(silence)', extra.label);
  const { data } = await api(`/api/calls/${app.session}/turn`, { method: 'POST', body: JSON.stringify({ text, ...turnMeta(extra.meta) }) });
  if (data.stale) addMessage('system', 'That reply arrived late (it answered an earlier question) and was discarded.');
  if (data.echo) addMessage('system', 'That audio matched the assistant\'s own voice and was ignored.');
  await applyResult(data);
}
async function sendAudio(blob, info = {}) {
  if (!app.session || app.result?.ended) return;
  setMic('transcribing');
  const q = new URLSearchParams({ client_turn_id: turnId() });
  if (info.replyTo != null) q.set('in_reply_to', info.replyTo);
  if (info.barge) { q.set('barge_in', '1'); q.set('interrupted_utterance', info.barge.uid); q.set('played_ms', info.barge.played_ms); if (info.barge.duration_ms) q.set('duration_ms', info.barge.duration_ms); }
  const { status, data } = await api(`/api/calls/${app.session}/audio?${q}`, { method: 'POST', body: blob });
  if (status !== 200) {
    addMessage('system', 'Your speech could not be processed: ' + (data.error || status) + (data.fix ? ' — ' + data.fix : '') + ' Nothing was changed in the call. You can type your reply.');
    setMic('error'); if (data.voice_failed || status === 503) { refreshVoiceStatus(); runDiagnostics(false); }
    return;
  }
  const h = data.heard || {}; app.lastHeard = h;
  const label = `voice · ${h.language} · ${h.audio_seconds}s audio · STT ${h.stt_seconds}s` + (info.barge ? ' · interrupted the assistant' : '');
  if (data.echo) addMessage('system', `Ignored microphone audio that matched the assistant's own voice: “${h.text}”`);
  else if (data.stale) addMessage('system', `Discarded a late reply (it answered an earlier question): “${h.text}”`);
  else addMessage('retailer', h.text || '(nothing recognised)', label);
  await applyResult(data, false, info);
}
async function hangup() {
  if (!app.session) return;
  stopListening(); stopSpeaking('interrupted');
  const { data } = await api(`/api/calls/${app.session}/hangup`, { method: 'POST' });
  addMessage('system', 'Call disconnected by evaluator.');
  await applyResult(data, true);
}
function showState(data) {
  app.result = data; app.turns = (app.turns || 0) + 1;
  const live = !data.ended;
  $('callTag').textContent = live ? 'call live' : 'call ended'; $('callTag').className = 'tag ' + (live ? 'good' : '');
  $('langTag').textContent = 'lang: ' + data.language; $('phaseTag').textContent = `${data.phase}${data.pending ? ' · ' + data.pending : ''}${data.verified ? ' · verified' : ' · unverified'}`;
  $('hangup').disabled = !live; $('text').disabled = !live; $('send').disabled = !live; $('stopSpeak').disabled = !live;
  const n = data.nlu || {};
  if (n.used && n.used === n.requested && app.health?.nlu_info?.model) {
    app.health.nlu_info.llm_live_verified = true;
    renderReadiness();
  }
  const fellBack = n.requested && n.requested !== 'rules' && n.fallback_reason;
  $('llmWarn').hidden = !fellBack;
  if (fellBack) { $('llmWarn').textContent = `LLM not used for the last turn (${n.fallback_reason}); rule parser answered`; $('llmWarn').title = 'Orders, prices and stock are unaffected: they never depend on the model.'; }
  renderBasket(data);
  refreshState(); refreshDetail();
  if (!live) { setMic('idle'); store.del(STORE.call); refreshRetailers(); }
}
async function applyResult(data, silent = false, info = {}) {
  if (!data || data.error) { addMessage('system', 'Request failed: ' + (data?.error || 'no response')); return; }
  if (data.duplicate) return;                                   // this turn was already processed once
  showState(data);
  const live = !data.ended;
  if (info.barge) {
    // An interruption that turned out to be the assistant's own voice or noise. Twice in a row: stop listening while it speaks.
    app.bargeMisfires = (data.echo || data.not_understood) ? (app.bargeMisfires || 0) + 1 : 0;
    if (app.bargeMisfires >= 2 && $('duplex').checked) {
      $('duplex').checked = false;
      addMessage('system', 'The microphone seems to be picking up the assistant\'s own voice, so interrupting by voice is now off. Use headphones, or press “Stop speaking / Correct order”.');
    }
  }
  if (data.echo && info.barge) {                                // false alarm: the microphone heard the assistant, not the retailer
    app.noBargeFor = info.barge.uid;
    await playUtterance(info.barge.uid, data.language, app.lastAgentText || '', false);
    if (live && !app.playing) afterAgent();
    return;
  }
  if (data.reply) { addMessage('agent', data.reply, data.is_readback ? 'order read-back' : ''); app.lastAgentText = data.reply; }
  let status = 'none';
  if (data.reply && !silent) status = await speak(data);
  if (live && status !== 'barged') afterAgent();
}
function afterAgent() { if (app.mode === 'local') listenLocal(); else if (app.mode === 'browser') listenBrowser(); else setMic('off — typed test mode (not voice)'); }

/* ------------------------------------------------------------------ reconnect after a page reload */
async function offerResume(saved) {
  const { status, data } = await api('/api/calls/' + saved.sid);
  if (status !== 200 || data.session.phase === 'closed') { store.del(STORE.call); return; }
  $('resumeSid').textContent = saved.sid; $('resumeBanner').hidden = false;
  $('resumeBtn').onclick = async () => {
    $('resumeBanner').hidden = true;
    app.session = saved.sid; app.selected = saved.retailer; app.channel = saved.channel || 'text';
    $('transcript').innerHTML = '';
    for (const t of data.transcript) addMessage(t.speaker === 'agent' ? 'agent' : t.speaker === 'retailer' ? 'retailer' : 'system', t.text, t.speaker === 'retailer' ? 'before reload' : '');
    addMessage('system', 'Reconnected after a page reload. The assistant repeats its open question; an earlier read-back no longer counts.');
    const r = await api(`/api/calls/${saved.sid}/resume`, { method: 'POST' });
    await applyResult(r.data);
  };
}

/* ------------------------------------------------------------------ rendering */
function addMessage(who, text, label) {
  const el = document.createElement('div'); el.className = 'msg ' + who;
  el.innerHTML = `<small>${who === 'agent' ? 'AI assistant' + (label ? ' · ' + esc(label) : '') : who === 'retailer' ? 'Retailer' + (label ? ' · ' + esc(label) : '') : 'system'}</small>${esc(text)}`;
  $('transcript').appendChild(el); $('transcript').scrollTop = $('transcript').scrollHeight;
}
function readbackLabel(data) {
  const rb = data.readback;
  if (!rb || !rb.current) return 'not read back yet';
  if (rb.delivered) return 'read-back heard in full, awaiting an explicit yes';
  return { pending: 'read-back playing — not confirmable until it finishes', interrupted: 'read-back interrupted — it will be read again', failed: 'read-back audio failed — it will be read again' }[rb.delivery] || 'read-back not delivered';
}
function renderBasket(data) {
  const b = data.basket || { lines: [], version: 0, total_paise: 0 };
  $('basket').querySelector('tbody').innerHTML = b.lines.map((l) => `<tr><td>${l.sku_id}</td><td>${esc(l.product_name)} · ${esc(l.pack_size)} <small class="hint">(${esc(l.selling_unit)})</small></td>
    <td class="n">${l.quantity}</td><td class="n">${rupees(l.unit_billing_price_paise)}</td><td class="n">${rupees(l.line_value_paise)}</td></tr>`).join('') || '<tr><td colspan="5" class="hint">Draft is empty.</td></tr>';
  $('total').textContent = rupees(b.total_paise);
  const bud = data.budget;
  const budget = bud && bud.amount_paise != null ? `<b>Budget</b><span>₹${rupees(bud.amount_paise)} (${esc(bud.kind || 'stated')}) · ${bud.remaining_paise >= 0 ? '₹' + rupees(bud.remaining_paise) + ' left' : '₹' + rupees(-bud.remaining_paise) + ' over'}</span>` : '';
  $('draftMeta').innerHTML = `<b>Draft</b><span>version ${b.version} · ${readbackLabel(data)} · drafts are not orders</span>${budget}`;
  $('outcome').textContent = data.outcome || (data.ended ? 'ended' : 'in progress');
  $('outcome').className = 'tag ' + (data.outcome === 'order_placed' ? 'good' : data.outcome ? 'warn' : '');
  $('orderJson').textContent = data.order ? JSON.stringify(data.order, null, 2)
    : (data.ended ? `No order was created. Outcome: ${data.outcome}. See the tasks below.` : 'No order. An order appears here only after the retailer confirms the complete read-back.');
}
const TABS = [['trail', 'decision trail'], ['orders', 'orders'], ['callbacks', 'callbacks'], ['handoffs', 'handoffs'], ['unmet_demand', 'unmet demand'], ['opt_outs', 'opt outs'], ['demand_signals', 'signals'], ['sessions', 'sessions']];
function renderTabs() {
  $('tabs').innerHTML = TABS.map(([t, label]) => `<button data-t="${t}" class="${app.tab === t ? 'on' : ''}">${label}</button>`).join('');
  $('tabs').querySelectorAll('button').forEach((b) => b.onclick = () => { app.tab = b.dataset.t; renderTabs(); refreshState(); renderTrail(); });
}
async function refreshState() {
  const { data } = await api('/api/state');
  app.state = data;
  const isTrail = app.tab === 'trail';
  $('statePane').hidden = isTrail; $('trailPane').hidden = !isTrail;
  if (isTrail) return renderTrail();
  const rows = data[app.tab] || [];
  const label = (TABS.find(([t]) => t === app.tab) || [])[1];
  const note = app.tab === 'unmet_demand' ? '// Requests the distributor could not fully supply. Not orders, not revenue; estimates only where a quantity was stated.\n' : '';
  $('statePane').textContent = rows.length ? note + JSON.stringify(app.tab === 'orders' ? rows.map((o) => ({ order_id: o.order_id, retailer_id: o.retailer_id, distributor_id: o.distributor_id, total_value: o.total_value, lines: o.lines.length, confirmed_at: o.confirmed_at })) : rows, null, 2) : `No ${label} yet.`;
}
async function refreshDetail() {
  if (!app.session) return;
  const { status, data } = await api('/api/calls/' + app.session);
  if (status === 200) { app.detail = data; renderTrail(); }
}
function renderTrail() {
  if (app.tab !== 'trail') return;
  const events = app.detail?.events || [];
  const clock = (e) => e.at_utc ? new Date(e.at_utc).toLocaleTimeString([], { hour12: false }) : (e.ts || '').slice(11, 19);
  $('trailPane').innerHTML = events.length ? `<table><tr><th>Time</th><th>+s</th><th>Draft v</th><th>Event</th><th>What happened (facts and rule outcomes)</th></tr>
    ${events.map((e) => `<tr><td class="t" title="demo clock ${esc(e.ts)}">${esc(clock(e))}</td><td class="t">${e.elapsed_s ?? ''}</td><td>${e.basket_version ?? ''}</td><td class="k">${esc(e.kind)}</td><td>${esc(e.summary)}</td></tr>`).join('')}</table>`
    : '<div class="hint" style="padding:8px">The decision trail of the current call appears here: eligibility, stock checks, read-back delivery, confirmation and save.</div>';
  $('trailPane').scrollTop = $('trailPane').scrollHeight;
}

/* ------------------------------------------------------------------ agent speech (TTS) and playback reporting */
async function reportPlayback(uid, event, extra = {}) {
  if (!app.session || uid == null) return null;
  const { data } = await api(`/api/calls/${app.session}/playback`, { method: 'POST', body: JSON.stringify({ utterance_id: uid, event, ...extra }) });
  app.events.push(['playback', event, uid, data.playback_status, Date.now()]);
  if (data && data.session_id && app.result && !app.result.ended) {       // refresh the read-back state shown to the evaluator
    app.result.readback = data.readback; app.result.readback_valid = data.readback_valid; renderBasket({ ...app.result });
    refreshDetail();
  }
  return data;
}
function finishPlaying(status) {
  const p = app.playing;
  if (!p || p.done) return;
  p.done = true; app.playing = null;
  if (mic.barge) { mic.barge = false; if (!mic.speaking) mic.armed = false; }
  const played = p.audio ? Math.round((p.audio.currentTime || 0) * 1000) : Math.round(performance.now() - p.started);
  const duration = p.audio && isFinite(p.audio.duration) ? Math.round(p.audio.duration * 1000) : undefined;
  app.events.push(['tts', status, p.uid, played, duration]);
  let done = Promise.resolve();
  if (status === 'completed') done = reportPlayback(p.uid, 'completed', { played_ms: played });
  else if (status === 'interrupted') done = reportPlayback(p.uid, 'interrupted', { played_ms: played });
  else if (status === 'failed') { done = reportPlayback(p.uid, 'failed'); addMessage('system', 'The assistant\'s audio could not be played. Its words are shown above; ask it to repeat. An order read-back that was not heard cannot be confirmed.'); }
  /* 'barged': the interrupted utterance is reported with the retailer's turn itself */
  done.then(() => p.resolve(status));
}
function stopSpeaking(status = 'interrupted') {
  const p = app.playing;
  if (p) { try { p.audio && p.audio.pause(); } catch (e) {} try { !p.audio && window.speechSynthesis && speechSynthesis.cancel(); } catch (e) {} finishPlaying(status); }
  else { try { window.speechSynthesis && speechSynthesis.cancel(); } catch (e) {} }
}
function playUtterance(uid, lang, text, allowBarge) {
  return new Promise((resolve) => {
    setMic('agent speaking');
    const viaBrowser = () => {
      if (!window.speechSynthesis) { app.playing = { uid, audio: null, started: performance.now(), resolve }; return finishPlaying('failed'); }
      const u = new SpeechSynthesisUtterance(text); u.lang = { hi: 'hi-IN', en: 'en-IN', mr: 'mr-IN' }[lang] || 'en-IN';
      const voices = speechSynthesis.getVoices();
      const voice = voices.find((v) => v.lang === u.lang) || voices.find((v) => v.lang.startsWith(lang)) || (lang === 'mr' ? voices.find((v) => v.lang === 'hi-IN') : null);
      if (voice) u.voice = voice;
      app.playing = { uid, audio: null, started: performance.now(), resolve };
      u.onend = () => finishPlaying('completed'); u.onerror = () => finishPlaying('failed');
      speechSynthesis.speak(u);
    };
    if (app.mode === 'browser' || !app.health?.voice?.available) return viaBrowser();
    const audio = new Audio(`/api/calls/${app.session}/utterances/${uid}/audio`);
    app.playing = { uid, audio, started: performance.now(), resolve };
    // Short prompts are not worth interrupting and are the likeliest to trip the microphone; only longer speech can be cut in on.
    audio.onplaying = () => { if (allowBarge && app.playing && app.playing.uid === uid && (!isFinite(audio.duration) || audio.duration >= 2.5)) armBargeIn(); };
    audio.onended = () => finishPlaying('completed');
    audio.onerror = () => finishPlaying('failed');
    audio.play().catch(() => finishPlaying('failed'));
  });
}
async function speak(data) {
  const uid = data.utterance_id;
  if (app.mode === 'text') {
    // Displayed, not spoken. Only needed when the call was started in a voice mode and the evaluator switched to typing.
    if (data.is_readback && app.channel !== 'text') await reportPlayback(uid, 'completed', { presented: 'text' });
    return 'completed';
  }
  const allowBarge = app.mode === 'local' && $('duplex').checked && app.noBargeFor !== uid;
  return playUtterance(uid, data.language, data.reply, allowBarge);
}

/* ------------------------------------------------------------------ local mode: microphone capture + energy VAD */
const mic = { level: 0, lastError: null, stream: null, ctx: null, armed: false, barge: false, frames: [], speaking: false, quiet: 0, loud: 0, noise: 0.004, pre: [], peak: 0, replyTo: null, bargeInfo: null, probe: null };
function micErrorText(err) {
  const name = err && err.name;
  if (!window.isSecureContext && !window.__testMicStream) return 'Microphone blocked: browsers allow the microphone only on https or on http://127.0.0.1 / http://localhost. Open this page at http://127.0.0.1:8000 on the computer that runs the server.';
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return 'This browser cannot capture audio. Use a current Chrome, Edge or Firefox.';
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'Microphone permission was denied. Click the padlock or camera icon in the address bar, set Microphone to “Allow”, and reload the page. On macOS also check System Settings → Privacy & Security → Microphone.';
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'No microphone was found. Plug one in (or enable it in the operating system sound settings) and press “Check microphone” again.';
  if (name === 'NotReadableError' || name === 'AbortError') return 'The microphone is in use by another program or could not be opened. Close other apps that use it (calls, recorders) and try again.';
  return 'Microphone unavailable: ' + (err && err.message ? err.message : name || 'unknown error') + '.';
}
async function ensureMic() {
  if (mic.ctx) return true;
  try {
    if (!window.__testMicStream && (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)) throw new Error('no capture API');
    mic.stream = window.__testMicStream ? await window.__testMicStream()        // test hook: a synthetic-speech MediaStream
      : await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    mic.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const source = mic.ctx.createMediaStreamSource(mic.stream);
    const node = mic.ctx.createScriptProcessor(4096, 1, 1);
    const sink = mic.ctx.createGain(); sink.gain.value = 0;                       // keep the graph running without echoing the mic
    source.connect(node); node.connect(sink); sink.connect(mic.ctx.destination);
    node.onaudioprocess = (e) => onFrame(new Float32Array(e.inputBuffer.getChannelData(0)));
    const track = mic.stream.getAudioTracks()[0];
    if (track) track.onended = () => onMicLost();
    return true;
  } catch (err) { mic.lastError = micErrorText(err); addMessage('system', mic.lastError); setMic('error'); return false; }
}
function onMicLost() {
  /* Device unplugged or permission withdrawn. Nothing is assumed heard; an unconfirmed draft stays a draft. */
  mic.armed = false; mic.speaking = false; mic.frames = []; mic.ctx = null; mic.stream = null;
  setMic('error'); addMessage('system', 'Microphone disconnected. No order is placed without a spoken or typed confirmation. Reconnect the microphone and speak, type your reply, or hang up.');
}
window.__micLost = onMicLost;
function armBargeIn() { if (!mic.ctx || app.mode !== 'local') return; mic.speaking = false; mic.frames = []; mic.loud = 0; mic.barge = true; mic.armed = true; }
function onBargeIn() {
  const p = app.playing;
  if (!p || !p.audio) { mic.barge = false; return; }
  mic.bargeInfo = { uid: p.uid, played_ms: Math.round((p.audio.currentTime || 0) * 1000), duration_ms: isFinite(p.audio.duration) ? Math.round(p.audio.duration * 1000) : null };
  try { p.audio.pause(); } catch (e) {}
  mic.barge = false;
  finishPlaying('barged');
  addMessage('system', 'You spoke while the assistant was talking — it stopped to listen.');
}
function onFrame(frame) {
  let sum = 0; for (let i = 0; i < frame.length; i++) sum += frame[i] * frame[i];
  const rms = Math.sqrt(sum / frame.length);
  mic.peak = Math.max(mic.peak, rms); mic.level = rms;
  $('meter').firstElementChild.style.width = Math.min(100, rms * 600) + '%';
  if (!mic.armed) { mic.pre = []; return; }
  // While the assistant is speaking the bar is higher and longer, so its own voice from the speakers rarely trips it.
  const threshold = mic.barge ? Math.max(0.04, mic.noise * 6) : Math.max(0.012, mic.noise * 3.5);
  if (!mic.speaking) {
    mic.pre.push(frame); if (mic.pre.length > 4) mic.pre.shift();
    if (rms > threshold) {
      if (++mic.loud >= (mic.barge ? 3 : 2)) {
        mic.speaking = true; mic.frames = mic.pre.slice(); mic.quiet = 0; mic.replyTo = app.result?.last_agent_utterance ?? null;
        if (mic.barge) onBargeIn();
        setMic('hearing speech');
      }
    } else { mic.loud = 0; if (!mic.barge) mic.noise = 0.95 * mic.noise + 0.05 * rms; }
    return;
  }
  mic.frames.push(frame);
  mic.quiet = rms > threshold * 0.7 ? 0 : mic.quiet + 1;
  const frameSeconds = frame.length / mic.ctx.sampleRate;
  if (mic.quiet * frameSeconds >= 0.9 || mic.frames.length * frameSeconds >= 15) {       // ~0.9 s of silence ends the turn
    const utterance = mic.frames; mic.frames = []; mic.speaking = false; mic.armed = false; mic.loud = 0;
    const blob = encodeWav(utterance, mic.ctx.sampleRate);
    if (mic.probe) { const done = mic.probe; mic.probe = null; done(blob); return; }
    const info = { replyTo: mic.replyTo, barge: mic.bargeInfo }; mic.bargeInfo = null;
    sendAudio(blob, info);
  }
}
function encodeWav(frames, sampleRate) {
  const length = frames.reduce((n, f) => n + f.length, 0), buffer = new ArrayBuffer(44 + length * 2), view = new DataView(buffer);
  const write = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
  write(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); write(8, 'WAVE'); write(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true); view.setUint32(28, sampleRate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, 'data'); view.setUint32(40, length * 2, true);
  let offset = 44;
  for (const f of frames) for (let i = 0; i < f.length; i++, offset += 2) { const s = Math.max(-1, Math.min(1, f[i])); view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true); }
  return new Blob([buffer], { type: 'audio/wav' });
}
async function listenLocal() {
  if (!(await ensureMic())) return;
  if (mic.ctx.state === 'suspended') await mic.ctx.resume();
  if (mic.speaking && mic.armed) return;                        // an utterance is already being captured
  mic.speaking = false; mic.frames = []; mic.loud = 0; mic.barge = false; mic.armed = true; setMic('listening');
}

/* ------------------------------------------------------------------ browser mode: Web Speech API */
let recognition = null;
function listenBrowser() {
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Rec) { setMic('error'); addMessage('system', 'This browser has no Web Speech API. Use Chrome, local speech, or the text adapter.'); return; }
  stopListening();
  recognition = new Rec();
  recognition.lang = { en: 'en-IN', mr: 'mr-IN' }[app.result?.language] || 'hi-IN';   // fixed per utterance; restarted after a language switch
  recognition.interimResults = false; recognition.maxAlternatives = 1; recognition.continuous = false;
  let got = false;
  const replyTo = app.result?.last_agent_utterance;
  recognition.onstart = () => setMic('listening');
  recognition.onresult = (e) => { got = true; const alt = e.results[0][0]; sendText(alt.transcript, { label: `voice · Web Speech ${recognition.lang} · conf ${alt.confidence.toFixed(2)}`, meta: { stt_confidence: alt.confidence || undefined, lang_hint: recognition.lang.slice(0, 2), source: 'voice:webspeech', in_reply_to: replyTo } }); };
  recognition.onerror = (e) => { if (e.error !== 'no-speech' && e.error !== 'aborted') { addMessage('system', 'Speech recognition error: ' + e.error); setMic('error'); got = true; } };
  recognition.onend = () => { if (!got && app.session && !app.result?.ended && app.mode === 'browser') listenBrowser(); };
  try { recognition.start(); } catch (e) { setMic('error'); }
}
function stopListening() { mic.armed = false; mic.barge = false; mic.speaking = false; mic.bargeInfo = null; if (recognition) { try { recognition.onend = null; recognition.abort(); } catch (e) {} recognition = null; } }

/* ------------------------------------------------------------------ Test voice panel */
function renderReadiness() {
  const h = app.health || {}, v = h.voice || {}, n = h.nlu_info || {};
  const items = [
    `Speech recognition: ${v.available ? esc(v.stt) + ' on this machine (offline)' : 'local model unavailable — ' + esc(v.reason || '')}`,
    `Assistant voice: ${v.available ? Object.entries(v.tts || {}).map(([k, name]) => `${k}: ${esc(name)}`).join('; ') : 'browser speech synthesis'}`,
    n.model ? `Understanding: ${esc(n.model)} · ${n.llm_key_configured ? 'key configured' : 'key missing'} · ${n.llm_live_verified ? 'used on a recorded turn' : 'awaiting a successful turn'}` : 'Understanding: rule parser',
    ...(h.languages || []).map((l) => `${esc(l.language)}: ${esc(l.audio)}; human-tested: ${l.human_tested ? 'yes' : 'not yet'}`),
    'Telephony: simulated — no real call is placed and no real order is sent',
    'Raw microphone audio: not stored, not exported',
  ];
  $('tvReady').innerHTML = items.map((x) => `<li>${x}</li>`).join('');
}
function renderChecks() {
  const t = app.voiceTest;
  if (t.microphone) $('tvMicRes').textContent = 'Microphone: ' + t.microphone.summary;
  if (t.speaker) $('tvSpeakerRes').textContent = 'Speaker: ' + t.speaker.summary;
  if (t.recognition) $('tvRecogRes').textContent = 'Recognition: ' + t.recognition.summary;
  $('tvCount').textContent = `${app.calls.length} call${app.calls.length === 1 ? '' : 's'} in this record`;
}
function saveChecks() { store.set(STORE.checks, app.voiceTest); renderChecks(); }
async function checkMic() {
  /* Capture only: permission, device and input level. It does not need the speech models, so it works even when local voice is unavailable. */
  $('tvMicRes').textContent = 'Microphone: asking for permission…';
  if (!(await ensureMic())) { app.voiceTest.microphone = { ok: false, summary: 'NOT working — ' + (mic.lastError || 'permission denied or no device'), at: new Date().toISOString() }; return saveChecks(); }
  if (mic.ctx.state === 'suspended') await mic.ctx.resume();
  const track = mic.stream.getAudioTracks()[0];
  let inputs = [];
  try { inputs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput').map((d) => d.label || 'unnamed input'); } catch (e) {}
  mic.peak = 0;
  const started = Date.now();
  await new Promise((resolve) => { const tick = setInterval(() => {
    $('tvMicRes').textContent = `Microphone: listening — speak now… level ${mic.level.toFixed(3)} (peak ${mic.peak.toFixed(3)})`;
    if (Date.now() - started >= 3000) { clearInterval(tick); resolve(); } }, 150); });
  const peak = mic.peak, ok = peak > 0.02;
  app.voiceTest.microphone = { ok, device: track ? track.label : 'unknown', inputs, peak_level: Number(peak.toFixed(3)), at: new Date().toISOString(),
    summary: `capture ${ok ? 'works' : 'is too quiet'} · permission granted · device “${track ? track.label : 'unknown'}” · peak level ${peak.toFixed(3)} ${ok ? '(speech detected)' : '(nothing heard — pick the right input device in the browser or system settings, unmute it, or move closer)'}` };
  saveChecks();
}
async function checkSpeaker() {
  const text = 'नमस्ते, यह स्पीकर की जाँच है। Hello, this is the speaker check.';
  $('tvSpeakerRes').textContent = 'Speaker: playing a test sentence…';
  let played = true;
  try {
    if (app.health?.voice?.available) { const a = new Audio('/api/tts?lang=hi&text=' + encodeURIComponent(text)); await a.play(); await new Promise((r) => { a.onended = r; a.onerror = r; }); }
    else if (window.speechSynthesis) { await new Promise((r) => { const u = new SpeechSynthesisUtterance(text); u.lang = 'hi-IN'; u.onend = r; u.onerror = r; speechSynthesis.speak(u); }); }
    else played = false;
  } catch (e) { played = false; }
  if (!played) { app.voiceTest.speaker = { ok: false, summary: 'the browser could not play audio', at: new Date().toISOString() }; return saveChecks(); }
  $('tvSpeakerRes').innerHTML = 'Speaker: did you hear the sentence? <button id="tvHeardYes">Yes, I heard it</button> <button id="tvHeardNo">No</button>';
  const answer = (ok) => { app.voiceTest.speaker = { ok, reported_by: 'tester', at: new Date().toISOString(), summary: ok ? 'tester reports the test sentence was heard' : 'tester reports nothing was heard — check volume and output device' }; saveChecks(); };
  $('tvHeardYes').onclick = () => answer(true); $('tvHeardNo').onclick = () => answer(false);
}
async function checkRecognition() {
  if (!app.health?.voice?.available) { $('tvRecogRes').textContent = 'Recognition: NOT available — ' + (app.health?.voice?.reason || 'local voice is unavailable') + '. Fix: ' + (app.health?.voice?.fix || 'python scripts/voice_doctor.py'); return; }
  if (app.session && app.result && !app.result.ended) { $('tvRecogRes').textContent = 'Recognition: finish or hang up the current call first.'; return; }
  if (!(await ensureMic())) return;
  if (mic.ctx.state === 'suspended') await mic.ctx.resume();
  $('tvRecogRes').textContent = 'Recognition: say one sentence now, for example “Parachute paanch sau ml ke das piece”…';
  const blob = await new Promise((resolve) => { mic.probe = resolve; mic.speaking = false; mic.frames = []; mic.loud = 0; mic.barge = false; mic.armed = true; setTimeout(() => { if (mic.probe === resolve) { mic.probe = null; mic.armed = false; resolve(null); } }, 15000); });
  if (!blob) { app.voiceTest.recognition = { ok: false, summary: 'no speech detected within 15 seconds', at: new Date().toISOString() }; return saveChecks(); }
  $('tvRecogRes').textContent = 'Recognition: recognising…';
  const { status, data } = await api('/api/voice/transcribe?lang=hi', { method: 'POST', body: blob });
  if (status === 503) { refreshVoiceStatus(); runDiagnostics(false); }
  const h = data.heard || {};
  app.voiceTest.recognition = status === 200 ? { ok: !!h.text, heard_text: h.text, language: h.language, audio_seconds: h.audio_seconds, stt_seconds: h.stt_seconds, at: new Date().toISOString(),
    summary: h.text ? `heard “${h.text}” (${h.language}, ${h.audio_seconds}s audio, ${h.stt_seconds}s to recognise; audio discarded)` : 'nothing recognised' }
    : { ok: false, summary: 'NOT working — ' + (data.error || status) + (data.fix ? ' — ' + data.fix : ''), at: new Date().toISOString() };
  saveChecks();
}
async function runDiagnostics(deep = true) {
  $('tvDiag').innerHTML = `<li class="hint">${deep ? 'Loading the speech models and running a spoken round trip on the server…' : 'Checking…'}</li>`;
  const { data } = await api('/api/voice/diagnostics' + (deep ? '?deep=1' : ''));
  app.voiceTest.server_voice = { available: data.available, deep: data.deep, summary: data.summary, at: new Date().toISOString(), checks: (data.checks || []).map((c) => ({ name: c.name, ok: c.ok, detail: c.detail })) };
  store.set(STORE.checks, app.voiceTest);
  $('tvDiag').innerHTML = (data.checks || []).map((c) => `<li><span class="${c.ok ? 'ok' : 'no'}">${c.ok ? '✓' : (c.required ? '✗' : '!')}</span> ${esc(c.name)}: ${esc(c.detail)}${c.fix ? `<br><span class="hint">fix:</span> <code>${esc(c.fix)}</code>` : ''}</li>`).join('')
    + `<li><b>${data.available ? 'Server voice is ready' + (data.deep ? ' (models loaded, test sentence spoken and recognised).' : ' (files and packages present; press “Full voice check” to load the models).') : 'Server voice is NOT available: ' + esc(data.summary)}</b></li>`;
  refreshVoiceStatus();
  return data;
}
async function exportEvidence() {
  const response = await fetch('/api/export');
  const blob = await response.blob();
  const name = (response.headers.get('content-disposition') || '').match(/filename="([^"]+)"/);
  const url = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = url; a.download = name ? name[1] : 'marico-demo-evidence.json'; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  app.lastExport = a.download;
}
function saveNote() {
  const entry = app.calls.find((c) => c.session_id === app.session) || app.calls[app.calls.length - 1];
  if (!entry) { $('tvCount').textContent = 'Start a call first.'; return; }
  entry.tester_verdict = $('tvVerdict').value; entry.scenario = $('tvScenario').value.trim(); entry.notes = $('tvNotes').value.trim();
  store.set(STORE.calls, app.calls); renderChecks(); $('tvCount').textContent += ' · note saved';
}
async function downloadRecord() {
  if (app.calls.length) saveNote();
  const calls = [];
  for (const c of app.calls) {
    const { status, data } = await api('/api/calls/' + c.session_id);
    if (status !== 200) { calls.push({ ...c, unavailable: 'call not found (demo state was reset after this call)' }); continue; }
    calls.push({ ...c, language: data.session.language, outcome: data.session.outcome || 'in progress', order: data.order || null,
      order_count_for_this_call: data.order ? 1 : 0,
      turns: data.transcript.map((t) => { let m = {}; try { m = JSON.parse(t.meta_json || '{}'); } catch (e) {} return { speaker: t.speaker, text: t.text, language: t.language, input: t.speaker === 'retailer' ? (m.source || 'text') : undefined, understanding: m.nlu ? m.nlu.used : undefined, fallback_reason: m.nlu ? m.nlu.fallback_reason || undefined : undefined }; }),
      decision_trail: data.events.map((e) => ({ time_utc: e.at_utc, seconds_into_call: e.elapsed_s, demo_clock: e.ts, basket_version: e.basket_version, event: e.kind, summary: e.summary })),
      callbacks: data.callbacks, handoffs: data.handoffs, opt_outs: data.opt_outs, demand_signals: data.demand_signals });
  }
  const record = { record_type: 'Marico telecalling prototype — human voice test record', generated_at: new Date().toISOString(),
    privacy: 'Text only. No microphone audio is recorded, stored or exported by this application.',
    statement: 'Entries under tester_verdict, scenario and notes are the tester\'s own observations. Everything else is copied from the application state.',
    browser: navigator.userAgent, voice_mode_now: app.mode, voice_provider: app.health?.voice, understanding: app.health?.nlu_info, languages: app.health?.languages,
    device_checks: app.voiceTest, calls };
  const url = URL.createObjectURL(new Blob([JSON.stringify(record, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a'); a.href = url; a.download = `marico-voice-test-record-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.json`;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  app.lastRecord = record;
}

/* ------------------------------------------------------------------ wiring */
$('filter').onchange = renderRetailers; $('search').oninput = renderRetailers;
$('start').onclick = startCall; $('hangup').onclick = hangup;
$('stopSpeak').onclick = () => {
  if (!app.session || app.result?.ended) return;
  const wasPlaying = !!app.playing;
  stopSpeaking('interrupted');
  addMessage('system', wasPlaying ? 'Assistant stopped. Say or type your correction.' : 'Go ahead — say or type your correction.');
  if (app.mode === 'text') $('text').focus(); else if (!wasPlaying) afterAgent();
};
$('textForm').onsubmit = (e) => { e.preventDefault(); const t = $('text').value.trim(); if (!t) return; $('text').value = ''; stopListening(); stopSpeaking('interrupted'); sendText(t, { label: 'typed', meta: { source: 'text' } }); };
$('setClock').onclick = async () => { await api('/api/clock', { method: 'POST', body: JSON.stringify({ now: $('clock').value }) }); refreshRetailers(); if (app.selected) selectRetailer(app.selected); };
$('exportAll').onclick = exportEvidence;
$('reset').onclick = async () => {
  if (!confirm('Reset deletes every record of this demo: calls, transcripts, decision trails, orders, callbacks and hand-offs, and restores the stock from the workbook.\n\n'
    + 'Before anything is deleted, a full text export is downloaded to this computer and a copy is saved on the server in data/exports/.\n\nExport and reset now?')) return;
  stopListening(); stopSpeaking('interrupted');
  try { await exportEvidence(); } catch (e) { if (!confirm('The export could not be downloaded (' + e.message + '). The server still saves its own copy. Reset anyway?')) return; }
  store.del(STORE.call);
  const { data } = await api('/api/reset', { method: 'POST' });
  if (!data.reset) { alert('Reset did not run: ' + (data.error || 'unknown error') + '. Nothing was deleted.'); return; }
  app.lastReset = data;
  setTimeout(() => location.reload(), 600);
};
$('stSet').onclick = async () => { const { data } = await api('/api/admin/stock', { method: 'POST', body: JSON.stringify({ distributor_id: $('stDist').value.trim(), sku_id: $('stSku').value.trim(), available_units: Number($('stUnits').value) }) }); $('stMsg').textContent = data.error || `set ${data.distributor_id}/${data.sku_id} = ${data.available_units} (${data.updated} row)`; if (app.selected) selectRetailer(app.selected); };
$('tvDiagBtn').onclick = () => runDiagnostics(true);
$('tvMic').onclick = checkMic; $('tvSpeaker').onclick = checkSpeaker; $('tvRecog').onclick = checkRecognition; $('tvSave').onclick = saveNote; $('tvDownload').onclick = downloadRecord;
boot();
