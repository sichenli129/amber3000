// Quarantined QQ request inbox UI. It owns only /api/qq/events and its DOM.
(function () {
  'use strict';

  const list = document.getElementById('qq-event-list');
  const badge = document.getElementById('qq-event-badge');
  const qqButton = document.getElementById('btn-qq');
  const refreshButton = document.getElementById('qq-event-refresh');
  if (!list || !badge || !qqButton) return;

  const kindLabels = {
    friend_request: '好友申请',
    group_invitation: '群邀请',
    group_join_request: '入群申请',
  };
  const statusLabels = {
    pending: '待处理',
    processing: '处理中',
    accepted: '已接受',
    rejected: '已拒绝',
    failed: '失败',
    expired: '已过期',
  };

  function node(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function setBadge(count) {
    const n = Number(count) || 0;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.style.display = n > 0 ? 'block' : 'none';
  }

  function render(events, enabled) {
    list.replaceChildren();
    if (!enabled) {
      list.appendChild(node('div', 'qq-event-empty', '请求收件箱未启用'));
      return;
    }
    if (!events.length) {
      list.appendChild(node('div', 'qq-event-empty', '暂无请求记录'));
      return;
    }

    events.slice(0, 30).forEach((event) => {
      const card = node('article', 'qq-event-card');
      card.dataset.status = event.status || '';

      const top = node('div', 'qq-event-card-top');
      top.appendChild(node(
        'span', 'qq-event-kind',
        kindLabels[event.kind] || event.kind || '未知请求',
      ));
      top.appendChild(node(
        'span', 'qq-event-status',
        statusLabels[event.status] || event.status || '未知',
      ));
      card.appendChild(top);

      let detail = `QQ ${event.user_id || '—'}`;
      if (event.group_id) detail += ` · 群 ${event.group_id}`;
      card.appendChild(node('div', 'qq-event-detail', detail));
      if (event.comment) {
        card.appendChild(node('div', 'qq-event-comment', event.comment));
      }
      if (event.error) {
        card.appendChild(node('div', 'qq-event-error', event.error));
      }

      if (event.status === 'pending') {
        const controls = node('div', 'qq-event-controls');
        const reject = node('button', 'reject', '拒绝');
        reject.type = 'button';
        reject.dataset.eventId = event.id;
        reject.dataset.decision = 'reject';
        const accept = node('button', 'accept', '接受');
        accept.type = 'button';
        accept.dataset.eventId = event.id;
        accept.dataset.decision = 'accept';
        controls.append(reject, accept);
        card.appendChild(controls);
      }
      list.appendChild(card);
    });
  }

  async function parseJson(response) {
    const type = (response.headers.get('content-type') || '').toLowerCase();
    if (!type.includes('application/json')) {
      throw new Error(`请求收件箱返回非 JSON（HTTP ${response.status}）`);
    }
    return response.json();
  }

  async function loadEvents(showError) {
    try {
      const response = await fetch('/api/qq/events');
      const data = await parseJson(response);
      if (!response.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      setBadge(data.pending);
      render(data.events || [], data.enabled);
    } catch (error) {
      setBadge(0);
      if (showError) {
        list.replaceChildren(node('div', 'qq-event-error', `加载失败：${error.message}`));
      }
    }
  }

  async function decide(button) {
    const decision = button.dataset.decision;
    const eventId = button.dataset.eventId;
    const verb = decision === 'accept' ? '接受' : '拒绝';
    if (!window.confirm(`确认${verb}这个 QQ 请求？`)) return;

    const controls = button.parentElement;
    controls.querySelectorAll('button').forEach((item) => { item.disabled = true; });
    try {
      const response = await fetch(`/api/qq/events/${eventId}/decision`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision }),
      });
      const data = await parseJson(response);
      if (!response.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${response.status}`);
      }
    } catch (error) {
      window.alert(`QQ 请求处理失败：${error.message}`);
    } finally {
      await loadEvents(true);
    }
  }

  list.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-event-id]');
    if (button) decide(button);
  });
  refreshButton?.addEventListener('click', () => loadEvents(true));
  qqButton.addEventListener('click', () => loadEvents(true));

  loadEvents(false);
  window.setInterval(() => loadEvents(false), 15000);
})();
