// =============================================================================
// NULL/SECTOR — chat_main.js (loaded 5th of 5)
// Init + wiring: input events, clock, companion-state polling, system-log +
// vision + LISTEN feeds, the quick-access buttons (VISION/LISTEN/CODE/SKILLS),
// and shard switching. Split out of chat.js (2026-07 cleanup).
//
// ── Load order + namespace map (the old chat.js is now 5 files) ─────────────
//   theme.js        DOM refs (input/send/messages), identity getters
//                   (getAgentName/Kanji/getActiveShard), helpers (nowTime/
//                   escapeHTML/renderText), Amber.applyShardTheme
//   tts_player.js   Amber.createTTSSession (per-reply queue), Amber.speakOnce
//   chat_stream.js  bubbles (appendUserMessage/AgentTyping/AgentMessage/
//                   SystemMessage/fillAgentReply), sendMessage (SSE chat),
//                   showFarewell / checkPendingFarewell
//   task_mode.js    Amber.agentMode flag, Amber.runAgentTask (SSE task feed),
//                   appendConfirmRequest (the confirm gate UI)
//   chat_main.js    THIS FILE — wires it all up; owns shard switching
// Plain <script> tags in index.html, no bundler; files share globals + the
// window.Amber namespace for the explicit cross-file handles.
// =============================================================================
console.log('[Amber chat_main.js] PULSE-v2 loaded ✓');

// -----------------------------------------------------------------------------
// Event wiring
// -----------------------------------------------------------------------------
input.addEventListener('input', () => {
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight, 140) + 'px';
});

send.addEventListener('click', sendMessage);
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

// Tool chip toggle
document.querySelectorAll('.tool-chip').forEach(c => {
  c.addEventListener('click', () => c.classList.toggle('active'));
});

// Session switching
document.querySelectorAll('.session').forEach(s => {
  s.addEventListener('click', () => {
    document.querySelectorAll('.session').forEach(x => x.classList.remove('active'));
    s.classList.add('active');
  });
});

// Live clock in topbar
function updateClock() {
  const t = new Date();
  const hh = String(t.getHours()).padStart(2,'0');
  const mm = String(t.getMinutes()).padStart(2,'0');
  const pill = document.querySelector('[data-clock]');
  if (pill) pill.textContent = `JST ${hh}:${mm}`;
}
updateClock();
setInterval(updateClock, 30000);

// -----------------------------------------------------------------------------
// Companion state polling — refreshes mood bars from the backend
// Comment this out if you don't want polling.
// -----------------------------------------------------------------------------
async function refreshCompanionState() {
  try {
    const res = await fetch('/api/companion/state');
    const s = await res.json();

    // Right sidebar bars
    const setBar = (key) => {
      const row = document.querySelector(`[data-bar="${key}"]`);
      if (!row || s[key] === undefined) return;
      const fill = row.querySelector('.mood-fill');
      const val  = row.querySelector('.mood-val');

      if (key === 'memory') {
        // Raw round count: fill = count/1000, display as "X / 1000"
        if (fill) fill.style.width = `${Math.min(100, s[key] / 10)}%`;
        if (val)  val.textContent  = s[key];
        if (fill) fill.className   = 'mood-fill';
      } else if (key === 'confusion') {
        // Inverse: high = bad
        if (fill) fill.style.width = `${s[key]}%`;
        if (val)  val.textContent  = s[key];
        if (fill) fill.className   = 'mood-fill' +
          (s[key] > 80 ? ' crit' : s[key] > 60 ? ' warn' : '');
      } else {
        // amber, link: normal (low = bad)
        if (fill) fill.style.width = `${s[key]}%`;
        if (val)  val.textContent  = key === 'amber' ? `${s[key]}%` : s[key];
        if (fill) fill.className   = 'mood-fill' +
          (s[key] < 40 ? ' crit' : s[key] < 60 ? ' warn' : '');
      }
    };
    ['amber','memory','confusion','link'].forEach(setBar);

    // Portrait emotion swap — crossfade to new image if emotion changed.
    // URL uses the parameterized /shard-portrait/<active>/<file> route which
    // handles both Ivy's "Ivy_<file>.png" naming and other shards' clean
    // "<file>.png" naming transparently.
    if (s.emotion) {
      const portrait = document.getElementById('ivy-portrait');
      const newSrc   = `/shard-portrait/${getActiveShard()}/${s.emotion}`;
      if (portrait && !portrait.src.endsWith(s.emotion)) {
        portrait.style.transition = 'opacity 0.4s ease';
        portrait.style.opacity    = '0';
        setTimeout(() => {
          portrait.src           = newSrc;
          portrait.style.opacity = '1';
        }, 400);
      }
      // Update emotion name in mood display panel.
      // Filename like "Ivy_happy.png" or "happy.png" → "HAPPY"
      const emoEl = document.getElementById('md-emotion');
      if (emoEl) {
        emoEl.textContent = s.emotion
          .replace(/^[A-Z][a-z]+_/, '')   // strip any leading "Ivy_" / "Nomi_" etc.
          .replace('.png','')
          .toUpperCase();
      }
    }

    // Update left sidebar mini mood panel
    const setMd = (valId, fillId, val, inverse=false) => {
      const valEl  = document.getElementById(valId);
      const fillEl = document.getElementById(fillId);
      if (valEl  && val !== undefined) valEl.textContent = val;
      if (fillEl && val !== undefined) {
        fillEl.style.width = `${val}%`;
        fillEl.className   = 'md-fill' + (inverse
          ? (val > 80 ? ' crit' : val > 60 ? ' warn' : '')
          : (val < 40 ? ' crit' : val < 60 ? ' warn' : ''));
      }
    };
    setMd('md-amber-val', 'md-amber-fill', s.amber);
    // MEM is now a bar (replaces the old LNK bar). Value displayed is the raw
    // turn count; bar fill is count/10 since memory is 0..MEMORY_MAX_ROUNDS=1000.
    const memValEl  = document.getElementById('md-memory-val');
    const memFillEl = document.getElementById('md-memory-fill');
    if (memValEl  && s.memory !== undefined) memValEl.textContent = s.memory;
    if (memFillEl && s.memory !== undefined) {
      memFillEl.style.width = `${Math.min(100, Math.floor(s.memory / 10))}%`;
    }
    const cnfEl = document.getElementById('md-confusion-val');
    if (cnfEl && s.confusion !== undefined) cnfEl.textContent = s.confusion;

    // Update status text
    const stEl = document.getElementById('md-status');
    if (stEl && s.status) stEl.textContent = s.status;
  } catch (e) { /* silent */ }
}
setInterval(refreshCompanionState, 10000);

// Big farewell fires at startup (long-term memory overflow) → fetch it on load.
checkPendingFarewell();

// -----------------------------------------------------------------------------
// System log polling — drains backend print() queue every 2 s
// and renders each line as a ▲ system message box in the chat feed.
// -----------------------------------------------------------------------------
async function pollSystemLogs() {
  try {
    const res  = await fetch('/api/logs');
    const logs = await res.json();
    logs.forEach(({ ts, msg }) => appendSystemMessage(ts, msg));
  } catch { /* silent */ }
}
// Poll every 2 s; also fire immediately so startup messages show on first load
setInterval(pollSystemLogs, 2000);
pollSystemLogs();

// -----------------------------------------------------------------------------
// Vision feed — incoming WeChat messages + Ivy's replies when vision is active
// -----------------------------------------------------------------------------
function appendVisionIncoming(contact, text, ts) {
  const el = document.createElement('div');
  el.className = 'msg system';
  el.innerHTML = `
    <div class="msg-body">
      <span class="icon" style="color:var(--cyan)">◉</span>
      <span style="color:var(--cyan);margin-right:4px">[微信/${escapeHTML(contact)}]</span>
      <span style="opacity:0.5;font-size:10px;margin-right:6px">${ts}</span>
      ${escapeHTML(text)}
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

function appendVisionReply(contact, text, ts) {
  const el = document.createElement('div');
  el.className = 'msg agent';
  el.innerHTML = `
    <div class="msg-avatar">Ivy</div>
    <div class="msg-body">
      <div class="msg-meta">
        <span class="id">@${getAgentName()}</span>
        <span>${ts}</span>
        <span style="color:var(--cyan);font-size:9px;margin-left:6px">→微信/${escapeHTML(contact)}</span>
      </div>
      ${renderText(text)}
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

async function pollVisionFeed() {
  try {
    const res  = await fetch('/api/vision/feed');
    const data = await res.json();
    // Keep button state in sync with server
    const vBtn = document.getElementById('btn-vision');
    if (vBtn) vBtn.classList.toggle('vision-active', !!data.active);
    data.messages.forEach(({ type, contact, text, ts }) => {
      if (type === 'incoming') appendVisionIncoming(contact, text, ts);
      else if (type === 'reply')  appendVisionReply(contact, text, ts);
      else if (type === 'system') appendSystemMessage(text);
    });
  } catch { /* silent */ }
}
setInterval(pollVisionFeed, 2000);

// ── VISION button click toggle ────────────────────────────────────────────────
document.getElementById('btn-vision')?.addEventListener('click', async () => {
  try {
    const res  = await fetch('/api/vision/toggle', { method: 'POST' });
    const data = await res.json();
    const vBtn = document.getElementById('btn-vision');
    if (vBtn) vBtn.classList.toggle('vision-active', !!data.active);
    appendSystemMessage(data.active ? '👁 视觉模块已启动' : '视觉模块已停止');
  } catch { /* silent */ }
});

// ── PULSE button — continuous VAD listen toggle ───────────────────────────────
let _listenActive = false;
let _listenPoll   = null;

function _setListenBtn(active) {
  const btn = document.getElementById('btn-listen');
  if (!btn) return;
  const name = btn.querySelector('.name');
  btn.classList.toggle('listen-active', active);
  if (name) name.textContent = active ? 'REC ●' : 'LISTEN';
}

async function _pollListenFeed() {
  if (!_listenActive) return;
  try {
    const res  = await fetch('/api/listen/feed');
    const data = await res.json();

    console.log('[PULSE feed] active:', data.active, '| msgs:', data.messages?.length ?? 0);

    // If the server stopped the loop for any reason, sync button state
    if (!data.active && _listenActive) {
      _listenActive = false;
      _setListenBtn(false);
      if (_listenPoll) { clearInterval(_listenPoll); _listenPoll = null; }
      appendSystemMessage('🔇 监听已自动停止');
      return;
    }

    (data.messages || []).forEach(({ text }) => {
      if (!text) return;
      console.log('[PULSE feed] dispatching to sendMessage:', text);
      // Show what Whisper captured, then feed it through the normal chat path
      // so Ivy's reply renders exactly like a typed message
      appendSystemMessage('🎙 ' + text);
      sendMessage(text);
    });
  } catch (err) {
    console.error('[PULSE] _pollListenFeed error:', err);
  }
}

document.getElementById('btn-listen')?.addEventListener('click', async () => {
  try {
    const res  = await fetch('/api/listen/toggle', { method: 'POST' });
    const data = await res.json();
    console.log('[PULSE toggle] server response:', data);
    _listenActive = !!data.active;
    _setListenBtn(_listenActive);

    if (_listenActive) {
      appendSystemMessage('🎙 持续监听已开启 — 说话后停顿 3 秒，Ivy 将自动回复。再次点击停止。');
      if (!_listenPoll) {
        _listenPoll = setInterval(_pollListenFeed, 1500);
        console.log('[PULSE toggle] poll interval started');
      }
    } else {
      appendSystemMessage('🔇 监听已停止');
      if (_listenPoll) { clearInterval(_listenPoll); _listenPoll = null; }
    }
  } catch (err) {
    console.error('[PULSE toggle] CLICK ERROR:', err);
  }
});

// ── CODE button — agent task mode ─────────────────────────────────────────────
// Toggle on → the next typed message is dispatched to /api/task (the agent
// loop in task_mode.js) instead of /api/chat. Toggle off → normal chat.
function _setCodeBtn(active) {
  const btn = document.getElementById('btn-code');
  if (!btn) return;
  btn.classList.toggle('vision-active', active);  // reuse VISION's active glow
  const name = btn.querySelector('.name');
  if (name) name.textContent = active ? 'TASK ●' : 'CODE';
}

document.getElementById('btn-code')?.addEventListener('click', () => {
  Amber.agentMode = !Amber.agentMode;
  _setCodeBtn(Amber.agentMode);
  if (Amber.agentMode) {
    appendSystemMessage(`⌘ 任务模式已开启 — 下一条消息将作为任务交给 ${getAgentName()} 执行（工作区: agent_workspace/）。再次点击退出。`);
    input.placeholder = `给 ${getAgentName()} 布置任务……`;
  } else {
    appendSystemMessage('⌘ 任务模式已关闭。');
    input.placeholder = `发送消息给 ${getAgentName()}……`;
  }
});

// ── SKILLS button — MCP servers (installed "skills") ──────────────────────────
// Rescans mcp_servers.json (POST /api/mcp/reload) and prints each connected
// server + its tools into the chat feed as system lines. Same low-risk pattern
// as VISION. Tools registered here are gated (owner approves each call).
document.getElementById('btn-skills')?.addEventListener('click', async () => {
  appendSystemMessage('◇ 正在扫描已安装的技能（MCP 服务器）……');
  try {
    const res  = await fetch('/api/mcp/reload', { method: 'POST' });
    const data = await res.json();
    const servers = data.servers || {};
    const names   = Object.keys(servers);
    if (names.length === 0) {
      appendSystemMessage('◇ 还没有配置任何 MCP 技能（mcp_servers.json 为空）。');
      return;
    }
    for (const name of names) {
      const s = servers[name];
      if (s && s.ok) {
        const tools = (data.tools && data.tools[name]) || [];
        appendSystemMessage(`◇ [${name}] 已连接 · ${s.tools} 个工具：${tools.join('、') || '（无）'}`);
      } else {
        appendSystemMessage(`◇ [${name}] 连接失败：${s ? s.error : '未知错误'}`);
      }
    }
    appendSystemMessage('◇ 技能已就绪——可在普通对话或任务模式中调用（调用时需你批准）。');
  } catch (e) {
    appendSystemMessage('◇ 技能扫描失败：' + e.message);
  }
});

// ── QQ button — whitelist / blacklist editor ────────────────────────────────
(function () {
  const backdrop = document.getElementById('qq-modal-backdrop');
  const meta     = document.getElementById('qq-modal-meta');
  const wl       = document.getElementById('qq-whitelist');
  const bl       = document.getElementById('qq-blacklist');
  const su       = document.getElementById('qq-super-users');
  const sg       = document.getElementById('qq-super-groups');
  if (!backdrop || !wl || !bl || !su || !sg) return;

  function _lines(arr) {
    return (arr || []).join('\n');
  }

  function _open() {
    backdrop.classList.add('open');
    backdrop.setAttribute('aria-hidden', 'false');
  }

  function _close() {
    backdrop.classList.remove('open');
    backdrop.setAttribute('aria-hidden', 'true');
  }

  async function _parseJsonRes(res) {
    const ct = (res.headers.get('content-type') || '').toLowerCase();
    if (!ct.includes('application/json')) {
      if (res.status === 404) {
        throw new Error('接口 404 — 当前 Flask 是旧进程。请关掉 run.bat 的 CMD 窗口后重新双击 run.bat。');
      }
      throw new Error(`服务器返回了 HTML（HTTP ${res.status}），不是 JSON。请重启 run.bat。`);
    }
    return res.json();
  }

  async function _load() {
    meta.textContent = '加载中…';
    _open();
    try {
      const res  = await fetch('/api/qq/access');
      const data = await _parseJsonRes(res);
      if (!data.enabled) {
        meta.textContent = 'QQ 未启用（检查 secrets.json → qq）';
      } else {
        meta.textContent = 'QQ 已启用 · 主人身份由服务器保护';
      }
      wl.value = _lines(data.whitelist);
      bl.value = _lines(data.blacklist);
      su.value = _lines(data.super_users);
      sg.value = _lines(data.super_groups);
    } catch (e) {
      meta.textContent = '加载失败：' + e.message;
    }
  }

  document.getElementById('btn-qq')?.addEventListener('click', _load);
  document.getElementById('qq-modal-cancel')?.addEventListener('click', _close);
  backdrop.addEventListener('click', (ev) => {
    if (ev.target === backdrop) _close();
  });

  document.getElementById('qq-modal-save')?.addEventListener('click', async () => {
    try {
      const res  = await fetch('/api/qq/access', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          whitelist: wl.value,
          blacklist: bl.value,
          super_users: su.value,
          super_groups: sg.value,
        }),
      });
      const data = await _parseJsonRes(res);
      if (!res.ok || !data.ok) {
        appendSystemMessage('QQ 保存失败：' + (data.error || res.status));
        return;
      }
      wl.value = _lines(data.whitelist);
      bl.value = _lines(data.blacklist);
      su.value = _lines(data.super_users);
      sg.value = _lines(data.super_groups);
      appendSystemMessage(
        `QQ 访问列表已更新（白 ${data.whitelist.length} / 黑 ${data.blacklist.length} / ` +
        `超级用户 ${data.super_users.length} / 超级群 ${data.super_groups.length}）`
      );
      _close();
    } catch (e) {
      appendSystemMessage('QQ 保存失败：' + e.message);
    }
  });
})();

// =============================================================================
// Shard switching — click a contact card → flip the entire UI to that shard
// =============================================================================
// The right-pane contact cards are the entry point. Clicking one:
//   1. POSTs /api/switch-shard → backend swaps ACTIVE_SHARD, returns the new
//      shard's agent/companion/theme payload.
//   2. applyShardTheme() flips the CSS variables → whole UI re-paints.
//   3. Header / portrait / mood-display update to the new shard's identity.
//   4. Right-pane cards update their .contact-active state + portrait swap
//      (active = happy.png, inactive = angry.png).
//   5. /api/chat-history is fetched, chat panel is cleared and re-rendered
//      with the new shard's last 10 turns + an "X已上线" system message.
// -----------------------------------------------------------------------------

async function switchToShard(shardName) {
  if (!shardName) return;
  if (getActiveShard() === shardName) {
    console.log(`[switch] ${shardName} is already active, skipping`);
    return;
  }
  console.log(`[switch] ${getActiveShard()} → ${shardName}...`);

  // Visual hint while waiting on backend
  document.body.classList.add('switching');

  let data;
  try {
    const res = await fetch('/api/switch-shard', {
      method:  'POST',
      headers: {'Content-Type': 'application/json'},
      body:    JSON.stringify({shard: shardName}),
    });
    data = await res.json();
    if (!res.ok || data.error) {
      console.error('[switch] backend rejected:', data.error || res.status);
      document.body.classList.remove('switching');
      return;
    }
  } catch (e) {
    console.error('[switch] network error:', e);
    document.body.classList.remove('switching');
    return;
  }

  // 1) Theme — flip CSS variables (whole UI re-paints with smooth transition)
  if (data.theme) applyShardTheme(data.theme);

  // 2) Body data attributes drive every other helper that reads identity
  document.body.dataset.activeShard = data.active;
  document.body.dataset.agentName   = data.agent.name;
  document.body.dataset.agentKanji  = data.agent.kanji;

  // 3) Header / portrait / character-label
  _applyAgentIdentity(data.agent);

  // 4) Mood-display panel reset to new shard's stats
  _applyCompanionState(data.companion);

  // 5) Right-pane card active state + happy/angry portrait swap
  _applyActiveCardState(shardName);

  // 6) Clear + re-render chat panel with new shard's last 10 turns
  await _loadShardChatHistory(shardName, data.agent.name);

  document.body.classList.remove('switching');
  console.log(`[switch] complete: ${data.active}`);
}

function _applyAgentIdentity(agent) {
  const headerName = document.getElementById('chat-header-name');
  const headerKana = document.getElementById('chat-header-kana');
  const labelName  = document.getElementById('character-label-name');
  const portrait   = document.getElementById('ivy-portrait');
  const inputBox   = document.getElementById('input');
  if (headerName) headerName.textContent = agent.name;
  if (headerKana) headerKana.textContent = `${agent.kana} // ${agent.version}`;
  if (labelName)  labelName.textContent  = agent.name;

  // Update input placeholder to "发送消息给 <shard>……" so it tracks the active
  // shard, not whoever was active at page-render time.
  if (inputBox) inputBox.placeholder = `发送消息给 ${agent.name}……`;

  if (portrait && agent.character_image) {
    // Diagnostic log + onerror so if the image fails we see WHY in the
    // console (the failed URL, not just a silent broken-image icon).
    portrait.onerror = () => {
      console.error('[portrait] failed to load:', portrait.src);
    };
    portrait.onload = () => {
      console.log('[portrait] loaded:', portrait.src);
    };
    portrait.alt = agent.name;
    portrait.style.transition = 'opacity 0.3s';
    portrait.style.opacity    = '0';
    setTimeout(() => {
      portrait.src           = agent.character_image;
      portrait.style.opacity = '1';
    }, 250);
  }
}

function _applyCompanionState(c) {
  if (!c) return;
  const setText = (id, val) => {
    const el = document.getElementById(id);
    if (el && val !== undefined) el.textContent = val;
  };
  setText('md-status',              c.status);
  setText('md-amber-val',           c.amber);
  setText('md-memory-val',          c.memory);
  setText('md-confusion-val',       c.confusion);
  setText('character-label-status', c.status);

  // Bar fills
  const amberFill = document.getElementById('md-amber-fill');
  if (amberFill && c.amber !== undefined) amberFill.style.width = `${c.amber}%`;
  const memFill = document.getElementById('md-memory-fill');
  if (memFill && c.memory !== undefined) {
    memFill.style.width = `${Math.min(100, Math.floor(c.memory / 10))}%`;
  }
  // Reset emotion to NEUTRAL (new shard hasn't spoken yet this session)
  const emoEl = document.getElementById('md-emotion');
  if (emoEl) emoEl.textContent = 'NEUTRAL';
}

function _applyActiveCardState(newActive) {
  document.querySelectorAll('.contact-item').forEach(card => {
    if (card.classList.contains('contact-locked')) return;
    const name = card.dataset.shardName;
    if (!name) return;
    const isActive = (name === newActive);

    // The .contact-active / .contact-inactive class on the card drives all
    // the visual styling (border glow, .contact-status-dot color, etc.) via
    // CSS rules — no need to manually touch the dot or any inner pill.
    card.classList.toggle('contact-active',   isActive);
    card.classList.toggle('contact-inactive', !isActive);

    // Swap portrait: active = happy.png, inactive = angry.png.
    // Template puts <img> directly under .contact-avatar (no specific class
    // on the img itself), so we query for the first img descendant.
    const img = card.querySelector('.contact-avatar img');
    if (img) img.src = `/shard-portrait/${name}/${isActive ? 'happy' : 'angry'}.png`;
  });
}

async function _loadShardChatHistory(shardName, displayName) {
  try {
    const res  = await fetch(`/api/chat-history?shard=${encodeURIComponent(shardName)}&n=10`);
    const data = await res.json();

    // Clear chat panel
    messages.innerHTML = '';

    // Greeting system message (matches the one on first page load)
    appendSystemMessage(`${displayName} 已上线。companion.core 载入完成。`);

    if (!data.history || data.history.length === 0) return;

    for (const turn of data.history) {
      if (turn.user)      _appendHistoricalUser(turn.user, turn.user_sent_at);
      if (turn.assistant) _appendHistoricalAgent(turn.assistant, turn.timestamp);
    }
    messages.scrollTop = messages.scrollHeight;
  } catch (e) {
    console.error('[switch] history load failed:', e);
  }
}

function _appendHistoricalUser(text, ts) {
  const el = document.createElement('div');
  el.className = 'msg user';
  el.innerHTML = `
    <div class="msg-avatar">U</div>
    <div class="msg-body">
      <div class="msg-meta"><span class="id">@user</span><span>${_fmtHistoryTs(ts)}</span></div>
      ${renderText(text)}
    </div>`;
  messages.appendChild(el);
}

function _appendHistoricalAgent(text, ts) {
  // Strip [EMOTION:xxx] tag from stored replies before rendering
  const clean = text.replace(/\[EMOTION:[^\]]+\]/g, '').trim();
  const el = document.createElement('div');
  el.className = 'msg agent';
  el.innerHTML = `
    <div class="msg-avatar">${getAgentKanji()}</div>
    <div class="msg-body">
      <div class="msg-meta"><span class="id">@${getAgentName()}</span><span>${_fmtHistoryTs(ts)}</span></div>
      ${renderText(clean)}
    </div>`;
  messages.appendChild(el);
}

function _fmtHistoryTs(ts) {
  // "2026-05-23 23:39:18" → "23:39:18"
  if (!ts) return '';
  const parts = ts.split(' ');
  return parts.length > 1 ? parts[1] : ts;
}

// -----------------------------------------------------------------------------
// Event delegation — captures clicks anywhere in the right-pane contacts list.
// Robust to re-rendering since the listener is on document, not on individual
// cards.
// -----------------------------------------------------------------------------
document.addEventListener('click', (ev) => {
  const card = ev.target.closest('.contact-item');
  if (!card) return;
  // Let pin / gear buttons own their own clicks (they're decorative for now,
  // but reserved so future panels can intercept here without triggering switch)
  if (ev.target.closest('.contact-pin') || ev.target.closest('.contact-gear')) return;
  if (card.classList.contains('contact-locked')) return;
  const shard = card.dataset.shardName;
  if (!shard) return;
  switchToShard(shard);
});

console.log('[shard-switch] ready ✓ (current active:', getActiveShard() + ')');
