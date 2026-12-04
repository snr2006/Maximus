"""Seeded, bounded reference forecasts for unavailable or slow local inference."""
import math

from core.backtest import consensus
from core.live_replay import digest, persona_seed
from core.replay_agents import predict_batch


def reference_report(envelope, configuration, weights, reason, reliability=None, *, signal=None, seed=None):
    rows = envelope.structured_data or []
    fields = sorted({key for row in rows for key, value in row.items()
                     if type(value) in (int, float) and math.isfinite(value) and abs(value) < 1e50})
    # Stable choice, disclosed in provenance; never infer an unknown target.
    signal = signal if signal in fields else next((key for key in ('value', 'price', 'demand', 'inventory') if key in fields),
                                                 fields[0] if fields else 'value')
    usable = [row for row in rows if type(row.get(signal)) in (int, float) and abs(row[signal]) < 1e50]
    view = dict(signal_field=signal, history=[{'features': row} for row in usable[:-1]],
                observation=usable[-1] if usable else {}, graph={'nodes': []})
    # A paired comparison passes one seed so every branch shares its random draws; otherwise it follows the inputs.
    seed = int(digest([envelope.question, rows])[:8], 16) if seed is None else seed
    personas = sorted(configuration.agents, key=lambda item: item.id)
    agents = [dict(strategy=agent.regression_strategy, window=agent.window,
                   confidence=min(.35, agent.confidence),
                   seed=persona_seed(seed, 'reference', 0, agent.id)) for agent in personas]
    forecasts = []
    for offset in range(0, 256, 16):
        forecasts.extend(predict_batch(view, agents[offset:offset+16]))
    credibility = [weights.get(agent.id, .5) for agent in personas]
    multipliers = None if reliability is None else [reliability.get(agent.id, 1.) for agent in personas]
    chosen = [index for index, weight in enumerate(credibility) if weight > 0]
    eligible = [(forecasts[index], credibility[index]) for index in chosen]
    numeric = consensus([forecast for forecast, _ in eligible], 'regression', [weight for _, weight in eligible],
                        None if multipliers is None else [multipliers[index] for index in chosen])
    results = []
    for position_index, (agent, predictor, forecast, weight) in enumerate(zip(personas, agents, forecasts, credibility)):
        value, confidence = forecast
        multiplier = 1. if multipliers is None else multipliers[position_index]
        position = 'uncertain'
        if value is not None and not math.isclose(value, usable[-1][signal], abs_tol=1e-12):
            position = 'support' if value > usable[-1][signal] else 'oppose'
        summary = (f'{predictor["strategy"]} reference for {signal}: {value:.6g}. Uncalibrated baseline.'
                   if value is not None else 'Insufficient numeric observations; no prediction is justified.')
        results.append(dict(id=agent.id, role=agent.role_label, focus=agent.focus, seed=predictor['seed'],
            input_digest=digest([view, predictor]), attempt_digests=[], credibility_weight=weight,
            vote_weight=weight*multiplier*confidence, prediction=value,
            assessment=dict(position=position, confidence=confidence, summary=summary, risks=[]),
            **({} if multipliers is None else {'reliability_multiplier': multiplier})))
    votes = {position: math.fsum(row['vote_weight'] for row in results if row['assessment']['position'] == position)
             for position in ('support', 'oppose', 'uncertain')}
    total = math.fsum(votes.values())
    leaders = [key for key, weight in votes.items() if total and weight == max(votes.values())]
    share = max(votes.values()) / total if total else None
    agreement = dict(position=leaders[0] if len(leaders) == 1 else 'uncertain', weighted_votes=votes,
        winning_share=share, tied=len(leaders) > 1, participation=numeric['valid_agents']/256, coverage=1.,
        divergence=1-share if share is not None else None, numeric=numeric)
    provenance = dict(envelope.provenance, cutoff=envelope.as_of, signal_field=signal,
                      predictor='reference-v2', reason=reason, input_digest=digest([envelope.question, rows]),
                      confidence_note='Reference confidence is not measured forecast accuracy')
    key = digest([configuration.sha256, provenance, agents, credibility, envelope.incognito]
                 + ([] if multipliers is None else ['reliability-v1', multipliers]))
    return dict(schema_version=1, kind='swarm_simulation', status='complete', pack=configuration.metadata(),
        incognito=envelope.incognito, brief=envelope.question[:2400], model='deterministic-reference-v2',
        model_digest=digest('reference-v2'), replay_source='deterministic_baseline', request_key=key,
        agent_count=256, completed_agents=256, failed_agents=0, consensus=agreement, results=results,
        provenance=provenance, metrics={'quality_pass_rate':1., 'elapsed_seconds':0.})
