// =============================================================================
// NULL/SECTOR — chat_stream.js (loaded 3rd of 5)
// Message bubbles (user / agent / system) + the SSE chat stream (sendMessage)
// + farewell surfacing. Split out of chat.js (2026-07 cleanup).
// Uses: DOM refs + helpers from theme.js, Amber.createTTSSession / speakOnce
// from tts_player.js; defers to Amber.runAgentTask (task_mode.js) when task
// mode is armed.
// =============================================================================

function appendUserMessage(text) {
  const el = document.createElement('div');
  el.className = 'msg user';
  el.innerHTML = `
    <div class="msg-avatar">U</div>
    <div class="msg-body">
      <div class="msg-meta"><span class="id">@user</span><span>${nowTime()}</span></div>
      ${renderText(text)}
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

function appendAgentTyping() {
  const el = document.createElement('div');
  el.className = 'msg agent typing-msg';
  // Avatar uses kanji + name read live so messages typed AFTER a shard switch
  // correctly show the new shard's identity (not whoever was active at page load).
  el.innerHTML = `
    <div class="msg-avatar">${getAgentKanji()}</div>
    <div class="msg-body">
      <div class="msg-meta"><span class="id">@${getAgentName()}</span><span>${nowTime()}</span></div>
      <div class="typing"><span></span><span></span><span></span></div>
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
  return el;
}

function fillAgentReply(typingEl, replyText, latency) {
  const latencyTag = latency ? `<span style="color:var(--acid)">⚡ ${latency}</span>` : '';
  typingEl.classList.remove('typing-msg');
  typingEl.querySelector('.msg-body').innerHTML = `
    <div class="msg-meta"><span class="id">@${getAgentName()}</span><span>${nowTime()}</span>${latencyTag}</div>
    ${renderText(replyText)}`;
  messages.scrollTop = messages.scrollHeight;
}

function appendAgentMessage(text) {
  const el = document.createElement('div');
  el.className = 'msg agent';
  el.innerHTML = `
    <div class="msg-avatar">${getAgentKanji()}</div>
    <div class="msg-body">
      <div class="msg-meta"><span class="id">@${getAgentName()}</span><span>${nowTime()}</span></div>
      ${renderText(text)}
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

function appendSystemMessage(ts, text) {
  // Allow single-arg calls: appendSystemMessage(text) → use nowTime() as ts
  if (text === undefined) { text = ts; ts = nowTime(); }
  const el = document.createElement('div');
  el.className = 'msg system';
  el.innerHTML = `
    <div class="msg-body">
      <span class="icon">▲</span>
      <span style="opacity:0.5;margin-right:6px;font-size:10px">${ts}</span>${escapeHTML(text)}
    </div>`;
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

// -----------------------------------------------------------------------------
// Send a message — streams reply token-by-token via SSE
// -----------------------------------------------------------------------------
async function sendMessage(forcedText = null) {
  const text = (forcedText !== null ? forcedText : input.value).trim();
  if (!text) return;

  // Task mode (CODE button): route this message to the agent loop instead of
  // chat. Only typed messages — LISTEN/voice always goes through normal chat.
  if (Amber.agentMode && forcedText === null) {
    input.value = '';
    input.style.height = 'auto';
    Amber.runAgentTask(text);
    return;
  }

  // Remove any leftover typing indicator from a previous turn
  const stale = messages.querySelector('.typing-msg');
  if (stale) stale.remove();

  appendUserMessage(text);
  if (forcedText === null) {
    // Only clear the textarea for real typed messages
    input.value = '';
    input.style.height = 'auto';
  }

  const typingEl = appendAgentTyping();
  const msgBody  = typingEl.querySelector('.msg-body');

  let fullText  = '';   // accumulates every raw token (including EMOTION tag)
  let streaming = false;  // flips true on first token
  let textEl    = null;   // live <span> we update each token

  // Per-reply streaming TTS session (sentence queue + ordered playback).
  const tts = Amber.createTTSSession();

  try {
    const res = await fetch('/api/chat', {
      method:  'POST',
      headers: {'Content-Type': 'application/json'},
      body:    JSON.stringify({message: text}),
    });

    const reader  = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buf += decoder.decode(value, { stream: true });
      const parts = buf.split('\n\n');
      buf = parts.pop();    // hold back any incomplete trailing chunk

      for (const part of parts) {
        if (!part.startsWith('data: ')) continue;
        let evt;
        try { evt = JSON.parse(part.slice(6)); } catch { continue; }

        if (evt.no_tts) {
          // Server flagged this reply silent (e.g. a PLAZA feed dump). Arrives
          // before any token, so speak-as-you-stream never fires.
          tts.suppress();
        }

        if (evt.token !== undefined) {
          fullText += evt.token;

          if (!streaming) {
            // First token — swap typing dots for a live text area
            streaming = true;
            typingEl.classList.remove('typing-msg');
            msgBody.innerHTML = `
              <div class="msg-meta">
                <span class="id">@${getAgentName()}</span>
                <span>${nowTime()}</span>
              </div>
              <span id="ivy-stream-text"></span>`;
            textEl = msgBody.querySelector('#ivy-stream-text');
          }

          if (textEl) {
            // Hide any partial [EMOTION:...] tag while it's still streaming in
            const display = fullText.replace(/\[EMOTION[^\]]*$/gi, '');
            textEl.innerHTML = renderText(display);
            messages.scrollTop = messages.scrollHeight;
          }

          // Send completed sentences to TTS immediately
          tts.feed(evt.token);

        } else if (evt.done) {
          // Final render — strip full [EMOTION:xxx] tag, add latency badge
          const cleanText  = fullText.replace(/\[EMOTION:\w+\]/gi, '').trim();
          const latencyTag = evt.latency
            ? `<span style="color:var(--acid)">⚡ ${evt.latency}</span>` : '';
          msgBody.innerHTML = `
            <div class="msg-meta">
              <span class="id">@${getAgentName()}</span>
              <span>${nowTime()}</span>
              ${latencyTag}
            </div>
            ${renderText(cleanText)}`;
          messages.scrollTop = messages.scrollHeight;

          // Flush any remaining text that didn't end with punctuation
          tts.flush();

          // Farewell (Layer 2): if an era of memory just sealed, Ivy's spoken
          // goodbye rides the done event — show it as its own bubble + speak it.
          if (evt.farewell) showFarewell(evt.farewell);

        } else if (evt.error) {
          fillAgentReply(typingEl, `[error: ${evt.error}]`);
        }
      }
    }
  } catch (err) {
    fillAgentReply(typingEl, `[connection error: ${err.message}]`);
  }
}

// -----------------------------------------------------------------------------
// Farewell surfacing (Layer 2) — when an era of memory is sealed, Ivy's spoken
// goodbye arrives as its own agent bubble + voice. (The big farewell also leaves
// a long letter on disk, handled server-side; this surfaces only the spoken line.)
// -----------------------------------------------------------------------------
function showFarewell(text) {
  if (!text || !text.trim()) return;
  appendAgentMessage(text);
  Amber.speakOnce(text);
}

// Big farewell fires at startup (long-term memory overflow) → fetched on load
// by chat_main.js.
async function checkPendingFarewell() {
  try {
    const res  = await fetch('/api/farewell');
    const data = await res.json();
    if (data && data.text) showFarewell(data.text);
  } catch { /* silent */ }
}
