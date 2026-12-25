"""Deterministic ballot requests and local schema validation for industry packs.

Two formats. The original one is the default and is used by Lead Persona, Stress Test and every other caller. The
facts-first one is used only inside ``with facts_first():``, which only a search-bar pack run and its preview enter: a
persona names the fact it relies on, gives its reason, and votes last (docs/persona-vote-findings.md, "Facts first").
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

from core.calculator import HEADING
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
    if (known := _FACTS_FIRST.get()) is not None:
        return _facts_task(prompt, agent, guidance, known)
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
    if _FACTS_FIRST.get() is not None:
        return _facts_request(text, model, seed)
    return {'model': model, 'stream': False, 'format': SCHEMA, 'messages': [
        {'role': 'system', 'content': INSTRUCTION}, {'role': 'user', 'content': text}],
        'options': {'num_ctx': 4096, 'num_predict': 96, 'seed': seed, 'temperature': 0., 'top_p': 1.}}


def validate(raw):
    if not isinstance(raw, str) or len(raw.encode()) > 4000:
        raise ValueError('Invalid ballot size')
    ballot = json.loads(raw)
    if (known := _FACTS_FIRST.get()) is not None:
        return _facts_ballot(ballot, known)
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


# ---- facts first: only for search-bar pack runs. The wording is the tested one; change it only with a new measurement.

_FACTS_FIRST = ContextVar('facts_first', default=None)     # the fact and data labels a ballot may name, or None for the original format
STANCES = {'right': 'support', 'wrong': 'oppose', 'cannot tell': 'uncertain'}
PRIORITY = {'logistics': 'no day without stock',
            'climate': 'a plan that still works if things go worse than expected',
            'procurement': 'no extra cost without a real need',
            'quant': 'exactly what the numbers show, nothing more',
            'risk': 'avoiding a loss',
            'macro': 'the direction over the whole period',
            'compliance': 'following a stated rule to the letter',
            'red_team': 'finding where the plan would fail',
            'threat_intel': 'what the evidence really proves',
            'geopolitical': 'not depending on others when supplies run short'}
FACTS_INSTRUCTION = '''You are one member of a panel. You get data, calculated facts and one statement. The calculated facts are correct.
Decide whether the statement is right or wrong:
- A statement about what is or will be: it is right if the facts agree with it and wrong if they do not.
- A statement about doing something: it is right if a rule you were given says so, or if it solves a problem that the facts show, such as a shortage. It is wrong if the rule says otherwise, or if there is no problem to solve: having even more than enough is not worth paying or changing for.
- "Cannot tell" only when none of the facts or data says anything about the statement.
Right and wrong are equally good answers. Do not lean to caution or to change.
A rule about the last value uses the line marked "last", not the highest or lowest one.
There is a shortage only if something runs out before the wait is over. If any of it is left at the end, there is no shortage.
Answer in this order: the one fact or data line that decides it; the reason in at most 20 words, which says what that line shows; what that means for the statement, in at most 15 words; then whether the statement is right. The answer must follow from that. Use only the numbers you were given.
Your priority decides what you look at first. It never changes what the facts say.'''
ROOM = 2600         # bytes for the data and facts; above this a table keeps its short form, so a request always fits num_ctx
_DATA = re.compile(r'Data(?: \((?:oldest first, (all|newest) (\d+) of (\d+) rows|([^()]*))\))?:')


@contextmanager
def facts_first():
    """Everything started inside this block builds and reads facts-first ballots. Code outside it is not affected."""
    token = _FACTS_FIRST.set(set())
    try:
        yield
    finally:
        _FACTS_FIRST.reset(token)


def _rows(head, lines, trimmed):
    """Table rows as "last, 2026-03-05: price 84 USD", so that "the last price" cannot be mistaken for the highest one."""
    names = [re.sub(r'^(.*?) \((.*)\)$', r'\1 {} \2', name) for name in head.split(' | ')[1:]]
    table = [line.split(' | ') for line in lines]
    days = [cells[0][:10] for cells in table]
    if not all(re.fullmatch(r'\d{4}-\d\d-\d\d', day) for day in days) or any(a >= b for a, b in zip(days, days[1:])):
        days = [cells[0] for cells in table]                # several rows on one day, time zones or another notation: keep it all
    where = [('last, ' if at == len(table) - 1 else ('first shown, ' if trimmed else 'first, ') if at == 0 else '') for at in range(len(table))]
    full = [f'{place}{day}: ' + ', '.join(name.replace('{}', cell, 1) for name, cell in zip(names, cells[1:])) for place, day, cells in zip(where, days, table)]
    return full, [place + line for place, line in zip(where, lines)]


def _facts_task(prompt, agent, guidance, known):
    lines = prompt.split('\n')
    # A brief may hold lines like ours. The last data line is ours, and only a facts heading after it is: typed words never become facts.
    start = max(at for at, line in enumerate(lines) if _DATA.fullmatch(line))
    end = next((at for at in range(start, len(lines)) if lines[at] == HEADING), len(lines))
    header = _DATA.fullmatch(lines[start])
    statement = lines[0].split(': ', 1)[1]
    note = ' '.join(line for line in lines[1:start] if line != 'Situation:')
    data, facts = lines[start + 1:end], [f'F{at}: {line[2:]}' for at, line in enumerate(lines[end + 1:], 1)]
    title, columns = 'Data:', []
    if header[1]:
        full, short = _rows(data[0], data[1:], header[1] != 'all')
        if header[1] != 'all':
            title = f'Data (newest {header[2]} of {header[3]} rows):'
        if len('\n'.join(full + facts).encode()) <= ROOM:
            data = full
        else:
            columns, data = [f'Columns: {data[0]}'], short
    else:
        title = f'Data ({header[4]}):' if header[4] else title
        data = [line[2:] for line in data]
    data = [f'D{at}: {line}' for at, line in enumerate(data, 1)]
    known.update(line.split(':', 1)[0] for line in data + facts)
    shared = [f'Given: {note}'] * bool(note) + [title] + columns + data + ['Calculated facts:'] * bool(facts) + facts
    priority = f'Your priority: {PRIORITY[agent.role]}. ' if agent.role in PRIORITY else ''
    return '\n'.join(shared) + (f'\n\nStatement: {statement}\n\nPack guidance: {guidance}\n\nYou are: {agent.role_label}. {agent.mandate}\n'
                               f'{priority}You look first at: {agent.focus}.\n\nIs this statement right or wrong: {statement}')


def _facts_request(text, model, seed):
    labels = re.findall(r'^([DF]\d+): ', text.split('\n\nStatement: ', 1)[0], re.M)
    fields = {'fact': {'type': 'string', 'enum': labels}, 'reason': {'type': 'string', 'minLength': 1, 'maxLength': 200},
              'so_the_statement': {'type': 'string', 'minLength': 1, 'maxLength': 140}, 'the_statement_is': {'type': 'string', 'enum': list(STANCES)},
              'confidence': SCHEMA['properties']['confidence']}
    return {'model': model, 'stream': False, 'format': {'type': 'object', 'additionalProperties': False, 'properties': fields, 'required': list(fields)},
            'messages': [{'role': 'system', 'content': FACTS_INSTRUCTION}, {'role': 'user', 'content': text}],
            'options': {'num_ctx': 4096, 'num_predict': 160, 'seed': seed, 'temperature': 0., 'top_p': 1.}}


def _facts_ballot(ballot, known):
    if (not isinstance(ballot, dict) or set(ballot) != {'fact', 'reason', 'so_the_statement', 'the_statement_is', 'confidence'}
            or not isinstance(ballot['fact'], str) or ballot['fact'] not in known                              # it must rely on a line it was given
            or not isinstance(ballot['the_statement_is'], str) or ballot['the_statement_is'] not in STANCES
            or not isinstance(ballot['so_the_statement'], str)
            or type(ballot['confidence']) not in (int, float) or not 0 <= ballot['confidence'] <= 1
            or not isinstance(ballot['reason'], str) or not 1 <= len(ballot['reason'].strip()) <= 200):
        raise ValueError('Invalid ballot')
    return {'position': STANCES[ballot['the_statement_is']], 'confidence': ballot['confidence'], 'summary': ballot['reason'], 'risks': []}
