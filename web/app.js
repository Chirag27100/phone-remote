(() => {
const BROKER = 'wss://broker.emqx.io:8084/mqtt';
const $ = id => document.getElementById(id);
const $$ = sel => document.querySelectorAll(sel);
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
  del(k) { try { localStorage.removeItem(k); } catch (e) {} },
};
const unb64u = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - s.length % 4) % 4)), c => c.charCodeAt(0));

// ---- pairing link: #<channel>.<key> (never sent to any server) ----
function parse(h) {
  const m = /^#?([0-9a-f]{24})\.([A-Za-z0-9_-]{43})$/.exec(h || '');
  return m ? { channel: m[1], key: m[2] } : null;
}
let pairing = parse(location.hash);
if (pairing) store.set('pr-link', location.hash);
else {
  pairing = parse(store.get('pr-link'));
  if (pairing) history.replaceState(null, '', '#' + pairing.channel + '.' + pairing.key);
}

// ---- installable app (PWA) ----
if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
let installPrompt = null;
function renderInstall() {
  $$('.install').forEach(box => {
    if (standalone) { box.hidden = true; return; }
    if (installPrompt) {
      box.innerHTML = '<button class="btn" type="button"><svg class="ic"><use href="#i-install"/></svg>Install app</button>';
      box.firstChild.onclick = async () => {
        installPrompt.prompt();
        await installPrompt.userChoice.catch(() => {});
        installPrompt = null; renderInstall();
      };
      box.hidden = false;
    } else if (isIOS) {
      box.innerHTML = '<div class="panel"><p><b>Add to your Home Screen</b><br>In Safari, tap Share, then Add to Home Screen. It opens full screen, like an app.</p></div>';
      box.hidden = false;
    } else box.hidden = true;
  });
}
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); installPrompt = e; renderInstall(); });
window.addEventListener('appinstalled', () => { installPrompt = null; renderInstall(); });
renderInstall();

// ---- pairing from inside the app: scan or paste ----
const linkFrom = text => { const v = String(text || '').trim(); return parse(v.includes('#') ? v.slice(v.indexOf('#')) : v); };
function usePairing(p) {
  store.set('pr-link', '#' + p.channel + '.' + p.key);
  location.replace(location.pathname + '#' + p.channel + '.' + p.key);
  location.reload();
}
$('pasteForm').addEventListener('submit', e => {
  e.preventDefault();
  const p = linkFrom($('pasteLink').value);
  if (!p) { $('pasteNote').textContent = "That isn't a Phone Remote link. Copy it again from the laptop page."; $('pasteNote').className = 'msg bad'; return; }
  usePairing(p);
});

// QR scanner. iPhone Safari has no built-in QR decoder for web pages, so jsQR
// is loaded the first time the scanner opens; browsers with BarcodeDetector use that.
const JSQR_URL = '/vendor/jsQR-1.4.0.js';
let camStream = null, scanning = false;
const loadScript = src => new Promise((res, rej) => {
  if (document.querySelector(`script[src="${src}"]`)) return res();
  const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.appendChild(s);
});
function stopScanner() {
  scanning = false;
  if (camStream) camStream.getTracks().forEach(t => t.stop());
  camStream = null;
  $('scanner').hidden = true;
}
async function openScanner() {
  const msg = $('scanMsg');
  msg.textContent = 'Point at the QR code on your laptop screen';
  $('scanner').hidden = false;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    msg.textContent = "This browser can't use the camera here. Paste your link instead."; return;
  }
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false });
  } catch (e) {
    msg.textContent = isIOS
      ? 'Camera access is off. Turn it on in Settings → Safari → Camera (or allow it when asked), or paste your link instead.'
      : 'Camera access was blocked. Allow the camera for this site, or paste your link instead.';
    return;
  }
  const cam = $('cam');
  cam.srcObject = camStream;
  try { await cam.play(); } catch (e) {}
  let detector = null;
  if ('BarcodeDetector' in window) { try { detector = new BarcodeDetector({ formats: ['qr_code'] }); } catch (e) {} }
  if (!detector) {
    try { await loadScript(JSQR_URL); } catch (e) { msg.textContent = "Couldn't load the scanner. Check your connection, or paste your link."; return; }
  }
  const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d', { willReadFrequently: true });
  scanning = true;
  const tick = async () => {
    if (!scanning) return;
    let text = null;
    if (cam.readyState >= 2 && cam.videoWidth) {
      try {
        if (detector) {
          const codes = await detector.detect(cam);
          text = codes[0] && codes[0].rawValue;
        } else {
          const scale = Math.min(1, 720 / Math.max(cam.videoWidth, cam.videoHeight));
          canvas.width = Math.round(cam.videoWidth * scale); canvas.height = Math.round(cam.videoHeight * scale);
          ctx.drawImage(cam, 0, 0, canvas.width, canvas.height);
          const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
          const code = window.jsQR(img.data, img.width, img.height, { inversionAttempts: 'dontInvert' });
          text = code && code.data;
        }
      } catch (e) {}
    }
    if (text) {
      const p = linkFrom(text);
      if (p) { msg.textContent = 'Connecting…'; stopScanner(); usePairing(p); return; }
      msg.textContent = "That QR code isn't from Phone Remote. Scan the one on your laptop's remote page.";
    }
    setTimeout(tick, 120);
  };
  tick();
}
$('scanBtn').addEventListener('click', openScanner);
$('scanClose').addEventListener('click', stopScanner);
document.addEventListener('visibilitychange', () => { if (document.hidden && scanning) stopScanner(); });

// A new link pasted into an open tab only changes the hash: start over with it.
window.addEventListener('hashchange', () => {
  const p = parse(location.hash);
  if (p && (!pairing || p.key !== pairing.key)) { store.set('pr-link', location.hash); location.reload(); }
});
if (!pairing) { $('setup').hidden = false; return; }
$('app').hidden = false;
document.body.classList.add('paired');
$('aside').hidden = false;

const link = location.origin + location.pathname + '#' + pairing.channel + '.' + pairing.key;
const enc = new TextEncoder(), dec = new TextDecoder();
const aad = enc.encode(pairing.channel);
const CMD = `phoneremote/${pairing.channel}/c`, STATUS = `phoneremote/${pairing.channel}/s`;
let laptopLocked = false;
let aesKey = null, client = null, relayUp = false, agentOnline = null, lastPong = 0, rtt = null, laptopName = '';
let onTyped = () => {}, onApps = () => {}, onShare = () => {}, onBulk = () => {};
let clockOffset = 0, relaySince = 0, lastOnlineTs = 0;

// ---- direct link (WebRTC data channel), set up through the encrypted relay ----
let pc = null, dc = null, directId = null, directTimer = null, directStarted = 0;
const isDirect = () => dc && dc.readyState === 'open';
// Fast lane: a second channel for pointer movement that never waits for or resends
// lost packets. Each message carries running totals, so the next one covers a lost one.
let fc = null, fastReady = false, laneStats = null;
let bc = null; // bulk lane: files to the laptop, screen frames from it
const lane = { k: '', n: 0, x: 0, y: 0, s: 0 };
const isFast = () => fastReady && fc && fc.readyState === 'open';

function closeDirect() {
  try { fc && fc.close(); } catch (e) {}
  try { bc && bc.close(); } catch (e) {}
  try { dc && dc.close(); } catch (e) {}
  try { pc && pc.close(); } catch (e) {}
  pc = dc = fc = bc = null; directId = null; fastReady = false; laneStats = null;
}
async function startDirect() {
  if (!relayUp || isDirect() || document.hidden || !window.RTCPeerConnection) return;
  if (pc && ['new', 'connecting'].includes(pc.connectionState) && Date.now() - directStarted < 6000) return; // one attempt at a time
  directStarted = Date.now();
  closeDirect();
  const id = directId = Math.random().toString(36).slice(2, 12);
  const conn = pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] });
  const ch = dc = conn.createDataChannel('remote', { ordered: true });
  ch.onopen = () => {
    if (dc !== ch) return;
    rtt = null; ping(); render();
    // Move push updates from the relay to the direct link
    for (const topic of ['apps', 'np']) if (subAck[topic]) sendRelay({ t: 'sub', topic, on: false });
    subscribeTabs();
  };
  ch.onclose = () => { if (dc === ch) { render(); retryDirect(document.hidden ? 3000 : 300); } }; // reconnect right away
  ch.onmessage = e => { try { fromLaptop(JSON.parse(e.data)); } catch (err) {} };
  const bulk = bc = conn.createDataChannel('bulk', { ordered: true });
  bulk.binaryType = 'arraybuffer';
  bulk.bufferedAmountLowThreshold = 256 * 1024;
  bulk.onmessage = e => { if (bc === bulk) onBulk(e.data); };
  bulk.onopen = bulk.onclose = () => { if (bc === bulk) onBulk(null); };
  const fast = fc = conn.createDataChannel('move', { ordered: false, maxRetransmits: 0 });
  fast.onopen = () => { if (fc === fast) Object.assign(lane, { k: id, n: 0, x: 0, y: 0, s: 0 }); };
  fast.onclose = () => { if (fc === fast) { fastReady = false; renderLat(); } };
  fast.onmessage = e => {
    if (fc !== fast) return;
    let m; try { m = JSON.parse(e.data); } catch (err) { return; }
    if (m.t === 'fast') { fastReady = true; if (mode === 'game') gpQuery(); sendMouseMode(); render(); } // agent understands the fast lane
    else if (m.t === 'ms') { laneStats = m; renderLat(); }
    else if (m.t === 'gp') { gpReady = m.ok ? true : (m.err || 'error'); renderGp(); }
  };
  // Wi-Fi hiccups make a link "disconnected" for a moment and it usually recovers by
  // itself, so give it a few seconds before replacing it. "failed" means it's gone.
  let graceTimer = null;
  conn.onconnectionstatechange = () => {
    if (pc !== conn) return;
    const st = conn.connectionState;
    if (st === 'connected') { clearTimeout(graceTimer); graceTimer = null; render(); }
    else if (st === 'disconnected' && !graceTimer) {
      graceTimer = setTimeout(() => {
        if (pc === conn && conn.connectionState !== 'connected') { closeDirect(); render(); retryDirect(300); }
      }, 4000);
      render();
    } else if (st === 'failed') { clearTimeout(graceTimer); closeDirect(); render(); retryDirect(300); }
  };
  await conn.setLocalDescription(await conn.createOffer());
  // Send the offer once candidates are gathered (or after 2 s, whichever is first)
  await new Promise(res => {
    if (conn.iceGatheringState === 'complete') return res();
    const t = setTimeout(res, 1000); // on Wi-Fi the useful candidates are in well before this
    conn.addEventListener('icegatheringstatechange', () => { if (conn.iceGatheringState === 'complete') { clearTimeout(t); res(); } });
  });
  if (pc !== conn) return;
  sendRelay({ t: 'offer', id, sdp: conn.localDescription.sdp });
  retryDirect(15000); // if it never opens, try again later (the relay keeps working meanwhile)
}
function retryDirect(ms) { clearTimeout(directTimer); directTimer = setTimeout(() => { if (!isDirect()) startDirect(); }, ms); }

// ---- status: the pill at the top and the card in settings ----
function render() {
  let cls = 'wait', short = 'Connecting', long = 'Connecting', sub = 'Reaching your laptop…';
  const ms = rtt != null ? `${rtt} ms` : '';
  const name = laptopName ? `to ${laptopName}` : '';
  if (isDirect()) {
    cls = 'on'; short = ms ? `Direct · ${ms}` : 'Direct'; long = `Connected ${name}`.trim();
    sub = `Direct link over your network${ms ? `, ${ms} response` : ''}.`;
  } else if (!relayUp) {
    sub = 'Reaching the connection service. Check that this phone is online.';
  } else if (agentOnline === false || (agentOnline && Date.now() - lastPong > 15000 && lastPong)) {
    cls = ''; short = 'Laptop offline'; long = 'Laptop offline';
    sub = 'Wake the laptop and make sure it is online. The helper starts by itself when you sign in.';
  } else if (agentOnline) {
    cls = 'on'; short = ms ? `Internet · ${ms}` : 'Internet'; long = `Connected ${name}`.trim();
    sub = `Through the internet${ms ? `, ${ms} response` : ''}. On the same Wi-Fi it switches to a faster direct link.`;
  } else { short = 'Finding laptop'; long = 'Finding your laptop'; }
  const locked = laptopLocked && (isDirect() || (relayUp && agentOnline)); // lock screen: no touchpad or typing
  if (locked) { short += ' · Locked'; long += ' (locked)'; sub += ' The laptop is locked: the touchpad and typing are paused.'; }
  document.querySelector('.m-pad').classList.toggle('locked', locked);
  for (const d of [$('dot'), $('dot2')]) d.className = 'dot ' + cls;
  $('status').textContent = short;
  $('status2').textContent = long;
  $('statusSub').textContent = sub;
  renderLat();
  if (!document.querySelector('.m-game').hidden) renderGp();
}
// Response-time readout on the touchpad: one-way time (half the round trip) and lost updates
function renderLat() {
  const el = $('lat');
  if (!el) return;
  const on = $('showLat').checked && isDirect() && rtt != null;
  el.hidden = !on;
  if (!on) return;
  const oneWay = Math.max(1, Math.round(rtt / 2));
  let text = `${oneWay} ms`;
  let warn = oneWay > 25;
  if (laneStats && laneStats.got > 20) {
    const lost = laneStats.lost / (laneStats.got + laneStats.lost) * 100;
    text += lost >= 0.1 ? ` · ${lost < 10 ? lost.toFixed(1) : Math.round(lost)}% lost` : ' · 0% lost';
    warn = warn || lost > 5;
  }
  el.textContent = text;
  el.classList.toggle('warn', warn);
}

// ---- encryption (AES-256-GCM, shared key from the link) ----
async function seal(obj) {
  obj.ts = Date.now() + clockOffset; // laptop's clock, in case this device's clock is off
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: aad }, aesKey, enc.encode(JSON.stringify(obj))));
  const out = new Uint8Array(12 + ct.length); out.set(iv); out.set(ct, 12); return out;
}
async function open(buf) {
  const u = new Uint8Array(buf);
  if (u.length < 28) return null;
  try {
    const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: u.slice(0, 12), additionalData: aad }, aesKey, u.slice(12));
    return JSON.parse(dec.decode(pt));
  } catch (e) { return null; }
}

// Relay sends go through one queue so they reach the laptop in order.
let queue = Promise.resolve();
function sendRelay(o) {
  if (!relayUp) return;
  queue = queue.then(() => seal(o)).then(p => client.publish(CMD, p, { qos: 0 })).catch(() => {});
}
// Prefer the direct link (instant, already encrypted by WebRTC); fall back to the relay.
function send(o) {
  if (isDirect()) { try { dc.send(JSON.stringify(o)); return; } catch (e) {} }
  sendRelay(o);
}

// Replies from the laptop, by either path
function fromLaptop(m) {
  if (m.t === 'answer') {
    if (pc && m.id === directId && pc.signalingState === 'have-local-offer') {
      pc.setRemoteDescription({ type: 'answer', sdp: m.sdp }).catch(() => {});
    }
    return;
  }
  if (m.host) laptopName = m.host;
  if (m.locked !== undefined) laptopLocked = !!m.locked;
  if (m.typedErr && m.typedErr === txtId) { clearTimeout(txtTimer); note('Not typed: the laptop is locked.', 'bad'); }
  if (m.typed) onTyped(m.typed, m.window);
  if (m.wins || m.icon !== undefined || m.focused !== undefined || m.tabbed !== undefined || m.closed !== undefined || m.appsError) onApps(m);
  if (m.np !== undefined || m.vol !== undefined || m.artid !== undefined || m.opened !== undefined || m.clipped !== undefined
      || m.clipImgPart !== undefined || m.clipImgErr !== undefined
      || m.clip !== undefined || m.revealed !== undefined || m.shareError) onShare(m);
  if (m.power !== undefined) onPower(m);
  if (m.timer !== undefined) onTimer(m);
  if (m.awake !== undefined) onAwake(m);
  if (m.fan !== undefined) onFan(m);
  if (m.mixer) renderMixer(m.mixer);
  if (m.stat) renderStatus(m.stat);
  if (m.bright) onBright(m.bright);
  if (m.find !== undefined) setFind(!!m.find, true);
  if (m.files) renderFiles(m.files);
  if (m.sapps) renderStartApps(m.sapps);
  if (m.taburl !== undefined) onTabUrl(m);
  if (m.launched !== undefined) onLaunched(m);
  if (m.sub) subAck[m.sub] = m.on ? Date.now() : 0; // the laptop will push this tab's changes
  if (m.pong && pings[m.pong]) {
    rtt = Date.now() - pings[m.pong]; delete pings[m.pong]; lastPong = Date.now();
    clockOffset = Math.round(m.ts - (Date.now() - rtt / 2)); // laptop clock minus ours
  }
  render();
}

async function start() {
  aesKey = await crypto.subtle.importKey('raw', unb64u(pairing.key), 'AES-GCM', false, ['encrypt', 'decrypt']);
  connectRelay();
}
function connectRelay() {
  if (client) { try { client.end(true); } catch (e) {} relayUp = false; }
  client = mqttLite.connect(BROKER, {
    clientId: 'pr-web-' + Math.random().toString(16).slice(2, 10),
    keepalive: 30, reconnectPeriod: 1500, connectTimeout: 10000, clean: true,
  });
  const c = client;
  c.on('connect', () => {
    if (client !== c) return;
    relayUp = true; relaySince = Date.now(); c.subscribe(STATUS); render(); ping();
    if (agentOnline && !isDirect()) startDirect(); // back from the background: rebuild the direct link now
  });
  c.on('close', () => { if (client !== c) return; relayUp = false; render(); });
  c.on('offline', () => { if (client !== c) return; relayUp = false; render(); });
  c.on('message', async (topic, payload) => {
    if (client !== c) return;
    const m = await open(payload);
    if (!m) return;
    const wasOnline = agentOnline;
    // A stale "offline" notice (from a copy of the agent that was replaced) must not
    // override a newer "online" one, or a working direct link.
    if (m.online) lastOnlineTs = Math.max(lastOnlineTs, m.ts || 0);
    else if (isDirect() || (m.ts || 0) < lastOnlineTs) return;
    agentOnline = !!m.online;
    if (m.online && !m.pong) lastPong = lastPong || Date.now();
    fromLaptop(m);
    if (agentOnline && !wasOnline) { startDirect(); sendMouseMode(); subscribeTabs(); } // laptop is there
  });
}
const pings = {};
const deviceName = (/iPhone|iPad|Android|Windows|Macintosh|Linux/.exec(navigator.userAgent) || ['browser'])[0];
function ping() {
  if (document.hidden || (!isDirect() && !relayUp)) return;
  const id = Math.random().toString(36).slice(2, 8);
  pings[id] = Date.now();
  if (isDirect()) send({ t: 'ping', id, ua: deviceName });
  else sendRelay({ t: 'ping', id, ua: deviceName });
}
setInterval(() => {
  // Watchdog: a relay connection can look open but pass nothing. If the laptop
  // hasn't answered for 12 s, start a fresh connection.
  if (!document.hidden && relayUp && !isDirect() && Date.now() - Math.max(lastPong, relaySince) > 12000) {
    relaySince = Date.now(); connectRelay();
  }
  ping(); render();
}, 3000);
window.__remoteState = () => ({ relayUp, agentOnline, rtt, direct: isDirect(),
  pc: pc && pc.connectionState, ice: pc && pc.iceConnectionState, dc: dc && dc.readyState,
  fast: isFast(), lane: { ...lane }, laneStats });
// Back in the app. Phones freeze pages in the background, and the connections usually come
// back looking open but dead: the relay watchdog would only notice after ~12 s, and the
// direct link even later. So after a real break, start a fresh relay connection at once,
// and check the direct link with a ping: no answer within 1.5 s and it is rebuilt.
let hiddenAt = 0, probeTimer = null;
function probeDirect() {
  clearTimeout(probeTimer);
  if (!isDirect()) { startDirect(); return; }
  const asked = Date.now();
  ping();
  probeTimer = setTimeout(() => {
    if (isDirect() && lastPong < asked) { closeDirect(); render(); startDirect(); }
  }, 1500);
}
function resume() {
  if (document.hidden) return;
  const away = hiddenAt ? Date.now() - hiddenAt : 0;
  hiddenAt = 0;
  if (client && (away > 8000 || !client.connected)) { relaySince = Date.now(); connectRelay(); }
  ping();
  probeDirect(); // iOS drops connections in the background
}
document.addEventListener('visibilitychange', () => { if (document.hidden) hiddenAt = Date.now(); else resume(); });
window.addEventListener('pageshow', e => { if (e.persisted) { hiddenAt = hiddenAt || 1; resume(); } }); // restored from the back/forward cache
window.addEventListener('online', () => { relaySince = Date.now(); connectRelay(); probeDirect(); }); // network came back (Wi-Fi switch)
render();
start();

// ================= settings =================
const sens = $('sens'), boost = $('boost'), scrollSpeed = $('scrollSpeed'), natural = $('natural'), showLat = $('showLat');
for (const [el, key] of [[sens, 'sens'], [boost, 'boost'], [scrollSpeed, 'scrollSpeed']]) {
  const v = store.get(key); if (v) el.value = v;
  el.addEventListener('input', () => store.set(key, el.value));
}
natural.checked = store.get('natural') !== '0';
natural.addEventListener('change', () => store.set('natural', natural.checked ? '1' : '0'));
showLat.checked = store.get('showLat') !== '0';
showLat.addEventListener('change', () => { store.set('showLat', showLat.checked ? '1' : '0'); renderLat(); });
// Game mouse: the laptop sends relative movement (what games read) instead of placing the cursor
const rawMouse = $('rawMouse');
rawMouse.checked = store.get('rawMouse') === '1';
function sendMouseMode() {
  if (!(isDirect() || (relayUp && agentOnline))) return;
  send({ t: 'mmode', raw: rawMouse.checked });
  send({ t: 'notify', on: $('notifyLaptop').checked }); // Windows notifications on the laptop
}
rawMouse.addEventListener('change', () => { store.set('rawMouse', rawMouse.checked ? '1' : '0'); sendMouseMode(); });

const sheet = $('sheet');
// Laptop status (battery, CPU, memory), refreshed while Settings is open
let statTimer = null;
const askStatus = () => { if (isDirect() || (relayUp && agentOnline)) send({ t: 'status' }); };
function renderStatus(st) {
  $('statCard').hidden = false;
  const bar = (id, pct, cls) => { const i = $(id); i.style.width = Math.max(0, Math.min(100, pct)) + '%'; i.className = cls || ''; };
  if (st.battery == null) { $('stBat').textContent = 'None'; $('stBatSub').textContent = 'desktop power'; bar('stBatBar', 100, 'ok'); }
  else {
    $('stBat').textContent = st.battery + '%';
    $('stBatSub').textContent = st.plugged ? (st.battery >= 100 ? 'plugged in, full' : 'charging')
      : st.minsLeft ? `about ${Math.floor(st.minsLeft / 60) ? Math.floor(st.minsLeft / 60) + ' h ' : ''}${st.minsLeft % 60} min left` : 'on battery';
    bar('stBatBar', st.battery, st.plugged ? 'ok' : st.battery <= 15 ? 'bad' : st.battery <= 30 ? 'warn' : '');
  }
  $('stCpu').textContent = st.cpu + '%';
  bar('stCpuBar', st.cpu, st.cpu >= 90 ? 'bad' : st.cpu >= 70 ? 'warn' : '');
  $('stRam').textContent = st.ramPct + '%';
  $('stRamSub').textContent = `${st.ramUsed} of ${st.ramTotal} GB · ${(st.ramTotal - st.ramUsed).toFixed(1)} GB free`;
  bar('stRamBar', st.ramPct, st.ramPct >= 90 ? 'bad' : st.ramPct >= 75 ? 'warn' : '');
}
const openSheet = () => {
  render(); askStatus(); setPage('pgMain');
  clearInterval(statTimer); statTimer = setInterval(askStatus, 3000);
  if (sheet.showModal) sheet.showModal(); else sheet.setAttribute('open', '');
};
$('sheet').addEventListener('close', () => { clearInterval(statTimer); statTimer = null; setPage('pgMain'); });
// Settings is a list; each row opens its own page (with a back arrow)
function setPage(id, back = false) {
  $$('#sheet .spage').forEach(p => { p.hidden = p.id !== id; });
  const p = $(id);
  p.classList.remove('from-right', 'from-left'); void p.offsetWidth;
  if (id !== 'pgMain') p.classList.add('from-right'); else if (back) p.classList.add('from-left');
  $('sheetTitle').textContent = p.dataset.title || (laptopName || 'Your laptop');
  $('sheetBack').hidden = id === 'pgMain';
  sheet.scrollTop = 0;
  if (id === 'pgBright') askBright();
}
// ---- brightness: the laptop's screen and monitors (Settings > Brightness)
function brightNote(text) { $('brightList').innerHTML = ''; const p = document.createElement('p'); p.className = 'empty'; p.textContent = text; $('brightList').append(p); }
function askBright() {
  if (!(isDirect() || (relayUp && agentOnline))) { brightNote('Connect to the laptop first.'); return; }
  brightNote('Reading your screens…');
  send({ t: 'bright' });
  clearTimeout(askBright.timer);
  askBright.timer = setTimeout(() => { if ($('brightList').querySelector('.empty')) brightNote("The laptop didn't answer. If this keeps happening, run install.bat on it again (older laptop app)."); }, 8000);
}
function onBright(b) {
  if (b.list) {
    clearTimeout(askBright.timer);
    const box = $('brightList'); box.innerHTML = '';
    if (!b.list.length) { brightNote('No screens found that can be dimmed from here.'); return; }
    for (const d of b.list) {
      const row = document.createElement('div'); row.className = 'bright-row'; row.dataset.id = d.id;
      const head = document.createElement('div'); head.className = 'br-head';
      head.innerHTML = `<span class="round"><svg class="ic"><use href="#i-${d.kind === 'laptop' ? 'laptop' : 'desktop'}"/></svg></span>`;
      const name = document.createElement('b'); name.textContent = d.name;
      const pct = document.createElement('span'); pct.className = 'br-pct';
      head.append(name, pct);
      row.append(head);
      if (d.value == null) {
        const n = document.createElement('small'); n.className = 'br-note';
        n.textContent = "Can't be changed from here. Turn on DDC/CI in the monitor's menu.";
        row.append(n);
      } else {
        pct.textContent = d.value + '%';
        const r = document.createElement('input'); r.type = 'range'; r.min = 0; r.max = 100; r.step = 1; r.value = d.value;
        r.setAttribute('aria-label', `${d.name} brightness`);
        let last = 0, timer = null;
        const push = () => { last = Date.now(); send({ t: 'bright', id: d.id, v: +r.value }); };
        r.addEventListener('input', () => {
          pct.textContent = r.value + '%';
          clearTimeout(timer);
          if (Date.now() - last > 150) push(); else timer = setTimeout(push, 150); // follow the finger, without flooding a slow monitor
        });
        r.addEventListener('change', () => { clearTimeout(timer); push(); });
        const n = document.createElement('small'); n.className = 'br-note'; n.hidden = true;
        row.append(r, n);
      }
      box.append(row);
    }
  }
  if (b.set) {
    const row = $('brightList').querySelector(`.bright-row[data-id="${CSS.escape(b.set.id)}"]`);
    if (!row) return;
    const n = row.querySelector('.br-note');
    if (n) { n.hidden = !b.set.err; n.textContent = b.set.err || ''; }
  }
}
$$('#sheet [data-page]').forEach(b => b.addEventListener('click', () => setPage(b.dataset.page)));
$('sheetBack').addEventListener('click', () => setPage('pgMain', true));
$('tilePower').addEventListener('click', () => { sheet.close(); $('powerBtn').click(); });
$('settingsBtn').addEventListener('click', openSheet);
$('conn').addEventListener('click', openSheet);
$('sheetClose').addEventListener('click', () => sheet.close());
sheet.addEventListener('click', e => { if (e.target === sheet) sheet.close(); }); // tap outside closes

// ---- laptop power: lock, sleep, hibernate, sign out, restart, shut down ----
const powerSheet = $('powerSheet');
let pwArmed = null, pwTimer = null;
const powerNote = (text, cls = '') => { const n = $('powerNote'); n.textContent = text; n.className = 'msg ' + cls; };
function pwDisarm() {
  clearTimeout(pwTimer);
  if (pwArmed) { pwArmed.classList.remove('armed'); pwArmed.lastChild.textContent = pwArmed.dataset.label; }
  pwArmed = null;
}
$$('.pw').forEach(b => { b.dataset.label = b.lastChild.textContent; });
$('powerBtn').addEventListener('click', () => {
  pwDisarm(); powerNote('Tap twice to confirm. Apps with unsaved work still ask before closing.');
  if (powerSheet.showModal) powerSheet.showModal(); else powerSheet.setAttribute('open', '');
  if (isDirect() || (relayUp && agentOnline)) { send({ t: 'timer' }); send({ t: 'awake' }); askFan(); } // timer, stay-awake, fan mode
});
$('powerClose').addEventListener('click', () => powerSheet.close());
powerSheet.addEventListener('click', e => { if (e.target === powerSheet) powerSheet.close(); });
powerSheet.addEventListener('close', pwDisarm);
$$('.pw').forEach(b => b.addEventListener('click', () => {
  if (!(isDirect() || (relayUp && agentOnline))) { powerNote('Not connected to the laptop right now.', 'bad'); return; }
  const a = b.dataset.pw;
  // Everything but Lock needs a second tap within 3 seconds
  if (a !== 'lock' && pwArmed !== b) {
    pwDisarm();
    pwArmed = b; b.classList.add('armed'); b.lastChild.textContent = 'Tap again';
    powerNote(`Tap ${b.dataset.label} again to confirm.`);
    pwTimer = setTimeout(() => { pwDisarm(); powerNote('Tap twice to confirm. Apps with unsaved work still ask before closing.'); }, 3000);
    return;
  }
  pwDisarm();
  send({ t: 'power', a });
  powerNote(`${b.dataset.verb}…`);
}));
// ---- sleep timer (kept on the laptop; this only shows and changes it) ----
let timerAt = 0, timerAction = '', timerTick = null;
const TIMER_NAMES = { sleep: 'Sleep', hibernate: 'Hibernate', shutdown: 'Shut down' };
$$('#timerAct button').forEach(b => b.addEventListener('click', () => {
  $$('#timerAct button').forEach(x => x.setAttribute('aria-checked', x === b));
}));
$$('.timer-mins [data-min]').forEach(b => b.addEventListener('click', () => {
  if (!(isDirect() || (relayUp && agentOnline))) { powerNote('Not connected to the laptop right now.', 'bad'); return; }
  const a = document.querySelector('#timerAct [aria-checked="true"]').dataset.ta;
  send({ t: 'timer', a, min: +b.dataset.min });
}));
$('timerCancel').addEventListener('click', () => send({ t: 'timer', cancel: true }));
function renderTimer() {
  const on = timerAt > 0;
  $('timerSet').hidden = on; $('timerOn').hidden = !on;
  clearInterval(timerTick); timerTick = null;
  if (!on) return;
  const tick = () => {
    const left = Math.max(0, timerAt - (Date.now() + clockOffset)); // the laptop's clock
    const s = Math.round(left / 1000), h = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
    $('timerLeft').textContent = `${TIMER_NAMES[timerAction] || 'Power off'} in ${h ? h + ':' + String(mm).padStart(2, '0') : mm}:${String(ss).padStart(2, '0')}`;
    if (left <= 0) { clearInterval(timerTick); timerTick = null; }
  };
  const at = new Date(timerAt - clockOffset);
  $('timerAt').textContent = `at ${at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
  tick(); timerTick = setInterval(tick, 1000);
}
function onTimer(m) {
  timerAt = m.timer ? m.timer.at : 0; timerAction = m.timer ? m.timer.a : '';
  if (m.err) powerNote(m.err, 'bad');
  renderTimer();
}

// ---- stay awake (kept on the laptop; this only shows and changes it) ----
let awakeAt = 0, awakeTick = null;
const fmtMins = n => { const h = Math.floor(n / 60), m = n % 60; return h ? `${h} h${m ? ' ' + m + ' min' : ''}` : `${m} min`; };
function startAwake(min) {
  if (!(isDirect() || (relayUp && agentOnline))) { powerNote('Not connected to the laptop right now.', 'bad'); return; }
  if (!Number.isInteger(min) || min < 1 || min > 1440) { powerNote('Pick between 1 minute and 24 hours (1440 minutes).', 'bad'); return; }
  send({ t: 'awake', min });
}
$$('[data-awake]').forEach(b => b.addEventListener('click', () => startAwake(+b.dataset.awake)));
$('awakeForm').addEventListener('submit', e => { e.preventDefault(); startAwake(Math.round(+$('awakeMin').value)); });
$('awakeMin').addEventListener('input', () => {
  const n = Math.round(+$('awakeMin').value);
  $('awakeHuman').textContent = n >= 1 && n <= 1440 ? `= ${fmtMins(n)}` : '';
});
$('awakeCancel').addEventListener('click', () => send({ t: 'awake', cancel: true }));
function renderAwake() {
  const on = awakeAt > 0;
  $('awakeSet').hidden = on; $('awakeOn').hidden = !on;
  clearInterval(awakeTick); awakeTick = null;
  if (!on) return;
  const tick = () => {
    const left = Math.max(0, awakeAt - (Date.now() + clockOffset)); // the laptop's clock
    const s = Math.round(left / 1000), h = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
    $('awakeLeft').textContent = `Staying awake · ${h ? h + ':' + String(mm).padStart(2, '0') : mm}:${String(ss).padStart(2, '0')} left`;
    if (left <= 0) { clearInterval(awakeTick); awakeTick = null; }
  };
  $('awakeAt').textContent = `until ${new Date(awakeAt - clockOffset).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
  tick(); awakeTick = setInterval(tick, 1000);
}
function onAwake(m) {
  awakeAt = m.awake ? m.awake.at : 0;
  if (m.err) powerNote(m.err, 'bad');
  else if (m.awakeNote) powerNote(m.awakeNote, 'bad');
  else if (m.awake) powerNote(`Staying awake for ${fmtMins(Math.max(1, Math.round((awakeAt - (Date.now() + clockOffset)) / 60000)))}.`, 'ok');
  renderAwake();
}

// ---- fan mode (ASUS Whisper / Standard / Performance, set on the laptop by its admin helper) ----
const FAN_TEXT = { whisper: 'Whisper: quieter, runs a little warmer.', standard: 'Standard: balanced.',
  performance: 'Performance: cools harder and lets the processor run faster. Louder.' };
let fanBusy = false, fanWait = null;
// No answer: an older laptop app, or an ASUS setting it couldn't reach
const fanTimeout = () => { clearTimeout(fanWait); fanWait = setTimeout(() => { fanBusy = false; $('fanNote').textContent = "The laptop didn't answer. If this keeps happening, run install.bat on it again."; }, 15000); };
const fanMark = mode => $$('#fanSeg [data-fan]').forEach(x => x.setAttribute('aria-checked', x.dataset.fan === mode));
function askFan() { $('fanNote').textContent = 'Reading the fan mode…'; send({ t: 'fan' }); fanTimeout(); }
$$('#fanSeg [data-fan]').forEach(b => b.addEventListener('click', () => {
  if (!(isDirect() || (relayUp && agentOnline))) { $('fanNote').textContent = 'Not connected to the laptop right now.'; return; }
  if (fanBusy) return;
  fanBusy = true; fanMark(b.dataset.fan);
  $('fanNote').textContent = 'Switching…';
  send({ t: 'fan', mode: b.dataset.fan }); fanTimeout();
}));
function onFan(m) {
  fanBusy = false; clearTimeout(fanWait);
  const f = m.fan || {};
  fanMark(f.mode);
  const temp = f.tempC != null ? ` Laptop about ${f.tempC} °C.` : '';
  $('fanNote').textContent = m.err || (FAN_TEXT[f.mode] ? FAN_TEXT[f.mode] + temp : 'Fan mode unknown.');
}

function onPower(m) {
  const b = document.querySelector(`.pw[data-pw="${m.power}"]`);
  if (!m.ok) { powerNote(m.err || "The laptop couldn't do that.", 'bad'); return; }
  powerNote(m.power === 'lock' ? 'Laptop locked.' : `${b ? b.dataset.verb : 'Done'}. The remote will disconnect.`, 'ok');
  if (m.power === 'lock') setTimeout(() => powerSheet.open && powerSheet.close(), 1200);
}

try {
  const qr = qrcode(0, 'M'); qr.addData(link); qr.make();
  const svg = qr.createSvgTag({ cellSize: 4, margin: 0, scalable: true });
  $('qrSheet').innerHTML = svg; $('qrAside').innerHTML = svg;
} catch (e) { $('qrSheet').textContent = $('qrAside').textContent = 'QR code unavailable'; }
$('copyLink').addEventListener('click', async () => {
  try { if (!(await copyToDevice(link))) throw 0; $('copyLink').textContent = 'Link copied'; setTimeout(() => $('copyLink').textContent = 'Copy link', 2000); }
  catch (e) { prompt('Copy this link', link); }
});
$('scanAgain').addEventListener('click', () => { sheet.close(); openScanner(); });
$('forget').addEventListener('click', () => {
  if (confirm('Remove this laptop from this device? You will need the link or QR code to connect again.')) {
    store.del('pr-link'); location.replace(location.pathname);
  }
});

// Sheets slide up from the bottom: a grab handle, and dragging the top down closes them
$$('dialog.sheet').forEach(d => {
  const g = document.createElement('div'); g.className = 'grab'; d.prepend(g);
  let y0 = null, dy = 0;
  for (const h of [g, d.querySelector('.sheet-head')]) {
    if (!h) continue;
    h.addEventListener('touchstart', e => { y0 = e.touches[0].clientY; dy = 0; }, { passive: true });
    h.addEventListener('touchmove', e => {
      if (y0 === null) return;
      dy = Math.max(0, e.touches[0].clientY - y0);
      d.style.transition = 'none'; d.style.transform = `translateY(${dy}px)`;
    }, { passive: true });
    h.addEventListener('touchend', () => {
      if (y0 === null) return;
      y0 = null; d.style.transition = 'transform .22s ease';
      if (dy > 110) { d.style.transform = 'translateY(100%)'; setTimeout(() => { if (d.open) d.close(); d.style.transform = d.style.transition = ''; }, 200); }
      else d.style.transform = '';
    });
  }
});

// ================= modes =================
const MODES = ['pad', 'media', 'apps', 'share', 'game'];
// Keys used to be its own tab; it now opens inside the Touchpad
if (store.get('mode') === 'keys') { store.set('mode', 'pad'); store.set('padKeys', '1'); }
let mode = MODES.includes(store.get('mode')) ? store.get('mode') : 'pad';
function setPadKeys(on) {
  document.querySelector('.m-pad').classList.toggle('with-keys', on);
  $('keysBtn').setAttribute('aria-pressed', on);
  store.set('padKeys', on ? '1' : '0');
}
setPadKeys(store.get('padKeys') === '1');
function setMode(next, dir = 0) {
  mode = next; store.set('mode', mode);
  const i = MODES.indexOf(mode);
  $$('.mode').forEach(s => {
    const on = s.dataset.mode === mode;
    s.hidden = !on;
    s.classList.remove('enter');
    if (on && dir) { s.style.setProperty('--from', `${dir * 24}px`); void s.offsetWidth; s.classList.add('enter'); }
  });
  $$('.modes button').forEach(b => b.setAttribute('aria-selected', b.dataset.mode === mode));
  const btn = document.querySelector(`.modes button[data-mode="${mode}"]`);
  if (btn) $('modeTitle').textContent = btn.textContent.trim(); // the big title on phones
  positionThumb(i);
  if (mode === 'apps') setTimeout(() => { renderApps(); requestApps(true); }); // after the script has fully loaded
  if (mode === 'game') setTimeout(() => { renderGp(); gpQuery(); });
  if (mode === 'media') setTimeout(() => requestNp(true));
  if (mode !== 'pad') setTimeout(() => setPreview(false, true));
  setTimeout(subscribeTabs); // push updates for the tab now showing
}
function positionThumb(i = MODES.indexOf(mode)) {
  // Works for the bottom bar, the landscape rail and the laptop sidebar alike
  const btn = $$('.modes button')[i];
  $('thumb').style.transform = `translate(${btn.offsetLeft - 4}px, ${btn.offsetTop - 4}px)`;
}
$$('.modes button').forEach(b => b.addEventListener('click', () => {
  const dir = Math.sign(MODES.indexOf(b.dataset.mode) - MODES.indexOf(mode));
  setMode(b.dataset.mode, dir);
}));
window.addEventListener('resize', () => positionThumb());
setMode(mode);

// Swipe left/right between modes (not on the touchpad, where swiping moves the cursor)
let swipe = null, suppressClick = 0;
$('stage').addEventListener('pointerdown', e => { if (mode !== 'pad' && e.pointerType === 'touch') swipe = { x: e.clientX, y: e.clientY }; });
$('stage').addEventListener('pointerup', e => {
  if (!swipe) return;
  const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y; swipe = null;
  if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.8) {
    const i = MODES.indexOf(mode) + (dx < 0 ? 1 : -1);
    if (i >= 0 && i < MODES.length) { suppressClick = Date.now(); setMode(MODES[i], dx < 0 ? 1 : -1); }
  }
});
$('stage').addEventListener('pointercancel', () => { swipe = null; });

// ================= theme: Auto (follows the phone) / Light / Dark =================
const darkMQ = matchMedia('(prefers-color-scheme: dark)');
const themeMetas = [...document.querySelectorAll('meta[name="theme-color"]')];
const metaDefaults = themeMetas.map(m => m.content);
function currentTheme() { const t = store.get('theme'); return t === 'light' || t === 'dark' ? t : 'auto'; }
function applyTheme(t) {
  if (t === 'auto') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = t;
  const dark = t === 'dark' || (t === 'auto' && darkMQ.matches);
  themeMetas.forEach((m, i) => { m.content = t === 'auto' ? metaDefaults[i] : (dark ? '#0A0A0C' : '#F4F4F6'); });
  $('themeSub').textContent = { auto: 'System default', light: 'Light', dark: 'Dark' }[t];
  $$('#themeSeg button').forEach(b => b.setAttribute('aria-checked', b.dataset.theme === t));
  $('themeBtn').innerHTML = `<svg class="ic"><use href="#i-${dark ? 'sun' : 'moon'}"/></svg>`;
  $('themeBtn').setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
}
function setTheme(t) { if (t === 'auto') store.del('theme'); else store.set('theme', t); applyTheme(t); }
$$('#themeSeg button').forEach(b => b.addEventListener('click', () => setTheme(b.dataset.theme)));
$('themeBtn').addEventListener('click', () => {
  const t = currentTheme();
  const dark = t === 'dark' || (t === 'auto' && darkMQ.matches);
  setTheme(dark ? 'light' : 'dark');
});
darkMQ.addEventListener('change', () => applyTheme(currentTheme()));
applyTheme(currentTheme());

// ================= apps: open windows and browser tabs on the laptop =================
let appsData = null, appsPending = false, appsAskedAt = 0, appsError = '';
let armedWin = null, armedTimer = null; // window whose close button is waiting for a second tap
const icons = {};
try { Object.assign(icons, JSON.parse(store.get('icons') || '{}')); } catch (e) {}
const iconAsked = new Set();
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function requestApps(force) {
  if (mode !== 'apps' || document.hidden) return;
  if (appsPending && !force && Date.now() - appsAskedAt < 5000) return;
  if (!isDirect() && !(relayUp && agentOnline)) { renderApps(); return; }
  appsPending = true; appsAskedAt = Date.now();
  send({ t: 'wins' });
}
onApps = m => {
  if (m.wins) { appsPending = false; appsError = ''; appsData = m.wins; renderApps(); }
  if (m.appsError) { appsPending = false; appsError = m.appsError; renderApps(); }
  if (m.icon !== undefined && m.png && /^[A-Za-z0-9+/=]+$/.test(m.png)) {
    delete icons[m.icon]; icons[m.icon] = 'data:image/png;base64,' + m.png; // newest last
    for (const k of Object.keys(icons).slice(0, -60)) delete icons[k];       // keep the 60 most recent apps
    store.set('icons', JSON.stringify(icons));
    $$(`.appicon[data-exe="${CSS.escape(m.icon)}"]`).forEach(el => { el.innerHTML = `<img alt="" src="${icons[m.icon]}">`; });
  }
  if (m.focused !== undefined || m.tabbed !== undefined) setTimeout(() => requestApps(true), 250);
  // After a close, re-read the list (an app may have asked to save, or the close failed)
  if (m.closed !== undefined) {
    setTimeout(() => requestApps(true), m.ok ? 700 : 0);
    if (m.ok) setTimeout(() => requestApps(true), 2000);
  }
};
function renderApps() {
  const list = $('appsList');
  if (!appsData) {
    list.innerHTML = `<p class="empty">${esc(appsError || (isDirect() || (relayUp && agentOnline)
      ? "Loading what's open on your laptop…" : 'Connect to your laptop to see its open apps.'))}</p>`;
    return;
  }
  const q = $('appSearch').value.trim().toLowerCase();
  const match = s => !q || String(s).toLowerCase().includes(q);
  const html = [];
  for (const w of appsData) {
    const tabs = (w.tabs || []).filter(t => w.tabs.length > 1 || t.title !== w.title);
    const shownTabs = q ? tabs.filter(t => match(t.title)) : tabs;
    if (!match(w.app) && !match(w.title) && !shownTabs.length) continue;
    if (!icons[w.exe] && !iconAsked.has(w.exe)) { iconAsked.add(w.exe); send({ t: 'icon', exe: w.exe }); }
    const icon = icons[w.exe] ? `<img alt="" src="${icons[w.exe]}">` : esc((w.app || '?')[0].toUpperCase());
    const badge = w.front ? '<span class="badge">In front</span>' : w.min ? '<span class="badge min">Minimized</span>' : '';
    html.push(`<div class="app">
      <div class="line"><button class="win" data-win="${+w.id}"><span class="appicon" data-exe="${esc(w.exe)}">${icon}</span>
        <span class="t"><b>${esc(w.app)}</b><small>${esc(w.title)}</small></span>${badge}</button>
        ${armedWin === +w.id ? `<button class="x armed" data-closewin="${+w.id}">Close</button>`
          : `<button class="x" data-closewin="${+w.id}" aria-label="Close ${esc(w.app)} window"><svg class="ic"><use href="#i-close"/></svg></button>`}</div>
      ${shownTabs.length ? `<div class="tabs">${shownTabs.map(t => `<div class="line">
        <button class="tab${t.active ? ' active' : ''}" data-win="${+w.id}" data-i="${+t.i}" data-title="${esc(t.title)}">
          <svg class="ic"><use href="#i-globe"/></svg><span>${esc(t.title)}</span></button>
        <button class="x" data-closetab data-win="${+w.id}" data-i="${+t.i}" data-title="${esc(t.title)}" aria-label="Close tab ${esc(t.title)}"><svg class="ic"><use href="#i-close"/></svg></button></div>`).join('')}</div>` : ''}
    </div>`);
  }
  list.innerHTML = html.join('') || `<p class="empty">${q ? 'Nothing open matches your search.' : 'No open windows on the laptop.'}</p>`;
}
function disarmClose() {
  clearTimeout(armedTimer);
  if (armedWin != null) { armedWin = null; renderApps(); }
}
$('appsList').addEventListener('click', e => {
  if (Date.now() - suppressClick < 400) return;
  const x = e.target.closest('.x');
  if (x && x.hasAttribute('data-closetab')) {
    // Tabs close on one tap, like the × in the browser
    const id = +x.dataset.win, i = +x.dataset.i, title = x.dataset.title;
    send({ t: 'closetab', win: id, i, title });
    const w = appsData && appsData.find(w => w.id === id);
    if (w && w.tabs) w.tabs = w.tabs.filter(t => !(t.i === i && t.title === title));
    armedWin = null; renderApps();
    return;
  }
  if (x) {
    // Whole windows take a second tap, so a stray tap can't close an app
    const id = +x.dataset.closewin;
    clearTimeout(armedTimer);
    if (armedWin !== id) {
      armedWin = id; renderApps();
      armedTimer = setTimeout(disarmClose, 3000);
      return;
    }
    armedWin = null;
    send({ t: 'closewin', id });
    if (appsData) appsData = appsData.filter(w => w.id !== id);
    renderApps();
    return;
  }
  disarmClose();
  const tab = e.target.closest('.tab'), win = e.target.closest('.win');
  if (tab) {
    send({ t: 'tab', win: +tab.dataset.win, i: +tab.dataset.i, title: tab.dataset.title });
    tab.parentElement.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t === tab));
  } else if (win) {
    send({ t: 'focus', id: +win.dataset.win });
    $$('.badge:not(.min)').forEach(b => b.remove());
    win.insertAdjacentHTML('beforeend', '<span class="badge">In front</span>');
  }
});
$('appSearch').addEventListener('input', renderApps);
$('appsRefresh').addEventListener('click', () => {
  const b = $('appsRefresh'); b.classList.remove('spin'); void b.offsetWidth; b.classList.add('spin');
  requestApps(true);
});
setInterval(() => { if (!pushing('apps')) requestApps(false); }, 3000); // only for an older laptop helper

// ================= now playing + volume (Media tab) =================
let np = null, npAt = 0, npTimer = null, volDragging = false, artShown = '';
function requestNp() {
  clearTimeout(npTimer);
  if (mode !== 'media' || document.hidden) return;
  // With push updates the laptop sends changes itself; only an older laptop helper is asked
  if (!pushing('np') && (isDirect() || (relayUp && agentOnline))) send({ t: 'np' });
  npTimer = setTimeout(requestNp, 2500);
}

// ---- push updates: while Apps or Media is open, the laptop sends changes itself ----
const subAck = { apps: 0, np: 0 }; // when the laptop last confirmed each subscription
const pushing = topic => Date.now() - subAck[topic] < 45000;
function subscribeTabs() {
  const reach = isDirect() || (relayUp && agentOnline);
  for (const [topic, tab] of [['apps', 'apps'], ['np', 'media']]) {
    if (mode === tab && !document.hidden && reach) send({ t: 'sub', topic, on: true });
    else if (subAck[topic]) { if (reach) send({ t: 'sub', topic, on: false }); subAck[topic] = 0; }
  }
}
setInterval(subscribeTabs, 20000); // renew (the laptop forgets a subscription after 60 s)
document.addEventListener('visibilitychange', subscribeTabs);
function renderNp() {
  const has = np && np.title;
  $('npTitle').textContent = has ? np.title : 'Nothing playing';
  $('npSub').textContent = has ? [np.artist, np.app].filter(Boolean).join(' · ') + (np.state === 'paused' ? ' · Paused' : '')
    : 'Play something on the laptop';
  const seekBox = $('npSeek');
  seekBox.hidden = !(has && np.end > 0);
  if (!seekBox.hidden && !seekDragging) {
    const pos = Math.min(np.end, np.state === 'playing' ? np.pos + (Date.now() - npAt) / 1000 : np.pos);
    $('seekSlider').value = Math.round(pos / np.end * 1000);
    $('npPos').textContent = fmtTime(pos); $('npEnd').textContent = fmtTime(np.end);
  }
  const art = $('npArt');
  if (!has || !np.art) { art.classList.remove('has'); art.style.backgroundImage = ''; artShown = ''; }
  else if (np.art !== artShown) {
    const id = artShown = np.art;
    artGet(id).then(u => { if (!np || np.art !== id) return; if (u) showArt(u); else send({ t: 'art', id }); });
  }
}
// ---- seek bar ----
let seekDragging = false;
const fmtTime = s => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
$('seekSlider').addEventListener('input', e => {
  seekDragging = true;
  if (np && np.end) $('npPos').textContent = fmtTime(e.target.value / 1000 * np.end);
});
$('seekSlider').addEventListener('change', e => {
  seekDragging = false;
  if (!np || !np.end) return;
  const pos = e.target.value / 1000 * np.end;
  send({ t: 'seek', pos });
  np.pos = pos; npAt = Date.now(); renderNp(); // move straight away; the laptop confirms
});

// ---- volume for each app (mixer) ----
const mixerSheet = $('mixerSheet');
let mixTimer = null, mixDragging = false;
$('mixerBtn').addEventListener('click', e => {
  e.preventDefault();
  if (!(isDirect() || (relayUp && agentOnline))) return;
  if (mixerSheet.showModal) mixerSheet.showModal(); else mixerSheet.setAttribute('open', '');
  send({ t: 'mixer' });
  clearInterval(mixTimer); mixTimer = setInterval(() => { if (!mixDragging) send({ t: 'mixer' }); }, 2500);
});
$('mixerClose').addEventListener('click', () => mixerSheet.close());
mixerSheet.addEventListener('click', e => { if (e.target === mixerSheet) mixerSheet.close(); });
mixerSheet.addEventListener('close', () => { clearInterval(mixTimer); mixTimer = null; });
function renderMixer(apps) {
  if (mixDragging) return;
  const list = $('mixList');
  if (!apps.length) { list.innerHTML = '<p class="empty">No apps are playing sound right now.</p>'; return; }
  list.innerHTML = apps.map(a => {
    if (a.exe !== 'system' && !icons[a.exe] && !iconAsked.has(a.exe)) { iconAsked.add(a.exe); send({ t: 'icon', exe: a.exe }); }
    const icon = icons[a.exe] ? `<img alt="" src="${icons[a.exe]}">` : esc((a.name || '?')[0].toUpperCase());
    return `<div class="mix-row" data-exe="${esc(a.exe)}">
      <span class="appicon" data-exe="${esc(a.exe)}">${icon}</span>
      <b>${esc(a.name)}</b>
      <button class="mute" aria-pressed="${!!a.muted}">${a.muted ? 'Muted' : 'Mute'}</button>
      <input type="range" min="0" max="100" value="${+a.vol || 0}" aria-label="${esc(a.name)} volume">
    </div>`;
  }).join('');
}
$('mixList').addEventListener('input', e => {
  if (e.target.type !== 'range') return;
  mixDragging = true;
  const exe = e.target.closest('.mix-row').dataset.exe;
  clearTimeout(e.target._t); e.target._t = setTimeout(() => send({ t: 'appvol', exe, v: +e.target.value }), 60);
});
$('mixList').addEventListener('change', e => { if (e.target.type === 'range') { mixDragging = false; send({ t: 'appvol', exe: e.target.closest('.mix-row').dataset.exe, v: +e.target.value }); } });
$('mixList').addEventListener('click', e => {
  const b = e.target.closest('.mute'); if (!b) return;
  const muted = b.getAttribute('aria-pressed') !== 'true';
  b.setAttribute('aria-pressed', muted); b.textContent = muted ? 'Muted' : 'Mute';
  send({ t: 'appvol', exe: b.closest('.mix-row').dataset.exe, muted });
});

const showArt = u => { const a = $('npArt'); a.style.backgroundImage = `url(${u})`; a.classList.add('has'); };

// Artwork cache: the browser's Cache Storage (roomy), not localStorage (5 MB, shared with
// settings). Only the ART_KEEP most recent covers are kept.
const ART_CACHE = 'pr-art', ART_KEEP = 50, artMem = new Map(); // id -> object URL
const artKey = id => location.origin + '/__art/' + encodeURIComponent(id);
for (let i = localStorage.length - 1; i >= 0; i--) { // one-time: drop covers the old version kept in localStorage
  try { const k = localStorage.key(i); if (k && k.startsWith('art:')) localStorage.removeItem(k); } catch (e) {}
}
async function artTouch(id, cache) {
  let order = [];
  try { order = JSON.parse(store.get('artOrder') || '[]'); } catch (e) {}
  order = order.filter(x => x !== id); order.push(id);
  const old = order.splice(0, Math.max(0, order.length - ART_KEEP));
  store.set('artOrder', JSON.stringify(order));
  for (const x of old) { try { await cache.delete(artKey(x)); } catch (e) {} const u = artMem.get(x); if (u) URL.revokeObjectURL(u); artMem.delete(x); }
}
async function artGet(id) {
  if (artMem.has(id)) return artMem.get(id);
  try {
    const cache = await caches.open(ART_CACHE), hit = await cache.match(artKey(id));
    if (hit) { const u = URL.createObjectURL(await hit.blob()); artMem.set(id, u); artTouch(id, cache); return u; }
  } catch (e) {}
  return null;
}
async function artPut(id, b64) {
  const blob = new Blob([Uint8Array.from(atob(b64), c => c.charCodeAt(0))], { type: 'image/jpeg' });
  const u = URL.createObjectURL(blob);
  artMem.set(id, u);
  try { const cache = await caches.open(ART_CACHE); await cache.put(artKey(id), new Response(blob)); await artTouch(id, cache); } catch (e) {}
  return u;
}
setInterval(() => { if (mode === 'media' && np && np.state === 'playing') renderNp(); }, 1000);
function showVol(v, muted) {
  if (!volDragging) $('volSlider').value = v;
  $('volPct').textContent = muted ? 'Muted' : v + '%';
}
let volSendTimer = null;
$('volSlider').addEventListener('input', e => {
  volDragging = true; $('volPct').textContent = e.target.value + '%';
  clearTimeout(volSendTimer);
  volSendTimer = setTimeout(() => send({ t: 'setvol', v: +e.target.value }), 60);
});
$('volSlider').addEventListener('change', e => { volDragging = false; send({ t: 'setvol', v: +e.target.value }); });
// Media keys change what's playing and the volume: refresh right after
$$('.m-media [data-k]').forEach(b => b.addEventListener('click', () => setTimeout(requestNp, 350)));

// ================= share: links, text, clipboard, files =================
const shareNote = (text, cls = '') => { const n = $('shareNote'); n.textContent = text; n.className = 'msg ' + cls; };
const isUrl = t => /^https?:\/\/\S+$/i.test(t.trim());
function connectedForShare() {
  if (isDirect() || (relayUp && agentOnline)) return true;
  shareNote('Not connected to the laptop right now.', 'bad');
  return false;
}
function sendLink(text) {
  text = text.trim();
  if (!text) { shareNote('Paste or type something first.', 'bad'); return; }
  if (!connectedForShare()) return;
  if (isUrl(text)) { send({ t: 'open', url: text }); shareNote('Opening on the laptop…'); }
  else { send({ t: 'clip', text }); shareNote("That isn't a link, so it went to the laptop's clipboard instead."); }
}
$('shareOpen').addEventListener('click', () => sendLink($('shareText').value));
// An image waiting to go to the laptop's clipboard (pasted, or picked from Photos)
let shareImage = null;
function setShareImage(blob) {
  shareImage = blob;
  const box = $('shareImgBox'), img = $('shareImg');
  if (img.src) URL.revokeObjectURL(img.src);
  box.hidden = !blob;
  if (blob) { img.src = URL.createObjectURL(blob); shareNote(`Image ready (${fmtSize(blob.size)}). Tap Copy to laptop.`); }
  else img.removeAttribute('src');
  $('shareOpen').disabled = !!blob;
}
$('shareImgClear').addEventListener('click', () => { setShareImage(null); shareNote(''); });
$('shareImgPick').addEventListener('change', e => { const f = e.target.files[0]; e.target.value = ''; if (f) setShareImage(f); });
$('shareCopy').addEventListener('click', () => {
  if (shareImage) {
    if (!bulkOpen()) { shareNote('Images need the direct link (same Wi-Fi as the laptop).', 'bad'); return; }
    const f = shareImage instanceof File ? shareImage : new File([shareImage], 'image.' + (shareImage.type.split('/')[1] || 'png'), { type: shareImage.type });
    queueFile(f, true);
    shareNote('Copying the image to the laptop…');
    return;
  }
  const text = $('shareText').value;
  if (!text.trim()) { shareNote('Paste or type something first.', 'bad'); return; }
  if (!connectedForShare()) return;
  send({ t: 'clip', text }); shareNote('Copying to the laptop…');
});
$('sharePaste').addEventListener('click', async () => {
  // A copied image (screenshot, photo) if there is one, else text
  try {
    if (navigator.clipboard.read) {
      for (const item of await navigator.clipboard.read()) {
        const type = item.types.find(t => t.startsWith('image/'));
        if (type) { setShareImage(await item.getType(type)); return; }
      }
    }
  } catch (e) { /* fall through to text */ }
  try { setShareImage(null); $('shareText').value = await navigator.clipboard.readText(); shareNote(''); }
  catch (e) { shareNote('Allow pasting, or long-press the box and tap Paste.', 'bad'); $('shareText').focus(); }
});
$('clipGet').addEventListener('click', () => { if (connectedForShare()) send({ t: 'getclip' }); });
let clipValue = '';
const setLabel = (btn, text) => { btn.lastChild.textContent = text; };
// Put text on this device's clipboard. Must start inside the tap. The modern API can be refused
// (page not focused, older browsers); the old copy command, from a hidden box, works in those cases.
async function copyToDevice(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* try the old way */ }
  const ta = document.createElement('textarea');
  ta.value = text; ta.setAttribute('readonly', ''); ta.className = 'copy-sink';
  document.body.appendChild(ta);
  ta.select(); ta.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) {}
  ta.remove();
  return ok;
}
$('clipCopy').addEventListener('click', async () => {
  if (clipImage) { copyImageToPhone(); return; }
  if (!clipValue) { setLabel($('clipCopy'), 'Nothing to copy'); setTimeout(() => setLabel($('clipCopy'), 'Copy to phone'), 2000); return; }
  if (await copyToDevice(clipValue)) setLabel($('clipCopy'), 'Copied to phone');
  else {  // last resort: select the text so the phone's own Copy button appears
    const r = document.createRange(); r.selectNodeContents($('clipText'));
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
    setLabel($('clipCopy'), 'Selected: tap Copy');
  }
  setTimeout(() => setLabel($('clipCopy'), 'Copy to phone'), 2000);
});

onShare = m => {
  if (m.np !== undefined) { np = m.np && m.np.title ? m.np : null; npAt = Date.now(); renderNp(); }
  if (m.vol !== undefined) showVol(m.vol, m.muted);
  if (m.artid !== undefined && m.data) {
    const id = m.artid;
    artPut(id, m.data).then(u => { if (np && np.art === id) showArt(u); });
  }
  if (m.opened !== undefined) shareNote(m.opened ? 'Opened on the laptop.' : 'Only web links (http or https) can be opened.', m.opened ? 'ok' : 'bad');
  if (m.clipped !== undefined) shareNote(m.clipped ? "Copied to the laptop's clipboard. Press Ctrl+V there." : "Couldn't reach the laptop's clipboard. Try again.", m.clipped ? 'ok' : 'bad');
  if (m.clipped === true) localNotify('Copied to the laptop', 'It\u2019s on the laptop\u2019s clipboard. Press Ctrl+V there to paste.', 'clip');
  if (m.clip !== undefined) {
    clipValue = m.clip;
    clipImage = null; clipParts = null;
    $('clipImg').hidden = true; $('clipSave').hidden = true;
    $('clipBox').hidden = false;
    $('clipText').hidden = false;
    $('clipText').textContent = m.clip || (m.clipImg ? `Getting the image from the laptop (${fmtSize(m.clipImg.size)})…`
      : "The laptop's clipboard is empty (or holds a file that isn't an image).");
    $('clipCopy').hidden = !m.clip;
    if (!m.clip && m.clipImg) send({ t: 'getclipimg' }); // a picture: fetch it, in pieces
    const open = $('clipOpen');
    open.hidden = !isUrl(m.clip || '');
    if (!open.hidden) open.href = m.clip.trim();
  }
  if (m.clipImgPart !== undefined) onClipImagePart(m);
  if (m.clipImgErr) { $('clipText').hidden = false; $('clipText').textContent = m.clipImgErr; }
  if (m.shareError) shareNote('Something went wrong on the laptop. Try again.', 'bad');
};

// ---- photos and files, sent one at a time over the bulk lane ----
const CHUNK = 16 * 1024;
const xferQueue = [];
let xferBusy = false, xferWait = null;
const fmtSize = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';
// clip = true: the file is an image for the laptop's clipboard, not for Downloads
function queueFile(f, clip = false) {
  const li = document.createElement('li');
  li.innerHTML = '<span></span><small>Waiting</small><div class="bar"><i></i></div>';
  li.firstChild.textContent = clip ? 'Image → laptop clipboard' : f.name;
  $('xfers').prepend(li);
  xferQueue.push({ f, li, clip, id: Math.random().toString(36).slice(2, 10) });
  pumpXfers();
}
$('fileInput').addEventListener('change', e => {
  for (const f of e.target.files) queueFile(f);
  e.target.value = '';
});
const xferState = (x, text, pct, cls) => {
  x.li.children[1].textContent = text;
  if (pct != null) x.li.querySelector('.bar i').style.width = pct + '%';
  if (cls) x.li.className = cls;
};
const bulkOpen = () => bc && bc.readyState === 'open';
function drain(ch) {
  return new Promise(res => {
    const done = () => { ch.removeEventListener('bufferedamountlow', done); clearInterval(t); res(); };
    const t = setInterval(() => { if (ch.readyState !== 'open' || ch.bufferedAmount <= ch.bufferedAmountLowThreshold) done(); }, 200);
    ch.addEventListener('bufferedamountlow', done);
  });
}
const savedBatch = []; // names saved on the laptop since the queue started
async function pumpXfers() {
  if (xferBusy) return;
  xferBusy = true;
  while (xferQueue.length) {
    const x = xferQueue.shift();
    if (!bulkOpen()) { xferState(x, 'Needs the direct link (same Wi-Fi)', 100, 'fail'); continue; }
    try {
      const ch = bc;
      ch.send(JSON.stringify({ t: 'fs', id: x.id, name: x.f.name, size: x.f.size, clip: !!x.clip }));
      for (let off = 0; off < x.f.size; off += CHUNK) {
        if (ch.bufferedAmount > 1024 * 1024) await drain(ch);
        if (ch !== bc || ch.readyState !== 'open') throw new Error('lost');
        ch.send(await x.f.slice(off, off + CHUNK).arrayBuffer());
        if ((off / CHUNK) % 16 === 0) xferState(x, `${fmtSize(off)} of ${fmtSize(x.f.size)}`, off / x.f.size * 95);
      }
      xferState(x, 'Saving…', 97);
      const result = await new Promise((res, rej) => {
        xferWait = { id: x.id, res, rej };
        ch.send(JSON.stringify({ t: 'fe', id: x.id }));
        setTimeout(() => rej(new Error('timeout')), 120000);
      });
      xferState(x, '', 100, 'done');
      if (x.clip) { // image is now on the laptop's clipboard
        x.li.children[1].textContent = 'Copied';
        shareNote('Image copied to the laptop. Press Ctrl+V there to paste it.', 'ok');
        localNotify('Image copied to the laptop', 'It\u2019s on the laptop\u2019s clipboard. Press Ctrl+V there to paste.', 'clip');
        setShareImage(null);
        continue;
      }
      const b = document.createElement('button'); b.textContent = 'Show on laptop';
      b.onclick = () => send({ t: 'reveal', path: result.path });
      x.li.children[1].replaceWith(b);
      x.li.firstChild.textContent = result.name;
      savedBatch.push(result.name);
    } catch (e) {
      xferState(x, e.message === 'lost' ? 'Connection dropped. Try again.' : (x.clip ? "Couldn't copy it on the laptop" : "Couldn't save it on the laptop"), 100, 'fail');
      if (x.clip) shareNote(e.message === 'lost' ? 'Connection dropped. Try again.' : (e.message || "Couldn't copy the image."), 'bad');
      try { if (bulkOpen()) bc.send(JSON.stringify({ t: 'fx' })); } catch (err) {}
    } finally { xferWait = null; }
  }
  xferBusy = false;
  if (savedBatch.length) { // the queue is empty: one notification for everything saved
    const names = savedBatch.splice(0);
    const photo = names.every(n => /\.(jpe?g|png|heic|heif|webp|gif)$/i.test(n));
    const what = names.length === 1 ? (photo ? 'Photo' : 'File') : `${names.length} ${photo ? 'photos' : 'files'}`;
    localNotify(`${what} saved on the laptop`, (names.length === 1 ? names[0] : names.slice(0, 3).join(', ') + (names.length > 3 ? ` and ${names.length - 3} more` : '')) + '. In Downloads \u203a Phone Remote.', 'files');
  }
}

// ================= screen preview (behind the touchpad) =================
let previewOn = false, shotPending = false, shotUrl = null, shotTimer = null, shotGuard = null;
let shotZoom = [1, 2, 3].includes(+store.get('zoom')) ? +store.get('zoom') : 1; // 2x, 3x: a close-up around the cursor
function setPreview(on, quiet) {
  if (on && !bulkOpen()) {
    if (!quiet) { const l = $('lat'); l.hidden = false; l.textContent = 'Preview needs the direct link'; }
    on = false;
  }
  previewOn = on;
  $('prevBtn').setAttribute('aria-pressed', on);
  $('zoomBtn').hidden = !on;
  $('pad').classList.toggle('previewing', on);
  $('pad').querySelector('.hint').textContent = on ? 'Tap the picture to put the cursor there · tap twice to click there'
    : 'Tap to click · two fingers to scroll or right-click';
  if (on) $('pad').classList.remove('used'); // show the hint again until the pad is used
  $('padShot').hidden = !on;
  if (on) requestShot();
  else { clearTimeout(shotTimer); if (shotUrl) { URL.revokeObjectURL(shotUrl); shotUrl = null; } $('padShot').removeAttribute('src'); }
}
function requestShot() {
  if (!previewOn || shotPending || snapBusy || document.hidden || !bulkOpen()) return;
  shotPending = true;
  const w = Math.round(Math.min(1280, Math.max(320, $('pad').clientWidth * (devicePixelRatio || 1))));
  bc.send(JSON.stringify({ t: 'shot', w, z: shotZoom, fresh: !shotUrl })); // fresh: nothing shown yet, so send a frame even if unchanged
  clearTimeout(shotGuard);
  shotGuard = setTimeout(() => { shotPending = false; requestShot(); }, 3000); // never get stuck waiting
}
// The button sits on the touchpad: keep its taps from becoming clicks on the laptop
for (const ev of ['pointerdown', 'pointerup', 'pointermove']) document.querySelector('.pad-tools').addEventListener(ev, e => e.stopPropagation());
$('prevBtn').addEventListener('click', e => { e.stopPropagation(); setPreview(!previewOn); });
$('keysBtn').addEventListener('click', e => { e.stopPropagation(); setPadKeys($('keysBtn').getAttribute('aria-pressed') !== 'true'); });
// Zoom: 1x -> 2x -> 3x -> 1x. The laptop sends a sharper close-up around the cursor.
const showZoom = () => { $('zoomBtn').lastChild.textContent = shotZoom + '×'; $('zoomBtn').setAttribute('aria-pressed', shotZoom > 1); };
showZoom();
$('zoomBtn').addEventListener('click', e => {
  e.stopPropagation();
  shotZoom = shotZoom >= 3 ? 1 : shotZoom + 1;
  store.set('zoom', shotZoom); showZoom();
  if (shotUrl) { URL.revokeObjectURL(shotUrl); shotUrl = null; } // ask for a fresh frame at the new zoom
  clearTimeout(shotTimer); shotPending = false; requestShot();
});
document.addEventListener('visibilitychange', () => { if (!document.hidden && previewOn) requestShot(); });

onBulk = data => {
  if (data === null) { // bulk lane opened or closed
    if (!bulkOpen()) { if (xferWait) xferWait.rej(new Error('lost')); if (previewOn) setPreview(false, true); if (dl && dl.on) dlFail('The connection dropped. Try again.'); }
    return;
  }
  if (data instanceof ArrayBuffer && dl && dl.on) { onDlChunk(data); return; } // a piece of a laptop file
  if (data instanceof ArrayBuffer) { // a screen frame
    shotPending = false; clearTimeout(shotGuard);
    if (!previewOn) return;
    const url = URL.createObjectURL(new Blob([data], { type: 'image/jpeg' }));
    const img = $('padShot'), old = shotUrl;
    img.onload = () => { if (old) URL.revokeObjectURL(old); };
    img.src = shotUrl = url;
    clearTimeout(shotTimer); shotTimer = setTimeout(requestShot, 180); // about 4-5 frames a second
    return;
  }
  let m; try { m = JSON.parse(data); } catch (e) { return; }
  if (m.t === 'gs' || m.t === 'ge' || m.t === 'gerr') { onDlMsg(m); return; }
  if (m.t === 'fd' && xferWait && m.id === xferWait.id) xferWait.res(m);
  else if (m.t === 'ferr' && xferWait && m.id === xferWait.id) xferWait.rej(new Error(m.err));
  else if (m.t === 'shotError') { shotPending = false; clearTimeout(shotTimer); shotTimer = setTimeout(requestShot, 1000); }
  else if (m.t === 'same') { // screen unchanged: keep the picture, ask again shortly
    shotPending = false; clearTimeout(shotGuard); clearTimeout(shotTimer); shotTimer = setTimeout(requestShot, 250);
  }
};

// ================= game controller (laptop sees a PS4 DualShock) =================
const gp = $('gamepad');
const GP_BITS = ['cross', 'circle', 'square', 'triangle', 'l1', 'r1', 'l2', 'r2', 'share', 'options',
  'l3', 'r3', 'ps', 'touchpad', 'up', 'down', 'left', 'right'];
const gs = { b: 0, lx: 0, ly: 0, rx: 0, ry: 0, n: 0 };
let gpOpen = false, gpTimer = null, gpReady = null; // gpReady: null = not known yet, true, or an error code

function gpSend() {
  if (!isFast() || fc.bufferedAmount > 16384) return;
  gs.n++;
  const r = v => Math.round(Math.max(-1, Math.min(1, v)) * 1000);
  const m = { t: 'G', k: lane.k, n: gs.n, b: gs.b, lx: r(gs.lx), ly: r(gs.ly), rx: r(gs.rx), ry: r(gs.ry),
    l2: gs.b >> 6 & 1 ? 1000 : 0, r2: gs.b >> 7 & 1 ? 1000 : 0, ty: padType() };
  try { fc.send(JSON.stringify(m)); } catch (e) {}
}
function gpQuery() { if (isFast()) try { fc.send(JSON.stringify({ t: 'gpq', ty: padType() })); } catch (e) {} }

// Which controller the laptop sees: PS4 (modern games) or Xbox 360 (older games,
// and mods like GInput for the classic GTA trilogy that only read Xbox pads)
function padType() { return store.get('padType') === 'x360' ? 'x360' : 'ds4'; }
const PAD_NOTES = {
  ds4: 'Your laptop sees a PS4 controller, so games show PlayStation buttons and give you analog movement and aim assist.',
  x360: 'Your laptop sees an Xbox 360 controller, for older games and mods that only read Xbox pads (like GInput for the GTA trilogy). Buttons map ✕ = A, ○ = B, □ = X, △ = Y.',
};
function renderPadType() {
  const t = padType();
  $$('#padTypeSeg button').forEach(b => b.setAttribute('aria-checked', b.dataset.pad === t));
  $('padTypeNote').textContent = PAD_NOTES[t];
}
$$('#padTypeSeg button').forEach(b => b.addEventListener('click', () => {
  if (b.dataset.pad === padType()) return;
  store.set('padType', b.dataset.pad);
  renderPadType();
  gpReady = null; renderGp();
  gpQuery(); // the laptop unplugs one controller and plugs in the other
}));
renderPadType();
function renderGp() {
  const el = $('gpStatus'), start = $('gpStart');
  let cls = 'bad', text;
  if (!isDirect() && pc && ['new', 'connecting'].includes(pc.connectionState)) { cls = ''; text = 'Setting up the direct link…'; }
  else if (!isDirect()) text = 'Connect on the same Wi-Fi as the laptop. The controller needs the direct link.';
  else if (!isFast()) text = 'Update the laptop helper (run install.bat again) to use the controller.';
  else if (gpReady === null) { cls = ''; text = 'Checking the laptop…'; }
  else if (gpReady === true) { cls = 'ok'; text = `Ready. The laptop has ${padType() === 'x360' ? 'an Xbox 360' : 'a PS4'} controller plugged in.`; }
  else if (gpReady === 'missing-driver') text = 'The laptop needs the free ViGEmBus controller driver. Run install.bat again and accept the driver install.';
  else text = 'Run install.bat again on the laptop to add controller support.';
  el.textContent = text;
  el.className = 'game-status ' + cls;
  start.disabled = gpReady !== true;
  const lat = $('gpLat');
  if (lat) lat.textContent = rtt != null && isDirect() ? `${Math.max(1, Math.round(rtt / 2))} ms` : 'offline';
}

function gpOpenView() {
  gp.hidden = false; gpOpen = true;
  try { const p = document.documentElement.requestFullscreen && document.documentElement.requestFullscreen({ navigationUI: 'hide' }); p && p.catch(() => {}); } catch (e) {}
  try { const p = screen.orientation && screen.orientation.lock && screen.orientation.lock('landscape'); p && p.catch(() => {}); } catch (e) {}
  clearInterval(gpTimer);
  gpTimer = setInterval(() => { gpSend(); }, 33); // steady stream: lost packets don't matter, silence = let go
  renderGp();
}
function gpNeutral() {
  gs.b = 0; gs.lx = gs.ly = gs.rx = gs.ry = 0;
  $$('#gamepad .on').forEach(b => b.classList.remove('on'));
  for (const z of gpZones) resetZone(z);
  gpPresses.clear();
}
function gpCloseView() {
  gpNeutral(); gpSend();
  clearInterval(gpTimer); gpTimer = null;
  gp.hidden = true; gpOpen = false;
  try { document.fullscreenElement && document.exitFullscreen(); } catch (e) {}
  try { screen.orientation && screen.orientation.unlock && screen.orientation.unlock(); } catch (e) {}
}
$('gpStart').addEventListener('click', gpOpenView);
document.addEventListener('visibilitychange', () => { if (document.hidden && gpOpen) { gpNeutral(); gpSend(); } });
gp.addEventListener('contextmenu', e => e.preventDefault());

// ---- controller input ----
// iPhone Safari is tracked with native touch events (by touch identifier): its
// pointer events can cancel a second finger as a "pinch" and lose a finger-up,
// which left a stick dead. A mouse (laptop testing) uses pointer events.
const gpPresses = new Map(); // touch/pointer id -> button element
const setBit = (name, on) => {
  const i = GP_BITS.indexOf(name);
  gs.b = on ? gs.b | (1 << i) : gs.b & ~(1 << i);
};
function btnDown(id, btn) {
  gpPresses.set(id, btn);
  setBit(btn.dataset.b, true); btn.classList.add('on'); gpSend();
}
function btnUp(id) {
  const btn = gpPresses.get(id);
  if (!btn) return;
  gpPresses.delete(id);
  if (![...gpPresses.values()].includes(btn)) { setBit(btn.dataset.b, false); btn.classList.remove('on'); }
  gpSend();
}

// Sticks: put a finger down anywhere in the half and the stick appears under it
const STICK_R = 52; // px of finger travel for a full push
const gpZones = [
  { el: $('gpLeft'), x: 'lx', y: 'ly', pid: null, ox: 0, oy: 0 },
  { el: $('gpRight'), x: 'rx', y: 'ry', pid: null, ox: 0, oy: 0 },
];
function resetZone(z) {
  z.pid = null; gs[z.x] = 0; gs[z.y] = 0;
  z.el.classList.remove('active');
  const stick = z.el.firstElementChild;
  stick.style.left = stick.style.top = '';
  stick.firstElementChild.style.transform = '';
}
function zoneStart(z, id, x, y) {
  const r = z.el.getBoundingClientRect(), stick = z.el.firstElementChild;
  z.pid = id; z.ox = x; z.oy = y;
  stick.style.left = (x - r.left) + 'px'; stick.style.top = (y - r.top) + 'px';
  z.el.classList.add('active');
}
function zoneMove(z, x, y) {
  let dx = x - z.ox, dy = y - z.oy;
  const d = Math.hypot(dx, dy);
  if (d > STICK_R) { dx *= STICK_R / d; dy *= STICK_R / d; }
  z.el.firstElementChild.firstElementChild.style.transform = `translate(${dx}px, ${dy}px)`;
  const nx = dx / STICK_R, ny = dy / STICK_R;
  if (Math.abs(nx - gs[z.x]) + Math.abs(ny - gs[z.y]) > 0.01) { gs[z.x] = nx; gs[z.y] = ny; gpSend(); }
}
const zoneOf = id => gpZones.find(z => z.pid === id);

// One finger (or the mouse) touches down at x,y on element el
function inputStart(id, el, x, y) {
  if (!el) return;
  if (el.closest('[data-gp-exit]')) { gpCloseView(); return; }
  const btn = el.closest('#gamepad [data-b]');
  if (btn) { btnDown(id, btn); return; }
  const zel = el.closest('.gp-zone');
  const z = zel && gpZones.find(z => z.el === zel);
  if (z && z.pid == null) zoneStart(z, id, x, y);
}
function inputMove(id, x, y) {
  const z = zoneOf(id);
  if (z) { zoneMove(z, x, y); return; }
  // Slide a finger across the D-pad or the face buttons, like on a real pad
  const btn = gpPresses.get(id);
  if (!btn || !(btn.classList.contains('d') || btn.classList.contains('f'))) return;
  const el = document.elementFromPoint(x, y), next = el && el.closest('#gamepad [data-b]');
  if (next && next !== btn && next.parentElement === btn.parentElement) { btnUp(id); btnDown(id, next); }
}
function inputEnd(id) {
  const z = zoneOf(id);
  if (z) { resetZone(z); gpSend(); }
  btnUp(id);
}

gp.addEventListener('touchstart', e => {
  e.preventDefault(); // no scrolling, zooming or text selection while playing
  // Drop any finger we still think is down but iOS no longer reports (a lost touchend)
  const live = new Set([...e.touches].map(t => t.identifier));
  for (const z of gpZones) if (typeof z.pid === 'number' && !live.has(z.pid)) resetZone(z);
  for (const id of [...gpPresses.keys()]) if (typeof id === 'number' && !live.has(id)) btnUp(id);
  for (const t of e.changedTouches) inputStart(t.identifier, t.target instanceof Element ? t.target : null, t.clientX, t.clientY);
}, { passive: false });
gp.addEventListener('touchmove', e => {
  e.preventDefault();
  for (const t of e.changedTouches) inputMove(t.identifier, t.clientX, t.clientY);
}, { passive: false });
const touchEnd = e => { for (const t of e.changedTouches) inputEnd(t.identifier); };
gp.addEventListener('touchend', touchEnd);
gp.addEventListener('touchcancel', touchEnd);

// Mouse / pen (and touch on browsers without touch events)
const viaPointer = e => e.pointerType !== 'touch' || !('ontouchstart' in window);
gp.addEventListener('pointerdown', e => {
  if (!viaPointer(e)) return;
  e.preventDefault();
  try { gp.setPointerCapture(e.pointerId); } catch (err) {}
  inputStart('p' + e.pointerId, e.target instanceof Element ? e.target : null, e.clientX, e.clientY);
});
gp.addEventListener('pointermove', e => { if (viaPointer(e)) inputMove('p' + e.pointerId, e.clientX, e.clientY); });
gp.addEventListener('pointerup', e => { if (viaPointer(e)) inputEnd('p' + e.pointerId); });
gp.addEventListener('pointercancel', e => { if (viaPointer(e)) inputEnd('p' + e.pointerId); });

// ================= shortcuts: apps and sites, one tap to open =================
// Kept on this phone. An app opens through the Start menu; a site switches to its tab if it's open,
// otherwise opens in the laptop's browser.
const SC_KEY = 'shortcuts';
let shortcuts = []; try { shortcuts = JSON.parse(store.get(SC_KEY) || '[]'); } catch (e) {}
const saveShortcuts = () => store.set(SC_KEY, JSON.stringify(shortcuts.slice(0, 40)));
const SC_COLORS = ['#7A3CFF', '#2F7CF6', '#139C55', '#E0464B', '#D98E04', '#E0569B', '#0E9AA7', '#5C5C66'];
const scColor = s => SC_COLORS[[...s].reduce((a, c) => a + c.charCodeAt(0), 0) % SC_COLORS.length];
const hostOf = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };
function renderShortcuts() {
  const box = $('shortcuts'); box.textContent = '';
  for (const s of shortcuts) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'sc';
    const ic = document.createElement('span'); ic.className = 'sc-ic';
    ic.style.background = scColor(s.name); ic.textContent = s.name.trim().charAt(0).toUpperCase() || '?';
    const n = document.createElement('span'); n.textContent = s.name;
    b.append(ic, n);
    b.title = s.k === 'site' ? s.url : 'Open ' + s.name;
    let held = null, long = false;
    b.addEventListener('pointerdown', () => { long = false; held = setTimeout(() => { long = true; removeShortcut(s); }, 600); });
    for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) b.addEventListener(ev, () => clearTimeout(held));
    b.addEventListener('contextmenu', e => { e.preventDefault(); });
    b.addEventListener('click', () => { if (!long) openShortcut(s, b); });
    box.append(b);
  }
  const add = document.createElement('button'); add.type = 'button'; add.className = 'sc add';
  add.innerHTML = '<span class="sc-ic"><svg class="ic"><use href="#i-plus"/></svg></span><span>Add</span>';
  add.addEventListener('click', openScSheet);
  box.append(add);
}
function removeShortcut(s) {
  if (!confirm(`Remove ${s.name} from your shortcuts?`)) return;
  shortcuts = shortcuts.filter(x => x !== s); saveShortcuts(); renderShortcuts();
}
function addShortcut(s) {
  shortcuts = shortcuts.filter(x => !(x.k === s.k && (s.k === 'app' ? x.id === s.id : x.url === s.url)));
  shortcuts.push(s); saveShortcuts(); renderShortcuts();
  appsNote(`${s.name} added. Tap it to open; hold to remove.`);
}
function appsNote(text) {
  let n = $('scNote');
  if (!n) { n = document.createElement('p'); n.id = 'scNote'; n.className = 'sh-hint sc-note'; $('shortcuts').after(n); }
  n.textContent = text; clearTimeout(appsNote.t); appsNote.t = setTimeout(() => n.remove(), 4000);
}
function openShortcut(s, b) {
  if (!(isDirect() || (relayUp && agentOnline))) { appsNote('Not connected to the laptop right now.'); return; }
  b.classList.remove('busy'); void b.offsetWidth; b.classList.add('busy');
  if (s.k === 'app') { send({ t: 'launch', id: s.id, name: s.name }); appsNote(`Opening ${s.name}…`); return; }
  // A site: its tab, if one is open (same title, or the site's name in the title)
  const word = (hostOf(s.url).split('.').slice(-2, -1)[0] || '').toLowerCase();
  for (const w of appsData || []) for (const t of w.tabs || []) {
    const title = (t.title || '').toLowerCase();
    if (title === (s.title || '').toLowerCase() || (word.length > 2 && title.includes(word))) {
      send({ t: 'tab', win: w.id, i: t.i, title: t.title }); appsNote(`Switching to ${s.name}…`); return;
    }
  }
  send({ t: 'open', url: s.url }); appsNote(`Opening ${s.name}…`);
}
function onLaunched(m) { if (!m.ok) appsNote("That app isn't in the laptop's Start menu any more. Hold it to remove it."); else setTimeout(() => requestApps(true), 1500); }

// The add sheet
const scSheet = $('scSheet');
let startApps = null;
function scList(box, rows, empty) {
  box.textContent = '';
  if (!rows.length) { const p = document.createElement('p'); p.className = 'empty'; p.textContent = empty; box.append(p); return; }
  for (const r of rows) box.append(r);
}
function scRow(title, sub, onPin) {
  const b = document.createElement('button'); b.type = 'button'; b.className = 'lrow';
  const t = document.createElement('span'); t.className = 'row-text';
  const bt = document.createElement('b'); bt.textContent = title;
  const st = document.createElement('small'); st.textContent = sub;
  t.append(bt, st);
  const pin = document.createElement('span'); pin.className = 'sc-pin'; pin.textContent = 'Add';
  b.append(t, pin);
  b.addEventListener('click', onPin);
  return b;
}
function openScSheet() {
  if (!(isDirect() || (relayUp && agentOnline))) { appsNote('Connect to the laptop first.'); return; }
  $('scSearch').value = ''; $('scUrl').value = '';
  // the current tab of each browser window: its address is read from the address bar
  const browsers = (appsData || []).filter(w => w.browser && (w.tabs || []).length);
  scList($('scTabs'), browsers.map(w => {
    const t = w.tabs.find(x => x.active) || w.tabs[0];
    return scRow(t.title, `Current tab in ${w.name || w.exe.replace(/\.exe$/i, '')}`, () => { pendingTab = { w, t }; send({ t: 'taburl', win: w.id }); appsNote('Reading its address…'); });
  }), 'No browser is open on the laptop. Type a website below, or open the page there first.');
  scList($('scApps'), [], 'Loading the laptop\u2019s apps…');
  if (startApps) renderStartApps(startApps); else send({ t: 'sapps' });
  if (scSheet.showModal) scSheet.showModal(); else scSheet.setAttribute('open', '');
}
let pendingTab = null;
function onTabUrl(m) {
  if (!pendingTab || String(m.win) !== String(pendingTab.w.id)) return;
  const { t } = pendingTab; pendingTab = null;
  if (!m.taburl) { appsNote("Couldn't read that tab's address. Type it under A website."); return; }
  const host = hostOf(m.taburl);
  const name = (t.title.split(/ [-|–·] /)[0] || host).trim().slice(0, 24) || host;
  addShortcut({ k: 'site', name, title: t.title, url: m.taburl });
  scSheet.close();
}
function renderStartApps(list) {
  startApps = list;
  if (!scSheet.open) return;
  const q = $('scSearch').value.trim().toLowerCase();
  const rows = list.filter(a => !q || a.name.toLowerCase().includes(q)).slice(0, 120)
    .map(a => scRow(a.name, 'App', () => { addShortcut({ k: 'app', id: a.id, name: a.name.slice(0, 24) }); scSheet.close(); }));
  scList($('scApps'), rows, q ? 'No app with that name.' : 'No apps found.');
}
$('scSearch').addEventListener('input', () => { if (startApps) renderStartApps(startApps); });
$('scSiteForm').addEventListener('submit', e => {
  e.preventDefault();
  let url = $('scUrl').value.trim();
  if (!url) return;
  if (!/^https?:\/\//i.test(url)) url = 'https://' + url;
  const host = hostOf(url);
  if (!host || !host.includes('.')) { appsNote("That doesn't look like a website address."); return; }
  const label = host.split('.').slice(-2, -1)[0] || host;
  addShortcut({ k: 'site', name: label.charAt(0).toUpperCase() + label.slice(1), title: '', url });
  scSheet.close();
});
$('scClose').addEventListener('click', () => scSheet.close());
scSheet.addEventListener('click', e => { if (e.target === scSheet) scSheet.close(); });
renderShortcuts();

// ================= screenshot to phone =================
// A full-resolution picture of the laptop screen, over the bulk lane (like a laptop file).
// Save it, share it, or crop a part first. The screen preview pauses while it comes.
var snapBusy = false; // var: the preview code above can ask before this line has run
let snapBlob = null, snapUrl = null, snapCrop = null, cropping = false;
const snapView = $('snapView');
const snapMeta = text => { $('snapMeta').textContent = text; };
async function takeSnap(all = false) {
  if (!bulkOpen()) {
    if (mode === 'pad') { const l = $('lat'); l.hidden = false; l.textContent = 'Screenshots need the direct link (same Wi-Fi)'; setTimeout(renderLat, 4000); }
    else shareNote('Screenshots need the direct link: be on the same Wi-Fi as the laptop.', 'bad');
    return;
  }
  snapBusy = true;
  for (let i = 0; i < 30 && shotPending; i++) await new Promise(r => setTimeout(r, 50)); // let a preview frame in flight land first
  if (dl && dl.on) { try { bc.send(JSON.stringify({ t: 'gx', id: dl.id })); } catch (e) {} }
  dl = { id: Math.random().toString(36).slice(2, 10), kind: 'snap', name: 'Screenshot', size: 0, got: 0, parts: [], on: false, t0: Date.now() };
  setCropping(false); snapCrop = null; $('snapImg').removeAttribute('src'); $('snapName').textContent = 'Screenshot';
  snapMeta(all ? 'Taking a screenshot of all screens…' : 'Taking the screenshot…');
  $('snapShareBtn').hidden = true; $('snapSave').disabled = $('snapCrop').disabled = true;
  if (snapView.showModal) snapView.showModal(); else snapView.setAttribute('open', '');
  bc.send(JSON.stringify({ t: 'snap', id: dl.id, all }));
}
function showSnap(blob, name) {
  snapBlob = blob;
  if (snapUrl) URL.revokeObjectURL(snapUrl);
  snapUrl = URL.createObjectURL(blob);
  const img = $('snapImg');
  img.onload = () => snapMeta(`${img.naturalWidth} × ${img.naturalHeight} · ${fmtSize(blob.size)}`);
  img.src = snapUrl;
  $('snapName').textContent = name.replace(/\.(png|jpg)$/i, '');
  $('snapSave').disabled = $('snapCrop').disabled = false;
  const f = new File([blob], name, { type: blob.type });
  $('snapShareBtn').hidden = !(navigator.canShare && navigator.canShare({ files: [f] }));
  snapView.dataset.name = name;
}
// Crop: drag over the picture to pick a region; Save then saves only that part
function setCropping(on) {
  cropping = on;
  $('snapStage').classList.toggle('cropping', on);
  $('snapCrop').textContent = on ? (snapCrop ? 'Whole screen' : 'Cancel') : 'Crop';
  if (!on) { snapCrop = null; $('snapSel').hidden = true; }
  if (on) snapMeta('Drag over the part you want to keep');
}
$('snapCrop').addEventListener('click', () => setCropping(!cropping));
(() => {
  const stage = $('snapStage'), sel = $('snapSel');
  let start = null;
  const imgBox = () => { const img = $('snapImg'), r = img.getBoundingClientRect(), s = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
    const w = img.naturalWidth * s, h = img.naturalHeight * s; return { left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, w, h, s }; };
  const clampPt = (e, b) => ({ x: Math.max(b.left, Math.min(b.left + b.w, e.clientX)), y: Math.max(b.top, Math.min(b.top + b.h, e.clientY)) });
  stage.addEventListener('pointerdown', e => { if (!cropping || !$('snapImg').naturalWidth) return; e.preventDefault(); stage.setPointerCapture(e.pointerId); start = clampPt(e, imgBox()); });
  stage.addEventListener('pointermove', e => {
    if (!start) return;
    const b = imgBox(), p = clampPt(e, b), sr = stage.getBoundingClientRect();
    const x = Math.min(start.x, p.x), y = Math.min(start.y, p.y), w = Math.abs(p.x - start.x), h = Math.abs(p.y - start.y);
    Object.assign(sel.style, { left: (x - sr.left) + 'px', top: (y - sr.top) + 'px', width: w + 'px', height: h + 'px' }); sel.hidden = w < 4 || h < 4;
    snapCrop = w >= 8 && h >= 8 ? { x: (x - b.left) / b.s, y: (y - b.top) / b.s, w: w / b.s, h: h / b.s } : null;
    if (snapCrop) snapMeta(`Selected ${Math.round(snapCrop.w)} × ${Math.round(snapCrop.h)}. Save keeps just this part.`);
  });
  const end = () => { start = null; if (cropping) $('snapCrop').textContent = snapCrop ? 'Whole screen' : 'Cancel'; };
  stage.addEventListener('pointerup', end); stage.addEventListener('pointercancel', end);
})();
async function snapFile() {
  const name = snapView.dataset.name || 'Screenshot.png';
  if (!snapCrop) return new File([snapBlob], name, { type: snapBlob.type });
  const img = $('snapImg'), c = document.createElement('canvas');
  c.width = Math.round(snapCrop.w); c.height = Math.round(snapCrop.h);
  c.getContext('2d').drawImage(img, snapCrop.x, snapCrop.y, snapCrop.w, snapCrop.h, 0, 0, c.width, c.height);
  const blob = await new Promise(r => c.toBlob(r, 'image/png'));
  return new File([blob], name.replace(/\.(png|jpg)$/i, ' (part).png'), { type: 'image/png' });
}
const isIOSDevice = () => /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
$('snapSave').addEventListener('click', async () => {
  if (!snapBlob) return;
  const f = await snapFile();
  if (isIOSDevice() && navigator.canShare && navigator.canShare({ files: [f] })) { // iPhone: the share sheet's Save Image puts it in Photos
    try { await navigator.share({ files: [f] }); } catch (e) {}
    return;
  }
  const a = document.createElement('a'); a.href = URL.createObjectURL(f); a.download = f.name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  snapMeta('Saved to Downloads.');
});
$('snapShareBtn').addEventListener('click', async () => { if (snapBlob) { try { await navigator.share({ files: [await snapFile()] }); } catch (e) {} } });
$('snapClose').addEventListener('click', () => snapView.close());
snapView.addEventListener('close', () => {
  if (dl && dl.kind === 'snap' && dl.on) { try { bc.send(JSON.stringify({ t: 'gx', id: dl.id })); } catch (e) {} dl.on = false; }
  snapBusy = false; setCropping(false); requestShot();
});
$('snapBtn').addEventListener('click', e => { e.stopPropagation(); takeSnap(false); });
$('snapShare1').addEventListener('click', () => takeSnap(false));
$('snapShareAll').addEventListener('click', () => takeSnap(true));

// ================= Find my laptop =================
let findOn = false, findTimer = null;
function setFind(on, fromLaptop = false) {
  findOn = on;
  $('findPill').textContent = on ? 'Stop' : 'Play';
  $('findSub').textContent = on ? 'Playing on the laptop. Tap to stop (it stops by itself after a minute).' : "Plays a loud sound, even when it's muted";
  $('findBtn').classList.toggle('on', on);
  clearTimeout(findTimer);
  if (on) findTimer = setTimeout(() => setFind(false), 61000);
}
$('findBtn').addEventListener('click', () => {
  if (!(isDirect() || (relayUp && agentOnline))) { $('findSub').textContent = 'Not connected to the laptop right now. It has to be on and online.'; return; }
  send({ t: 'find', on: !findOn });
  setFind(!findOn);
});

// ================= laptop files: browse, and send one to this phone =================
const FILE_ROOTS = [['downloads', 'Downloads'], ['desktop', 'Desktop'], ['documents', 'Documents'], ['pictures', 'Pictures'], ['videos', 'Videos']];
let fRoot = store.get('filesRoot') || 'downloads', fPath = '', fTimer = null, dl = null;
const filesSheet = $('filesSheet');
function filesNote(text) { const l = $('filesList'); l.textContent = ''; const p = document.createElement('p'); p.className = 'empty'; p.textContent = text; l.append(p); }
function openFiles() {
  const box = $('filesRoots'); box.textContent = '';
  for (const [id, name] of FILE_ROOTS) {
    const b = document.createElement('button'); b.className = 'chip'; b.type = 'button'; b.textContent = name; b.dataset.root = id;
    b.addEventListener('click', () => { fRoot = id; fPath = ''; store.set('filesRoot', id); listFiles(); });
    box.append(b);
  }
  listFiles();
  if (filesSheet.showModal) filesSheet.showModal(); else filesSheet.setAttribute('open', '');
}
function listFiles() {
  $$('#filesRoots .chip').forEach(c => c.setAttribute('aria-pressed', c.dataset.root === fRoot));
  $('filesUp').hidden = !fPath;
  if (!(isDirect() || (relayUp && agentOnline))) { filesNote('Connect to the laptop first.'); return; }
  filesNote('Opening…');
  send({ t: 'ls', root: fRoot, path: fPath });
  clearTimeout(fTimer);
  fTimer = setTimeout(() => { if ($('filesList').querySelector('.empty')) filesNote("The laptop didn't answer. If this keeps happening, run install.bat on it again (older laptop app)."); }, 8000);
}
const fileDate = ms => { const d = new Date(ms), now = new Date();
  return d.toDateString() === now.toDateString() ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleDateString([], { day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' }); };
function renderFiles(o) {
  if (o.root !== fRoot || (o.path || '') !== fPath) { if (!o.err) { fRoot = o.root; fPath = o.path || ''; } }
  clearTimeout(fTimer);
  const name = (FILE_ROOTS.find(r => r[0] === fRoot) || [, 'Laptop files'])[1];
  $('filesTitle').textContent = fPath ? fPath.split('/').pop() : name;
  $('filesPath').textContent = name + (fPath ? ' \u203a ' + fPath.split('/').join(' \u203a ') : '');
  $('filesUp').hidden = !fPath;
  if (o.err) { filesNote(o.err); return; }
  const list = $('filesList'); list.textContent = '';
  if (!o.items.length) { filesNote('This folder is empty.'); return; }
  for (const it of o.items) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'lrow' + (it.d ? ' dir' : '');
    b.innerHTML = `<svg class="ic"><use href="#i-${it.d ? 'folder' : 'file'}"/></svg>`;
    const t = document.createElement('span'); t.className = 'row-text';
    const n = document.createElement('b'); n.textContent = it.n;
    const s = document.createElement('small'); s.textContent = it.d ? fileDate(it.m) : `${fmtSize(it.s)} · ${fileDate(it.m)}`;
    t.append(n, s); b.append(t);
    const rel = fPath ? fPath + '/' + it.n : it.n;
    b.addEventListener('click', () => { if (it.d) { fPath = rel; listFiles(); } else getFile(rel, it); });
    list.append(b);
  }
  if (o.more) { const p = document.createElement('p'); p.className = 'empty'; p.textContent = `And ${o.more} more not shown here.`; list.append(p); }
}
$('filesOpen').addEventListener('click', openFiles);
$('filesClose').addEventListener('click', () => filesSheet.close());
$('filesUp').addEventListener('click', () => { fPath = fPath.split('/').slice(0, -1).join('/'); listFiles(); });
filesSheet.addEventListener('click', e => { if (e.target === filesSheet) filesSheet.close(); });

// One file at a time, over the bulk lane (the direct link): pieces collect here, then it's saved
const MIME = { jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', gif: 'image/gif', webp: 'image/webp', heic: 'image/heic', pdf: 'application/pdf',
  mp4: 'video/mp4', mov: 'video/quicktime', mp3: 'audio/mpeg', m4a: 'audio/mp4', txt: 'text/plain', zip: 'application/zip',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' };
const mimeOf = name => MIME[(/\.([a-z0-9]+)$/i.exec(name) || [])[1]?.toLowerCase()] || 'application/octet-stream';
function getFile(rel, it) {
  if (!bulkOpen()) { showDl(it.n, 'Sending files to this phone needs the direct link: be on the same Wi-Fi as the laptop.', 0); return; }
  if (dl && dl.on) { try { bc.send(JSON.stringify({ t: 'gx', id: dl.id })); } catch (e) {} }
  if (dl && dl.url) URL.revokeObjectURL(dl.url);
  dl = { id: Math.random().toString(36).slice(2, 10), name: it.n, size: it.s, got: 0, parts: [], on: false, t0: Date.now() };
  showDl(it.n, 'Asking the laptop…', 0);
  bc.send(JSON.stringify({ t: 'get', id: dl.id, root: fRoot, path: rel }));
}
function showDl(name, note, pct, actions) {
  $('filesDl').hidden = false;
  $('dlName').textContent = name;
  $('dlNote').textContent = note;
  $('dlBar').style.width = pct + '%';
  $('dlCancel').hidden = !(dl && !dl.done);
  const a = $('dlActions'); a.textContent = '';
  for (const el of actions || []) a.append(el);
}
function onDlMsg(m) {
  if (!dl || m.id !== dl.id) return;
  if (m.t === 'gs') { dl.on = true; dl.size = m.size; dl.name = m.name; if (dl.kind === 'snap') snapMeta('Receiving…'); else showDl(dl.name, `0 of ${fmtSize(dl.size)}`, 0); }
  else if (m.t === 'gerr') dlFail(m.err || "Couldn't get that file.");
  else if (m.t === 'ge') dlDone();
}
function onDlChunk(buf) {
  dl.parts.push(buf); dl.got += buf.byteLength;
  const now = Date.now();
  if (!dl.tick || now - dl.tick > 250) {
    dl.tick = now;
    const secs = (now - dl.t0) / 1000, speed = secs > 0.5 ? dl.got / secs : 0;
    if (dl.kind === 'snap') { snapMeta(`Receiving… ${Math.round(dl.got / dl.size * 100)}%`); return; }
    showDl(dl.name, `${fmtSize(dl.got)} of ${fmtSize(dl.size)}${speed ? ` · ${fmtSize(speed)}/s` : ''}`, dl.size ? dl.got / dl.size * 100 : 0);
  }
}
function dlFail(text) { if (!dl) return; dl.on = false; dl.done = true; dl.parts = []; if (dl.kind === 'snap') { snapBusy = false; snapMeta(text); return; } showDl(dl.name, text, 0); }
function dlDone() {
  const type = mimeOf(dl.name);
  const blob = new Blob(dl.parts, { type });
  if (dl.kind === 'snap') { dl.parts = []; dl.on = false; dl.done = true; snapBusy = false; showSnap(blob, dl.name); requestShot(); return; }
  dl.parts = []; dl.on = false; dl.done = true;
  const file = new File([blob], dl.name, { type });
  dl.url = URL.createObjectURL(blob);
  const isIOS = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const acts = [];
  const save = document.createElement('a'); save.className = 'btn'; save.href = dl.url; save.download = dl.name; save.textContent = isIOS ? 'Open' : 'Save';
  if (isIOS) { save.removeAttribute('download'); save.target = '_blank'; save.rel = 'noopener'; }
  acts.push(save);
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    const sh = document.createElement('button'); sh.type = 'button'; sh.className = 'btn quiet'; sh.textContent = isIOS ? 'Save to Photos / Files' : 'Share…';
    sh.addEventListener('click', () => navigator.share({ files: [file] }).catch(() => {}));
    isIOS ? acts.unshift(sh) : acts.push(sh);
  }
  showDl(dl.name, `${fmtSize(blob.size)} · on this phone now`, 100, acts);
  localNotify('File from the laptop', `${dl.name} is on this phone.`, 'fromLaptop');
  if (!isIOS && !/Android/.test(navigator.userAgent)) save.click(); // laptops: straight to Downloads
}
$('dlCancel').addEventListener('click', () => {
  if (dl && dl.on) { try { bc.send(JSON.stringify({ t: 'gx', id: dl.id })); } catch (e) {} }
  if (dl) { dl.on = false; dl.done = true; dl.parts = []; }
  $('filesDl').hidden = true;
});

// ================= scan a document with the camera =================
// The page's corners are found automatically (the biggest bright shape in the photo), you can
// drag them, and the page is straightened (a perspective warp) and cleaned up before it's sent.
let sv = null;
$('scanInput').addEventListener('change', async e => {
  const f = e.target.files && e.target.files[0];
  e.target.value = '';
  if (f) openScan(f).catch(() => shareNote("Couldn't open that photo.", 'bad'));
});
async function openScan(file) {
  let bmp;
  try { bmp = await createImageBitmap(file, { imageOrientation: 'from-image' }); } catch (e) { bmp = await createImageBitmap(file); }
  const s = Math.min(1, 2600 / Math.max(bmp.width, bmp.height));
  const w = Math.round(bmp.width * s), h = Math.round(bmp.height * s);
  const work = document.createElement('canvas'); work.width = w; work.height = h;
  work.getContext('2d').drawImage(bmp, 0, 0, w, h);
  sv = { work, w, h, pts: findCorners(work), view: null };
  $('svPreview').hidden = true; $('svStage').hidden = false; $('svLook').textContent = 'Preview';
  const d = $('scanView'); if (d.showModal) d.showModal(); else d.setAttribute('open', '');
  requestAnimationFrame(drawScan);
}
function findCorners(work) {
  const S = 360 / Math.max(work.width, work.height);
  const W = Math.max(8, Math.round(work.width * S)), H = Math.max(8, Math.round(work.height * S));
  const c = document.createElement('canvas'); c.width = W; c.height = H;
  const g = c.getContext('2d', { willReadFrequently: true }); g.filter = 'blur(1.5px)'; g.drawImage(work, 0, 0, W, H);
  const px = g.getImageData(0, 0, W, H).data, N = W * H, gray = new Uint8Array(N), hist = new Array(256).fill(0);
  for (let i = 0; i < N; i++) { const v = (px[i * 4] * 77 + px[i * 4 + 1] * 150 + px[i * 4 + 2] * 29) >> 8; gray[i] = v; hist[v]++; }
  // Otsu: the threshold that best splits dark from light
  let sum = 0; for (let i = 0; i < 256; i++) sum += i * hist[i];
  let sB = 0, wB = 0, best = 0, th = 128;
  for (let i = 0; i < 256; i++) { wB += hist[i]; if (!wB) continue; const wF = N - wB; if (!wF) break; sB += i * hist[i];
    const mB = sB / wB, mF = (sum - sB) / wF, v = wB * wF * (mB - mF) ** 2; if (v > best) { best = v; th = i; } }
  // the biggest connected bright area
  const lab = new Int32Array(N).fill(-1), q = new Int32Array(N);
  let bestId = -1, bestN = 0, id = 0;
  for (let i = 0; i < N; i++) {
    if (lab[i] !== -1 || gray[i] <= th) continue;
    let head = 0, tail = 0, n = 0; q[tail++] = i; lab[i] = id;
    while (head < tail) { const p = q[head++]; n++; const x = p % W, y = (p - x) / W;
      if (x > 0 && lab[p - 1] === -1 && gray[p - 1] > th) { lab[p - 1] = id; q[tail++] = p - 1; }
      if (x < W - 1 && lab[p + 1] === -1 && gray[p + 1] > th) { lab[p + 1] = id; q[tail++] = p + 1; }
      if (y > 0 && lab[p - W] === -1 && gray[p - W] > th) { lab[p - W] = id; q[tail++] = p - W; }
      if (y < H - 1 && lab[p + W] === -1 && gray[p + W] > th) { lab[p + W] = id; q[tail++] = p + W; } }
    if (n > bestN) { bestN = n; bestId = id; } id++;
  }
  const inset = () => { const mx = work.width * 0.08, my = work.height * 0.08; return [{ x: mx, y: my }, { x: work.width - mx, y: my }, { x: work.width - mx, y: work.height - my }, { x: mx, y: work.height - my }]; };
  if (bestId < 0 || bestN < N * 0.12 || bestN > N * 0.97) return inset();
  let tl = [1e9], tr = [-1e9], br = [-1e9], bl = [1e9];
  for (let i = 0; i < N; i++) { if (lab[i] !== bestId) continue; const x = i % W, y = (i - x) / W;
    if (x + y < tl[0]) tl = [x + y, x, y]; if (x - y > tr[0]) tr = [x - y, x, y];
    if (x + y > br[0]) br = [x + y, x, y]; if (x - y < bl[0]) bl = [x - y, x, y]; }
  return [tl, tr, br, bl].map(p => ({ x: (p[1] + 0.5) / S, y: (p[2] + 0.5) / S }));
}
function drawScan() {
  if (!sv) return;
  const stage = $('svStage'), cv = $('svCanvas');
  const r = stage.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
  const s = Math.min(r.width / sv.w, r.height / sv.h), ox = (r.width - sv.w * s) / 2, oy = (r.height - sv.h * s) / 2;
  sv.view = { s, ox, oy };
  const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, r.width, r.height);
  g.drawImage(sv.work, ox, oy, sv.w * s, sv.h * s);
  const P = sv.pts.map(p => [ox + p.x * s, oy + p.y * s]);
  g.fillStyle = 'rgba(0,0,0,.45)'; g.beginPath(); g.rect(0, 0, r.width, r.height);
  g.moveTo(...P[0]); for (const p of [P[3], P[2], P[1]]) g.lineTo(...p); g.closePath(); g.fill('evenodd');
  g.strokeStyle = '#A472FF'; g.lineWidth = 3; g.beginPath(); g.moveTo(...P[0]); for (const p of P.slice(1)) g.lineTo(...p); g.closePath(); g.stroke();
  $$('.sv-h').forEach((h, i) => { h.style.left = P[i][0] + 'px'; h.style.top = P[i][1] + 'px'; });
}
window.addEventListener('resize', () => { if ($('scanView').open) drawScan(); });
$$('.sv-h').forEach(h => {
  const i = +h.dataset.i;
  h.addEventListener('pointerdown', e => { e.preventDefault(); h.setPointerCapture(e.pointerId); h.dragging = true; });
  h.addEventListener('pointermove', e => {
    if (!h.dragging || !sv || !sv.view) return;
    const r = $('svStage').getBoundingClientRect(), v = sv.view;
    sv.pts[i] = { x: Math.max(0, Math.min(sv.w, (e.clientX - r.left - v.ox) / v.s)), y: Math.max(0, Math.min(sv.h, (e.clientY - r.top - v.oy) / v.s)) };
    drawScan();
  });
  const up = () => { h.dragging = false; };
  h.addEventListener('pointerup', up); h.addEventListener('pointercancel', up);
});
// Straighten: the homography that maps the output rectangle onto the 4 corners, sampled bilinearly
function homography(src, W, H) {
  const dst = [[0, 0], [W, 0], [W, H], [0, H]], A = [], b = [];
  for (let k = 0; k < 4; k++) { const [x, y] = dst[k], { x: u, y: v } = src[k];
    A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.push(u);
    A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); b.push(v); }
  for (let c = 0; c < 8; c++) { // Gaussian elimination
    let p = c; for (let r = c + 1; r < 8; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
    [A[c], A[p]] = [A[p], A[c]]; [b[c], b[p]] = [b[p], b[c]];
    for (let r = 0; r < 8; r++) { if (r === c) continue; const f = A[r][c] / A[c][c]; for (let k = c; k < 8; k++) A[r][k] -= f * A[c][k]; b[r] -= f * b[c]; } }
  return b.map((v, i) => v / A[i][i]);
}
function straighten(bw) {
  const [tl, tr, br, bl] = sv.pts, d = (a, c) => Math.hypot(a.x - c.x, a.y - c.y);
  let W = Math.max(d(tl, tr), d(bl, br)), H = Math.max(d(tl, bl), d(tr, br));
  const k = Math.min(1, 2400 / Math.max(W, H)); W = Math.max(16, Math.round(W * k)); H = Math.max(16, Math.round(H * k));
  const h = homography(sv.pts, W, H);
  const src = sv.work.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, sv.w, sv.h).data, sw = sv.w, sh = sv.h;
  const out = new ImageData(W, H), o = out.data;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const z = h[6] * x + h[7] * y + 1, u = (h[0] * x + h[1] * y + h[2]) / z, v = (h[3] * x + h[4] * y + h[5]) / z;
    const x0 = Math.max(0, Math.min(sw - 2, Math.floor(u))), y0 = Math.max(0, Math.min(sh - 2, Math.floor(v))), fx = Math.min(1, Math.max(0, u - x0)), fy = Math.min(1, Math.max(0, v - y0));
    const i00 = (y0 * sw + x0) * 4, i10 = i00 + 4, i01 = i00 + sw * 4, i11 = i01 + 4, j = (y * W + x) * 4;
    for (let c = 0; c < 3; c++) o[j + c] = (src[i00 + c] * (1 - fx) + src[i10 + c] * fx) * (1 - fy) + (src[i01 + c] * (1 - fx) + src[i11 + c] * fx) * fy;
    o[j + 3] = 255;
  }
  // Clean up: paper to white, ink to black (levels from the page's own brightness)
  // levels per channel too, so a cream or bluish page (lamp light, shadow) turns white, not tinted
  const n = W * H, hists = [0, 1, 2, 3].map(() => new Array(256).fill(0));
  for (let i = 0; i < n; i++) { const j = i * 4; hists[0][o[j]]++; hists[1][o[j + 1]]++; hists[2][o[j + 2]]++; hists[3][(o[j] * 77 + o[j + 1] * 150 + o[j + 2] * 29) >> 8]++; }
  const pct = (h, p) => { let a = 0; for (let i = 0; i < 256; i++) { a += h[i]; if (a >= n * p) return i; } return 255; };
  const lv = hists.map(h => { const lo = pct(h, 0.02), hi = Math.max(lo + 30, pct(h, 0.88)); return [lo, 255 / (hi - lo)]; });
  for (let i = 0; i < n; i++) {
    const j = i * 4;
    if (bw) { const gv = (o[j] * 77 + o[j + 1] * 150 + o[j + 2] * 29) >> 8; let t = (gv - lv[3][0]) * lv[3][1] / 255; t = t < 0 ? 0 : t > 1 ? 1 : t; t = t * t * (3 - 2 * t); o[j] = o[j + 1] = o[j + 2] = t * 255; }
    else for (let c = 0; c < 3; c++) o[j + c] = Math.max(0, Math.min(255, (o[j + c] - lv[c][0]) * lv[c][1]));
  }
  const c = document.createElement('canvas'); c.width = W; c.height = H; c.getContext('2d').putImageData(out, 0, 0);
  return c;
}
let svOutUrl = null;
$('svLook').addEventListener('click', () => {
  if (!sv) return;
  if (!$('svPreview').hidden) { $('svPreview').hidden = true; $('svStage').hidden = false; $('svLook').textContent = 'Preview'; requestAnimationFrame(drawScan); return; }
  straighten($('svBw').checked).toBlob(b => { if (svOutUrl) URL.revokeObjectURL(svOutUrl); svOutUrl = URL.createObjectURL(b); $('svOut').src = svOutUrl; }, 'image/jpeg', 0.9);
  $('svPreview').hidden = false; $('svStage').hidden = true; $('svLook').textContent = 'Corners';
});
$('svBw').addEventListener('change', () => { if (!$('svPreview').hidden) { $('svPreview').hidden = true; $('svLook').click(); } });
$('svSend').addEventListener('click', () => {
  if (!sv) return;
  if (!bulkOpen()) { shareNote('Sending to the laptop needs the direct link: be on the same Wi-Fi as the laptop.', 'bad'); }
  const canvas = straighten($('svBw').checked);
  canvas.toBlob(b => {
    const d = new Date(), p = n => String(n).padStart(2, '0');
    const name = `Scan ${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}.${p(d.getMinutes())}.${p(d.getSeconds())}.jpg`;
    queueFile(new File([b], name, { type: 'image/jpeg' }));
    closeScan();
    setMode('share', 0);
  }, 'image/jpeg', 0.9);
});
function closeScan() { const d = $('scanView'); if (d.open) d.close(); sv = null; if (svOutUrl) { URL.revokeObjectURL(svOutUrl); svOutUrl = null; } }
$('svClose').addEventListener('click', closeScan);
$('svRetake').addEventListener('click', () => { closeScan(); $('scanInput').click(); });

// ================= touchpad =================
const pad = $('pad'), glow = $('glow');
const pointers = new Map();
let accX = 0, accY = 0, accS = 0, timer = null;
let last = null, startT = 0, moved = 0, maxPts = 0;

function centroid() {
  let x = 0, y = 0;
  for (const p of pointers.values()) { x += p.x; y += p.y; }
  return { x: x / pointers.size, y: y / pointers.size };
}
function sendLane() {
  if (fc.bufferedAmount > 16384) return; // never queue up stale movement
  try { fc.send(JSON.stringify({ t: 'M', k: lane.k, n: lane.n, x: lane.x, y: lane.y, s: lane.s })); } catch (e) {}
}
function flush() {
  timer = null; // a frame still scheduled will just find nothing left to send
  const mx = Math.trunc(accX), my = Math.trunc(accY);
  if (isFast()) {
    const si = Math.trunc(accS * 100); // scroll in hundredths of a notch
    if (mx || my || si) {
      accX -= mx; accY -= my; accS -= si / 100;
      lane.x += mx; lane.y += my; lane.s += si; lane.n++;
      sendLane();
    }
    return;
  }
  if (mx || my) { send({ t: 'm', x: mx, y: my }); accX -= mx; accY -= my; }
  if (Math.abs(accS) >= 0.05) { send({ t: 's', y: +accS.toFixed(2) }); accS = 0; }
}
// Clicks and keys carry the latest totals, so they never land before a lost movement.
const synced = o => (isFast() && lane.n ? Object.assign(o, { mv: [lane.k, lane.n, lane.x, lane.y, lane.s] }) : o);
// Direct link: send every animation frame. Relay: ~30/s.
function schedule() {
  keepAwake();
  // Direct link: send on every touch event (60 or 120 a second, whatever the screen
  // runs at) instead of waiting for the next frame, which could add up to a frame of delay.
  if (isFast()) { flush(); return; }
  if (timer) return;
  timer = isDirect() ? requestAnimationFrame(flush) : setTimeout(flush, 33);
}
// While a finger is on the pad (and briefly after), repeat the latest totals every
// 40 ms. That keeps both Wi-Fi radios from dozing between movements and recovers a
// lost final update within 40 ms.
let awakeUntil = 0, awakeTimer = null;
function keepAwake() {
  awakeUntil = performance.now() + 400;
  if (awakeTimer || !isFast()) return;
  awakeTimer = setInterval(() => {
    const busy = pointers.size > 0 || stripY != null;
    if (!isFast() || (!busy && performance.now() > awakeUntil)) { clearInterval(awakeTimer); awakeTimer = null; return; }
    if (busy) awakeUntil = performance.now() + 400;
    sendLane();
  }, 40);
}
// Speed curve from real finger speed (px per ms): slow = precise, fast flick = far.
let vel = 0, lastT = 0;
function gain(v) {
  const t = Math.min(1, Math.max(0, (v - 0.08) / 1.4));
  return parseFloat(sens.value) * (1 + parseFloat(boost.value) * t * t * (3 - 2 * t));
}
const scrollBy = dy => { accS += dy * 0.06 * parseFloat(scrollSpeed.value) * (natural.checked ? 1 : -1); schedule(); };
function moveGlow(e) {
  const r = pad.getBoundingClientRect();
  glow.style.left = (e.clientX - r.left) + 'px'; glow.style.top = (e.clientY - r.top) + 'px';
}

pad.addEventListener('pointerdown', e => {
  e.preventDefault();
  pad.setPointerCapture(e.pointerId);
  if (pointers.size === 0) { startT = performance.now(); moved = 0; maxPts = 0; tapStart = { x: e.clientX, y: e.clientY }; }
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  maxPts = Math.max(maxPts, pointers.size);
  last = centroid();
  lastT = e.timeStamp; vel = 0;
  moveGlow(e);
  pad.classList.add('active', 'used');
  keepAwake();
});
pad.addEventListener('pointermove', e => {
  if (!pointers.has(e.pointerId)) return;
  e.preventDefault();
  moveGlow(e);
  if (pointers.size === 1) {
    // Use every touch sample since the last event, not just the latest one
    const samples = (e.getCoalescedEvents && e.getCoalescedEvents().length) ? e.getCoalescedEvents() : [e];
    for (const s of samples) {
      const dx = s.clientX - last.x, dy = s.clientY - last.y;
      const dt = Math.max(1, s.timeStamp - lastT);
      last = { x: s.clientX, y: s.clientY }; lastT = s.timeStamp;
      if (!dx && !dy) continue;
      moved += Math.abs(dx) + Math.abs(dy);
      vel = vel * 0.5 + (Math.hypot(dx, dy) / dt) * 0.5;
      const f = gain(vel);
      accX += dx * f; accY += dy * f;
    }
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    last = { x: e.clientX, y: e.clientY };
    schedule();
    return;
  }
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  const c = centroid();
  const dy = c.y - last.y;
  moved += Math.abs(c.x - last.x) + Math.abs(dy);
  last = c; lastT = e.timeStamp;
  scrollBy(dy);
});
// Tap where you see: with the screen preview on, a tap on the picture puts the cursor on
// that spot, and a second quick tap clicks there.
let tapStart = null, lastPointTap = 0;
function previewPoint(cx, cy) {
  const img = $('padShot');
  if (!previewOn || !img.naturalWidth) return null;
  const r = img.getBoundingClientRect(); // the picture is letterboxed inside the pad
  const s = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
  const w = img.naturalWidth * s, h = img.naturalHeight * s;
  const fx = (cx - r.left - (r.width - w) / 2) / w, fy = (cy - r.top - (r.height - h) / 2) / h;
  return fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1 ? { fx, fy } : null;
}
function pointerEnd(e) {
  if (!pointers.delete(e.pointerId)) return;
  if (pointers.size === 0) {
    pad.classList.remove('active');
    if (performance.now() - startT < 250 && moved < 12) {
      flush();
      const p = maxPts < 2 && tapStart && bulkOpen() ? previewPoint(tapStart.x, tapStart.y) : null;
      if (p) {
        const now = performance.now(), dbl = now - lastPointTap < 400;
        lastPointTap = dbl ? 0 : now;
        bc.send(JSON.stringify({ t: 'point', x: p.fx, y: p.fy, click: dbl }));
        return;
      }
      send(synced({ t: 'c', b: maxPts >= 2 ? 'r' : 'l' }));
    }
  } else { last = centroid(); lastT = e.timeStamp; } // no jump when one finger lifts
}
pad.addEventListener('pointerup', pointerEnd);
pad.addEventListener('pointercancel', pointerEnd);
pad.addEventListener('wheel', e => { e.preventDefault(); accS -= e.deltaY / 100; schedule(); }, { passive: false });
pad.addEventListener('contextmenu', e => { e.preventDefault(); flush(); send(synced({ t: 'c', b: 'r' })); });

// Scroll strip: one finger, smooth scrolling
const strip = $('strip');
let stripY = null;
strip.addEventListener('pointerdown', e => { e.preventDefault(); strip.setPointerCapture(e.pointerId); stripY = e.clientY; strip.classList.add('active'); });
strip.addEventListener('pointermove', e => { if (stripY == null) return; e.preventDefault(); scrollBy((e.clientY - stripY) * 1.6); stripY = e.clientY; });
const stripEnd = () => { stripY = null; strip.classList.remove('active'); };
strip.addEventListener('pointerup', stripEnd);
strip.addEventListener('pointercancel', stripEnd);

// Mouse buttons (hold Left click while moving on the pad to drag)
const lbtn = $('lbtn');
let lHeld = false, lDownAt = 0;
lbtn.addEventListener('pointerdown', e => { e.preventDefault(); lbtn.setPointerCapture(e.pointerId); lHeld = true; lDownAt = Date.now(); lbtn.classList.add('down'); flush(); send(synced({ t: 'd' })); });
const lUp = () => { if (!lHeld) return; lHeld = false; lbtn.classList.remove('down'); flush(); send(synced({ t: 'u' })); };
lbtn.addEventListener('pointerup', lUp);
lbtn.addEventListener('pointercancel', lUp);
$('rbtn').addEventListener('click', () => { flush(); send(synced({ t: 'c', b: 'r' })); });

// ================= keys (tap, or hold to repeat where it makes sense) =================
$$('[data-k]').forEach(b => {
  if (b.hasAttribute('data-repeat')) {
    let t1 = null, t2 = null;
    const stop = () => { clearTimeout(t1); clearInterval(t2); t1 = t2 = null; b.classList.remove('down'); };
    b.addEventListener('pointerdown', e => {
      e.preventDefault();
      b.classList.add('down');
      send({ t: 'k', k: b.dataset.k });
      t1 = setTimeout(() => { t2 = setInterval(() => send({ t: 'k', k: b.dataset.k }), 110); }, 420);
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach(ev => b.addEventListener(ev, stop));
    b.addEventListener('click', e => { if (e.detail === 0) send({ t: 'k', k: b.dataset.k }); }); // keyboard activation
  } else {
    b.addEventListener('click', () => { if (Date.now() - suppressClick < 400) return; send({ t: 'k', k: b.dataset.k }); });
  }
});

// ================= typing (paused feature: unchanged behaviour) =================
let txtTimer = null, txtId = null;
function note(text, cls) { const n = $('txtNote'); n.textContent = text; n.className = 'msg' + (cls ? ' ' + cls : ''); }
function sendText() {
  const v = $('txt').value;
  if (!v) return;
  if (!isDirect() && (!relayUp || agentOnline === false)) { note('Not sent. The laptop is offline.', 'bad'); return; }
  if (laptopLocked) { note('Not sent. The laptop is locked.', 'bad'); return; }
  txtId = Math.random().toString(36).slice(2, 8);
  send({ t: 'txt', v, id: txtId });
  $('txt').value = '';
  note('Sending…');
  clearTimeout(txtTimer);
  txtTimer = setTimeout(() => note('The laptop did not confirm. Check that it is awake.', 'bad'), 4000);
}
onTyped = (id, win) => {
  if (id !== txtId) return;
  clearTimeout(txtTimer);
  note(win ? `Typed into ${win}` : 'Typed on the laptop', 'ok');
};
$('txtForm').addEventListener('submit', e => { e.preventDefault(); sendText(); });
document.addEventListener('gesturestart', e => e.preventDefault());
// ================= notifications on this device =================
// Shown when something you sent is done on the laptop ("Copied to the laptop", "3 photos saved").
// Uses the app's service worker where there is one (needed on phones), else a plain notification.
const notifyHere = $('notifyHere');
const canNotify = 'Notification' in window;
notifyHere.checked = canNotify && store.get('notifyHere') === '1' && Notification.permission === 'granted';
if (!canNotify) {
  notifyHere.disabled = true;
  $('notifyHereSub').textContent = isIOS
    ? 'On iPhone, add this app to the Home Screen (Share → Add to Home Screen) and open it from there to get notifications.'
    : "This browser can't show notifications.";
}
notifyHere.addEventListener('change', async () => {
  if (notifyHere.checked) {
    const p = await Notification.requestPermission().catch(() => 'denied');
    if (p !== 'granted') {
      notifyHere.checked = false;
      $('notifyHereSub').textContent = 'Notifications are blocked for this site. Allow them in the browser or phone settings.';
    } else localNotify('Notifications are on', "You'll see things like \u201cCopied to the laptop\u201d here.", 'test');
  }
  store.set('notifyHere', notifyHere.checked ? '1' : '0');
});
$('notifyLaptop').checked = store.get('notifyLaptop') !== '0';
$('notifyLaptop').addEventListener('change', () => { store.set('notifyLaptop', $('notifyLaptop').checked ? '1' : '0'); sendMouseMode(); });
async function localNotify(title, body, tag) {
  if (!notifyHere.checked || !canNotify || Notification.permission !== 'granted') return;
  const opts = { body, tag: 'remote-' + tag, renotify: true, icon: '/icons/icon-192.png', badge: '/icons/favicon-32.png', data: { url: '/' } };
  try {
    const reg = navigator.serviceWorker && await navigator.serviceWorker.getRegistration();
    if (reg) await reg.showNotification(title, opts); else new Notification(title, opts);
  } catch (e) { /* not allowed right now */ }
}

// ================= image on the laptop's clipboard -> this device =================
// "Get laptop clipboard" with a picture there (a screenshot, an image copied in a browser, or an
// image file copied in Explorer): the laptop sends it in pieces, at full quality.
let clipImage = null, clipParts = null;
// The relay can drop pieces: when they stop coming, ask the laptop for just the missing ones
function clipWatchdog() {
  clearTimeout(clipParts && clipParts.timer);
  if (!clipParts) return;
  clipParts.timer = setTimeout(() => {
    if (!clipParts || clipParts.got >= clipParts.n) return;
    if (++clipParts.rounds > 8) {
      $('clipText').textContent = "Couldn't get the whole image. Tap Get laptop clipboard to try again (on the same Wi-Fi it's faster).";
      clipParts = null; return;
    }
    const missing = [];
    for (let i = 0; i < clipParts.n && missing.length < 400; i++) if (!clipParts.parts[i]) missing.push(i);
    send({ t: 'getclipimg', id: clipParts.id, parts: missing });
    clipWatchdog();
  }, 3000);
}
function onClipImagePart(m) {
  if (!clipParts || clipParts.id !== m.clipImgPart) {
    if (clipParts) clearTimeout(clipParts.timer);
    clipParts = { id: m.clipImgPart, n: m.n, got: 0, parts: new Array(m.n), name: m.name, type: m.type, rounds: 0, timer: null };
  }
  clipWatchdog();
  if (clipParts.parts[m.i]) return;
  clipParts.parts[m.i] = Uint8Array.from(atob(m.data), c => c.charCodeAt(0));
  clipParts.got++;
  $('clipText').textContent = `Getting the image from the laptop… ${Math.round(100 * clipParts.got / clipParts.n)}%`;
  if (clipParts.got < clipParts.n) return;
  clearTimeout(clipParts.timer);
  const blob = new Blob(clipParts.parts, { type: clipParts.type || 'image/png' });
  clipImage = new File([blob], clipParts.name || 'Laptop clipboard.png', { type: blob.type });
  clipParts = null;
  const img = $('clipImg');
  if (img.src) URL.revokeObjectURL(img.src);
  img.src = URL.createObjectURL(clipImage);
  img.hidden = false;
  $('clipText').textContent = `${clipImage.name} · ${fmtSize(clipImage.size)}`;
  $('clipCopy').hidden = false; $('clipSave').hidden = false;
}
// Phones only accept PNG on the clipboard, so other formats are converted for copying (Save keeps the original)
const toPng = async blob => {
  if (blob.type === 'image/png') return blob;
  const bmp = await createImageBitmap(blob);
  const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
  c.getContext('2d').drawImage(bmp, 0, 0);
  return new Promise((res, rej) => c.toBlob(b => b ? res(b) : rej(new Error('convert')), 'image/png'));
};
async function copyImageToPhone() {
  try {
    if (!navigator.clipboard || !window.ClipboardItem) throw new Error('unsupported');
    // The promise keeps Safari's "this came from a tap" permission while the PNG is prepared
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': toPng(clipImage) })]);
    setLabel($('clipCopy'), 'Copied to phone');
  } catch (e) {
    setLabel($('clipCopy'), "Can't copy: tap Save");
  }
  setTimeout(() => setLabel($('clipCopy'), 'Copy to phone'), 2500);
}
$('clipSave').addEventListener('click', async () => {
  if (!clipImage) return;
  try {
    if (navigator.canShare && navigator.canShare({ files: [clipImage] })) { await navigator.share({ files: [clipImage] }); return; }
  } catch (e) { if (e.name === 'AbortError') return; }
  const a = document.createElement('a'); a.href = URL.createObjectURL(clipImage); a.download = clipImage.name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
});

})();
