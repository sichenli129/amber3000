// =============================================================================
// NULL/SECTOR — task_mode.js (loaded 4th of 5)
// CODE button agent task mode: the /api/task SSE progress feed + the confirm
// gate UI (允许/拒绝). Split out of chat.js (2026-07 cleanup).
// Uses: DOM refs + helpers from theme.js, bubbles from chat_stream.js.
// Amber.agentMode is read by sendMessage (chat_stream.js) to route typed
// messages here; the button toggle itself is wired in chat_main.js.
// =============================================================================

Amber.agentMode = false;

function appendConfirmRequest(evt) {
  // The brake pedal: render the EXACT pending action with allow/deny buttons.
  // The backend thread is parked until we POST /api/task/approve (or its
  // timeout auto-denies).
  const el = document.createElement('div');
  el.className = 'msg system';
  const argsText = (evt.tool === 'run_command' && evt.args && evt.args.command)
    ? evt.args.command
    : JSON.stringify(evt.args);
  el.innerHTML = `
    <div class="msg-body">
      <span class="icon" style="color:#e2b714">⚠</span>
      <b>${getAgentName()} 请求执行 ${escapeHTML(evt.tool)}</b>
      <code style="display:block;margin:6px 0;padding:6px 8px;background:rgba(0,0,0,0.3);border-radius:4px;white-space:pre-wrap;">${escapeHTML(String(argsText))}</code>
      <button class="confirm-allow" style="margin-right:8px;padding:4px 16px;cursor:pointer;">允许</button>
      <button class="confirm-deny" style="padding:4px 16px;cursor:pointer;">拒绝</button>
      <span style="opacity:0.5;font-size:10px;margin-left:8px">${evt.timeout}s 内未操作将自动拒绝</span>
    </div>`;
  const allowBtn = el.querySelector('.confirm-allow');
  const denyBtn  = el.querySelector('.confirm-deny');
  const send = async (approve) => {
    allowBtn.disabled = denyBtn.disabled = true;
    (approve ? denyBtn : allowBtn).style.opacity = '0.3';
    try {
      await fetch('/api/task/approve', {
        method:  'POST',
        headers: {'Content-Type': 'application/json'},
        body:    JSON.stringify({id: evt.id, approve}),
      });
    } catch (e) { console.error('[confirm] approve POST failed:', e); }
  };
  allowBtn.addEventListener('click', () => send(true));
  denyBtn.addEventListener('click', () => send(false));
  messages.appendChild(el);
  messages.scrollTop = messages.scrollHeight;
}

async function runAgentTask(taskText) {
  appendUserMessage(`⌘ ${taskText}`);
  // The typing bubble doubles as a "she's working" indicator; we re-append it
  // after every progress line so it stays at the bottom of the feed.
  const typingEl = appendAgentTyping();

  try {
    const res = await fetch('/api/task', {
      method:  'POST',
      headers: {'Content-Type': 'application/json'},
      body:    JSON.stringify({task: taskText}),
    });

    const reader  = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let finished = false;

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buf += decoder.decode(value, { stream: true });
      const parts = buf.split('\n\n');
      buf = parts.pop();

      for (const part of parts) {
        if (!part.startsWith('data: ')) continue;
        let evt;
        try { evt = JSON.parse(part.slice(6)); } catch { continue; }

        if (evt.type === 'llm_call') {
          appendSystemMessage(`🧠 思考中…（第 ${evt.iteration}/${evt.max} 步）`);
        } else if (evt.type === 'tool_call') {
          appendSystemMessage(`🔧 ${evt.tool}  ${JSON.stringify(evt.args)}`);
        } else if (evt.type === 'tool_result') {
          appendSystemMessage(`📄 ${String(evt.preview).replace(/\n/g, ' ⏎ ').slice(0, 160)}`);
        } else if (evt.type === 'cap_reached') {
          appendSystemMessage(`⛔ 达到最大步数（${evt.iterations}），工具已收回，等待汇报。`);
        } else if (evt.type === 'confirm_request') {
          appendConfirmRequest(evt);
        } else if (evt.type === 'confirm_result') {
          appendSystemMessage(evt.approved ? `✅ 已批准 ${evt.tool}` : `🚫 已拒绝 ${evt.tool}`);
        } else if (evt.type === 'confirm_timeout') {
          appendSystemMessage(`⌛ 批准请求超时，已自动拒绝 ${evt.tool}`);
        } else if (evt.done) {
          finished = true;
          fillAgentReply(typingEl, evt.report,
            `${evt.iterations} 步 · ${evt.tool_calls} 次工具调用${evt.hit_cap ? ' · ⛔触顶' : ''}`);
        } else if (evt.error) {
          finished = true;
          fillAgentReply(typingEl, `[task error: ${evt.error}]`);
        }

        // Keep the typing bubble below the progress lines until she reports.
        if (!finished) {
          messages.appendChild(typingEl);
          messages.scrollTop = messages.scrollHeight;
        }
      }
    }
    if (!finished) fillAgentReply(typingEl, '[task error: 连接中断，任务可能仍在后台运行]');
  } catch (err) {
    fillAgentReply(typingEl, `[connection error: ${err.message}]`);
  }
}

Amber.runAgentTask = runAgentTask;
