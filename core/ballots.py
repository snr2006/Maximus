"""Deterministic ballot requests and local schema validation for industry packs."""
import json
from core.ingestion import canonical


INSTRUCTION = ('Evaluate the supplied proposal from the assigned role. Use only supplied evidence. '
               'Give a rationale of at most 12 words. Confidence is a fraction from 0 to 1 in steps of 0.05. '
               'If evidence is insufficient vote uncertain. Never call tools or execute actions.')
SCHEMA = {'type': 'object', 'additionalProperties': False,
          'properties': {'stance': {'type': 'string', 'enum': ['support', 'oppose', 'uncertain']},
                         'confidence': {'type': 'number', 'enum': [n/20 for n in range(21)]},
                         'rationale': {'type': 'string', 'minLength': 1, 'maxLength': 144}},
          'required': ['stance', 'confidence', 'rationale']}


def task(prompt, agent, guidance):
    def clip(text, limit):
        # The model sees serialized JSON, including expansion of control
        # characters and quotes. Bound that representation on UTF-8 boundaries.
        if len(canonical(text).encode()) <= limit:
            return text
        low, high = 0, min(len(text)//2, limit//2)
        while low < high:
            size = (low + high + 1)//2
            candidate = text[:size] + ' […] ' + text[-size:]
            if len(canonical(candidate).encode()) <= limit:
                low = size
            else:
                high = size - 1
        return text[:low] + ' […] ' + (text[-low:] if low else '')
    context = {'brief': clip(prompt, 1600), 'persona': agent.id, 'role': agent.role_label,
               'mandate': clip(agent.mandate, 350), 'focus': clip(agent.focus, 240),
               'pack_guidance': clip(guidance, 350)}
    return 'Evaluate this brief. Return stance, confidence and a one-sentence rationale. Context:\n' + canonical(context)


REPAIR = 'The previous ballot was invalid. Use a fractional confidence such as 0.65 and a short nonempty rationale. '


def request(text, model, seed):
    return {'model': model, 'stream': False, 'format': SCHEMA, 'messages': [
        {'role': 'system', 'content': INSTRUCTION}, {'role': 'user', 'content': text}],
        'options': {'num_ctx': 4096, 'num_predict': 96, 'seed': seed, 'temperature': 0., 'top_p': 1.}}


def validate(raw):
    if not isinstance(raw, str) or len(raw.encode()) > 4000:
        raise ValueError('Invalid ballot size')
    ballot = json.loads(raw)
    if isinstance(ballot, dict) and set(ballot) == {'stance','confidence','rationale'}:
        ballot = dict(position=ballot['stance'], confidence=ballot['confidence'], summary=ballot['rationale'], risks=[])
    if (not isinstance(ballot, dict) or set(ballot) != {'position','confidence','summary','risks'}
            or ballot['position'] not in ('support', 'oppose', 'uncertain')
            or type(ballot['confidence']) not in (int, float) or not 0 <= ballot['confidence'] <= 1
            or not isinstance(ballot['summary'], str) or not 1 <= len(ballot['summary'].strip()) <= 1600
            or not isinstance(ballot['risks'], list) or len(ballot['risks']) > 6
            or any(not isinstance(r, str) or not 1 <= len(r.strip()) <= 240 for r in ballot['risks'])):
        raise ValueError('Invalid ballot')
    return ballot
