/* Read-only telemetry; no changes to the WebGL renderer or private chat storage. */
(() => {
  const badge = document.getElementById('swarm-status') || document.createElement('span');
  badge.id = 'swarm-status'; badge.setAttribute('role', 'status');
  if (!badge.isConnected) document.querySelector('.hud-ticker')?.appendChild(badge);
  let controller = null, key = null, displayedId = null;
  function show(value) {
    const state = window.MaximusTelemetry.swarm(value);
    badge.textContent = state?.total ? `${state.total} agents · ${Math.round(state.progress * 100)}% analyzed · ${state.state}` : '';
    window.dispatchEvent(new CustomEvent('maximus-swarm', {detail: state}));
  }
  async function watch(id) {
    controller = new AbortController();
    const signal = controller.signal;
    let reader;
    try {
      const response = await fetch(`/api/sessions/${encodeURIComponent(id)}/swarm`,
        {headers: {'X-Maximus-Token': token}, signal});
      if (!response.ok || !response.body) return;
      reader = response.body.getReader(); const decoder = new TextDecoder();
      let buffer = '';
      while (!signal.aborted) {
        const {value, done} = await reader.read(); if (done) break;
        if (value.byteLength > window.MaximusTelemetry.maxBytes) throw new Error('Oversized swarm telemetry');
        buffer += decoder.decode(value, {stream: true});
        if (!window.MaximusTelemetry.withinBudget(buffer)) throw new Error('Oversized swarm telemetry');
        const records = buffer.split('\n\n'); buffer = records.pop();
        for (const record of records) {
          if (!record.startsWith('data: ') || signal.aborted) continue;
          show(JSON.parse(record.slice(6)));
        }
      }
    } catch (_) { if (!signal.aborted) show(null); }
    finally {
      if (reader) { try { await reader.cancel(); } catch (_) {} reader.releaseLock(); }
      if (!signal.aborted) key = null;
    }
  }
  function poll() {
    const current = incognito ? privateId : activeId;
    const id = typeof busy !== 'undefined' && (busy || window.MaximusBackgroundActive?.(current)) && !document.hidden ? current : null;
    if (id === key) return;
    controller?.abort();
    if (id !== displayedId) { show(null); displayedId = id; }
    key = id;
    if (id) watch(id);
  }
  let timer = setInterval(poll, 250);
  window.addEventListener('pagehide', () => { clearInterval(timer); timer = null; controller?.abort(); key = null; displayedId = null; show(null); });
  window.addEventListener('pageshow', () => { if (timer === null) timer = setInterval(poll, 250); });
})();
