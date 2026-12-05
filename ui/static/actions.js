/* Session-scoped confirmation and workflow events. Everything remains in RAM. */
(() => {
  let controller = null, session = null, cursor = 0, timer = null, panel = null;
  let synthesis = '', nextPart = 0;
  const jobs = new Map(); let fetchingJob = false, pollingJob = false, nextJobPoll = 0, consensusBadge = null;
  window.MaximusBackgroundActive = id => id === session && [...jobs.values()].some(state => ['queued', 'running'].includes(state));
  function resetSynthesis() { synthesis = ''; nextPart = 0; }
  function clear() { panel?.remove(); panel = null; }
  function consume(event, id) {
    if (id !== (incognito ? privateId : activeId) || !Number.isInteger(event.id) || event.id <= cursor) return;
    cursor = event.id;
    if (event.event === 'swarm_job' && /^[a-f0-9]{32}$/.test(event.job_id || '') &&
        ['queued','running','complete','failed','cancelled'].includes(event.state)) {
      jobs.set(event.job_id, event.state);
      while (jobs.size > 8) jobs.delete(jobs.keys().next().value);
    }
    if (event.event === 'swarm_consensus') {
      if (!consensusBadge) {
        consensusBadge = document.createElement('span'); consensusBadge.setAttribute('role', 'status');
        document.querySelector('.hud-ticker')?.appendChild(consensusBadge);
      }
      const divergence = event.divergence;
      consensusBadge.textContent = Number.isFinite(divergence) && divergence >= 0 && divergence <= 1 ?
        `Consensus dissent ${(divergence * 100).toFixed(1)}% · outcome pending${event.source === 'deterministic_baseline' ? ' · reference baseline' : ''}` : 'Insufficient evidence · outcome pending';
    }
    if (event.event === 'voice_energy' && Number.isFinite(event.energy)) {
      window.dispatchEvent(new CustomEvent('maximus-voice-energy', {detail:{energy:event.energy}}));
      if (!busy) window.dispatchEvent(new CustomEvent('maximus-stage', {detail:{stage:event.stage}}));
    }
    if (!event.job_id && (event.event === 'stage_update' || event.event === 'stage_end')) {
      if (event.stage === 'synthesis') resetSynthesis();
      window.dispatchEvent(new CustomEvent('maximus-stage', {detail: {stage: event.stage}}));
      const labels = {graph_rag:'Retrieving local evidence…', swarm:'Running the industry swarm…',
        replay:'Verifying the recorded ballots…', synthesis:'Writing the assessment…'};
      if (busy && labels[event.stage]) {
        const status = document.querySelector('.thinking'); if (status) status.textContent = labels[event.stage];
      }
    }
    if (event.event === 'synthesis_delta' && busy && !event.job_id) {
      const pending = document.querySelector('.thinking');
      if (Number.isInteger(event.part) && typeof event.delta === 'string') {
        if (event.part !== nextPart) nextPart = -1;
        if (nextPart >= 0) {
          synthesis = (synthesis + event.delta).slice(0, 16000); nextPart++;
          if (pending) pending.textContent = synthesis;
        }
      } else if ((!synthesis || nextPart < 0) && pending && typeof event.preview === 'string') {
        pending.textContent = event.preview;
      }
    }
    if (event.event !== 'confirm_action' || typeof event.confirmation_token !== 'string') return;
    clear(); panel = document.createElement('div'); panel.className = 'confirmation-panel';
    const text = document.createElement('p'); text.textContent = event.summary;
    const button = document.createElement('button'); button.textContent = 'Confirm action';
    const cancel = document.createElement('button'); cancel.textContent = 'Dismiss';
    cancel.onclick = clear;
    button.onclick = async () => {
      if (id !== session) return;
      button.disabled = true; text.textContent = 'Running the confirmed action…';
      try {
        const response = await fetch(`/api/sessions/${encodeURIComponent(id)}/confirm`, {
          method: 'POST', headers: {'X-Maximus-Token': token, 'Content-Type': 'application/json'},
          body: JSON.stringify({confirmation_token: event.confirmation_token})});
        let result = {};
        try { result = await response.json(); } catch (_) { result = {}; }
        if (id !== session) return;
        button.remove();
        if (!response.ok) {
          // The daemon may have started the action before the reply was lost, so never invite a blind retry.
          text.textContent = (typeof result.detail === 'string' ? result.detail : 'Maximus could not confirm the action.')
            + ' Check whether it happened before asking again.';
          return;
        }
        let receipt = result.result;
        try { const parsed = JSON.parse(receipt); if (parsed && parsed.status === 'error') receipt = parsed.error?.message || 'The action failed.'; } catch (_) {}
        text.textContent = String(receipt || result.error || 'Action completed.');
      } catch (_) {
        if (id === session) { button.remove(); text.textContent = 'The confirmation may not have reached Maximus. Check whether the action happened before asking again.'; }
      }
    };
    panel.append(text, button, cancel); document.querySelector('.composer-area')?.prepend(panel);
  }
  async function watch(id) {
    controller = new AbortController(); const signal = controller.signal;
    let reader;
    try {
      const response = await fetch(`/api/sessions/${encodeURIComponent(id)}/events?after=${cursor}`, {headers: {'X-Maximus-Token': token}, signal});
      reader = response.body?.getReader(); if (!response.ok || !reader) return;
      let buffer = ''; const decoder = new TextDecoder();
      while (!signal.aborted) {
        const {value, done} = await reader.read(); if (done) break;
        buffer += decoder.decode(value, {stream: true});
        if (buffer.length > 8192) throw new Error('Event budget exceeded');
        const records = buffer.split('\n\n'); buffer = records.pop();
        for (const record of records) if (record.startsWith('data: ') && id === session && !signal.aborted) {
          const result = JSON.parse(record.slice(6));
          for (const event of result.events || []) consume(event, id);
        }
      }
    } catch (_) { /* Reconnect on the next bounded poll. */ }
    finally { if (reader) { try { await reader.cancel(); } catch (_) {} reader.releaseLock(); } if (id === session && controller?.signal === signal) controller = null; }
  }
  function poll() {
    const id = document.hidden ? null : (incognito ? privateId : activeId);
    if (id !== session) { controller?.abort(); controller = null; session = id; cursor = 0; clear(); resetSynthesis(); jobs.clear(); consensusBadge?.remove(); consensusBadge = null; }
    if (id && !controller) watch(id);
    if (id && !busy && !fetchingJob) finishJob(id);
    // Completion remains recoverable if a burst evicts an event from the bounded SSE ring.
    if (id && !pollingJob && Date.now() >= nextJobPoll) pollJob(id);
  }
  window.addEventListener('maximus-session-change', () => {
    controller?.abort(); controller = null; session = null; cursor = 0;
    clear(); resetSynthesis(); jobs.clear(); consensusBadge?.remove(); consensusBadge = null;
  });
  async function pollJob(id) {
    const entry = [...jobs].find(([, state]) => ['queued','running'].includes(state));
    if (!entry) return;
    pollingJob = true; nextJobPoll = Date.now() + 1000;
    const [job] = entry;
    try {
      const result = await api(`/api/swarm/jobs/${encodeURIComponent(job)}?session_id=${encodeURIComponent(id)}&incognito=${incognito}`);
      if (id === session && jobs.has(job)) { jobs.delete(job); jobs.set(job, result.state); }
    } catch (_) { /* A later event or reconnect can still deliver completion. */ }
    finally { pollingJob = false; }
  }
  async function finishJob(id) {
    const entry = [...jobs].find(([, state]) => ['complete', 'failed', 'cancelled'].includes(state));
    if (!entry) return;
    fetchingJob = true;
    const [job] = entry, privateRun = incognito;
    try {
      const result = await api(`/api/swarm/jobs/${encodeURIComponent(job)}/result?session_id=${encodeURIComponent(id)}&incognito=${privateRun}`);
      if (id !== session || busy) return;
      if (privateRun && incognito && privateId === id && typeof result.response === 'string') {
        if (!privateMessages.some(item => item.jobId === job)) {
          const message = {role: 'assistant', content: result.response, rendered_content: result.rendered_content, jobId: job};
          privateMessages.push(message); appendMessage(message); el('welcome').hidden = true;
        }
      } else if (!privateRun && !incognito && activeId === id) {
        await selectSession(id, true);
      }
      jobs.delete(job);
    } catch (_) { if (id === session) jobs.delete(job); }
    finally { fetchingJob = false; }
  }
  timer = setInterval(poll, 500);
  window.addEventListener('pagehide', () => { clearInterval(timer); controller?.abort(); controller = null; session = null; clear(); resetSynthesis(); jobs.clear(); consensusBadge?.remove(); consensusBadge = null; });
  window.addEventListener('pageshow', () => { clearInterval(timer); timer = setInterval(poll, 500); });
})();
