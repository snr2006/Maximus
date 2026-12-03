/* Fixed-size telemetry contracts shared by the HUD. No chat text or storage. */
(() => {
  'use strict';
  const count = value => Number.isInteger(value) && value >= 0 && value <= 256;
  const unit = value => Number.isFinite(value) && value >= 0 && value <= 1;
  window.MaximusTelemetry = Object.freeze({
    maxBytes: 8192,
    withinBudget(value) {
      return typeof value === 'string' && value.length <= 8192 && new TextEncoder().encode(value).byteLength <= 8192;
    },
    swarm(state) {
      if (!state || !['idle','running','complete','partial','failed','cancelled','timed_out'].includes(state.state) || !count(state.total ?? 0)) return null;
      const total = state.total ?? 0;
      const completed = state.completed ?? (unit(state.progress) ? Math.round(total * state.progress) : 0);
      if (!count(completed) || !count(state.active ?? 0) || completed > total || (state.aligned !== undefined && !count(state.aligned))) return null;
      return {state: state.state, total, completed, active: Math.min(state.active || 0, total - completed),
        aligned: Math.min(state.aligned || 0, completed), progress: total ? completed / total : 0};
    },
    replay(state) {
      if (!state || !['predicted','scored','complete'].includes(state.state) ||
          !/^(baseline|nexus-[a-f0-9]{16})$/.test(state.timeline)) return null;
      for (const key of ['predicted','actual','divergence_delta']) {
        const value = state[key];
        if (value != null && !(Number.isFinite(value) && Math.abs(value) <= 2e100) &&
            !(key !== 'divergence_delta' && typeof value === 'string' && value.length <= 64)) return null;
      }
      if (state.drift != null && !unit(state.drift)) return null;
      if (state.agent_count !== undefined && !count(state.agent_count)) return null;
      return {state: state.state, timeline: state.timeline, predicted: state.predicted ?? null,
        actual: state.actual ?? null, divergence_delta: state.divergence_delta ?? null, drift: state.drift ?? 0,
        agent_count: state.agent_count || 0,
        run_id: typeof state.run_id === 'string' && /^[a-f0-9]{32}$/.test(state.run_id) ? state.run_id : '',
        decision_timestamp: typeof state.decision_timestamp === 'string' ? state.decision_timestamp.slice(0, 40) : '',
        sequence: Number.isInteger(state.sequence) && state.sequence >= 0 && state.sequence <= 100000 ? state.sequence : 0};
    }
  });
})();
