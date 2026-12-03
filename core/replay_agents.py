"""Versioned deterministic reference predictors, executed only in Phase 21 workers.

No dynamic code, model, wall clock, files or graph/database handles are accepted.
These baselines measure replay mechanics; they are not claims of predictive skill.
"""
from collections import Counter
import math
import random


def predict_batch(view, agents):
    outputs = []
    for agent in agents:
        values = [row['features'].get(view['signal_field']) for row in view['history']]
        values.append(view['observation'].get(view['signal_field']))
        values = [value for value in values if value is not None][-agent['window']:]
        if agent['strategy'] == 'graph':
            values = [node['properties'].get(view['signal_field']) for node in view['graph']['nodes']
                      if node['id'] == agent['graph_node']]
            values = [value for value in values if value is not None]
        if not values:
            outputs.append([None, 0.0])
            continue
        if agent['strategy'] in ('last', 'graph'):
            prediction = values[-1]
        elif agent['strategy'] == 'majority':
            counts = Counter(values)
            prediction = min(counts, key=lambda value: (-counts[value], value))
        else:
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
                raise ValueError('Numeric predictor requires numeric observations')
            if agent['strategy'] == 'mean':
                rng = random.Random(agent['seed'])
                sampled = rng.choices(values, k=len(values))
                prediction = math.fsum(value / len(sampled) for value in sampled)
            else:  # Linear extrapolation by one observation, never a future timestamp.
                center = (len(values) - 1) / 2
                mean = math.fsum(value / len(values) for value in values)
                denominator = math.fsum((index - center) ** 2 for index in range(len(values)))
                slope = (math.fsum((index - center) * (value - mean)
                                  for index, value in enumerate(values)) / denominator
                         if denominator else 0)
                prediction = mean + slope * (len(values) - center)
        outputs.append([prediction, agent['confidence']])
    return outputs
