"""One entrance for the three things a pack can do: a vote, a What if, and a suggested plan.

``core.pack_modes`` decides from the typed words, and the card can change it with one tap. A vote is handed on untouched to
``core.seed_files``, ``core.seed_input``, ``core.corrections`` and ``core.pack_runs``. For the other two, the request beside the
data (``tool``) travels with the fields: the page sends both back, and both are checked again each time. Reading, previewing
and correcting start nothing.
"""
import re

from core import corrections, pack_modes, pack_runs, seed_files, seed_input, suggest_plan, what_if
from utils.seed_readers import SeedError, detect

TOOLS = {'what_if': what_if, 'plan': suggest_plan}
_AS = r"(?:(?:please|ok(?:ay)?|no(?=\s*,)|actually|let's|just|only|instead)[\s,]+)*(?:(?:do|run|make|turn|switch|change|go|i\s+want)\s+(?:(?:it|this|that)\s+)?(?:(?:in)?to\s+)?an?\s+|(?:an?\s+)?)"
NAMED = {mode: re.compile(rf"{_AS}{words}(?:\s+(?:instead|please|now|run))*[\s.!]*", re.I) for mode, words in (('what_if', r'what[\s-]*if'), ('plan', 'plan'))}
_NO_NUMBER = r'what[\s-]*if(?:(?!\b(?:doubl|halv|tripl))[^|\d])*'          # nothing but a table can hold the change, and a table cannot be read as one
NO_MORE = {mode: re.compile(rf"(?:please\s+)?(?:cancel|stop|drop|remove|forget|no)\s+(?:(?:the|this|a)\s+)?{words}[\s.!]*", re.I) for mode, words in (('what_if', r'what[\s-]*if'), ('plan', 'plan'))}
JUST_VOTE = re.compile(r"(?:(?:please|ok(?:ay)?|no(?=\s*,)|actually|let's|let\s+them|just|only|do|run|make\s+it|back\s+to|go\s+back\s+to|change\s+(?:it\s+)?to|switch\s+(?:it\s+)?to|i\s+(?:only\s+|just\s+)?want)[\s,]+)*(?:(?:an?|the)\s+)?(?:normal\s+|plain\s+|simple\s+)?vote(?:\s+(?:instead|only|please|now))*[\s.!]*", re.I)


def _of(tool):
    """The module for this tool, or None for a vote."""
    if tool is None:
        return None
    mode = tool.get('mode') if isinstance(tool, dict) else None
    module = TOOLS.get(mode) if isinstance(mode, str) else None
    if module is None:
        raise SeedError('The review card is out of date. Review the data again.')
    return module


def _typed(payload):
    """(the user's own words, the table typed with them). A file, CSV or JSON is data and never chooses anything."""
    text = payload.get('text', '')
    if not isinstance(text, str):
        raise SeedError('Type or paste your data, or attach a file.')
    if payload.get('file') is not None:
        return text, ''
    words, table = seed_files._embedded(text)
    if table:
        return words, table
    return (text, '') if detect(text.encode('utf-8', 'surrogatepass')) == 'text' else ('', text)


def read(payload):
    """What was typed or attached -> the card, or ``{'choose': ...}`` when a sheet, or what to do, has to be picked first."""
    mode, payload = payload.get('mode', ''), {key: value for key, value in payload.items() if key != 'mode'}
    if mode not in ('', *pack_modes.MODES):
        raise SeedError('Choose a vote, a What if or a plan.')
    seed_input.find_pack(payload.get('pack'))
    words, table = _typed(payload)
    if not mode:
        chosen = pack_modes.choose(words)
        mode = chosen['mode']
        if not mode:
            return {'choose': {'question': 'What should Maximus do with this?', 'hint': 'Your words fit more than one. Nothing runs before you approve the next list.', 'modes': chosen['options']}}
    if mode == 'vote':
        return seed_files.read(payload)
    if mode == 'plan':
        suggest_plan.known(payload['pack'])                    # said at once, before a model reads anything
    before = payload['text'].replace('\r\n', '\n').replace('\r', '\n').partition(table)[0] if table and words else ''
    if mode == 'what_if' and (re.search(_NO_NUMBER + r'\n\s*\|[^\n]*\|', words, re.I) or re.search(_NO_NUMBER + r'\Z', before, re.I)):
        raise SeedError('The change for a What if cannot be a table. Type it with its number, for example “What if the delay is 10 days?”')
    rest, asked = pack_modes.take(words, mode)
    text = '\n'.join(filter(None, (rest, table)))
    if not text.strip() and payload.get('file') is None:
        raise SeedError('No numbers were found that can be used. Add your data: type the figures, for example "Stock: 60 days", or attach a file.')
    result = seed_files.read(dict(payload, text=text))
    if 'choose' in result:
        return result
    tool = TOOLS[mode].start(asked)
    if mode == 'plan' and result['fields']['question'].casefold() in tool['question'].casefold():
        result['fields']['question'] = ''                      # it stayed with the data for its numbers; it is not a second question
    if lost := pack_modes.unused(words, rest, asked):
        result['fields']['left_out'] = seed_files._limited([{'item': f'The number {number} in your question', 'reason': 'it is not one of the figures. Add it under Details if it matters'} for number in lost] + result['fields']['left_out'])
    if mode == 'what_if':
        result['fields']['left_out'] = what_if.not_used(result['fields'], tool['several'], tool['several'])
    body = dict(TOOLS[mode].prepare(result['fields'], tool), source=result['source'])
    if mode == 'what_if' and (body['asking'] or {}).get('field') == 'statement':
        body['asking'] = result['asking']                      # it also offers the user's own words
    return body


def preview(fields, tool=None):
    module = _of(tool)
    return seed_input.prepare(fields) if module is None else module.prepare(fields, tool)


def correct(payload):
    """What is typed while the card is open: another request, or a correction for the one on the card."""
    fields, tool, text = payload.get('fields'), payload.get('tool'), payload.get('text')
    module = _of(tool)
    if module is suggest_plan and (answer := suggest_plan.new_lead(fields, tool, text)):          # "let the climate analyst write the plan"
        return answer
    if isinstance(text, str) and len(text) <= corrections.MAX_TEXT and (other := _other_request(fields, tool, text)):
        return other
    if module is None:
        return corrections.read({'fields': fields, 'text': text})
    answer = module.correct(fields, tool, text)
    if answer['kind'] == 'answer' and 'about 40 minutes' in answer['text']:
        answer = dict(answer, text=answer['text'].replace('about 40 minutes', f'about {pack_modes.MINUTES[tool["mode"]]} minutes'))
    return answer


def _change(value, note):
    return {'kind': 'change', 'edits': [{'field': 'tool', 'value': value}], 'changes': [], 'note': f'{note} Type “undo” to go back.'}


def _other_request(fields, tool, text):
    """Words that plainly ask for one of the three, typed on the card. Nothing runs from here; "undo" takes it back."""
    now = 'vote' if tool is None else tool['mode']
    if now != 'vote' and (JUST_VOTE.fullmatch(text.strip()) or NO_MORE[now].fullmatch(text.strip())):
        return _change(None, 'This is a vote now.')
    if named := next((mode for mode, words in NAMED.items() if mode != now and words.fullmatch(text.strip())), None):
        return _change(TOOLS[named].start([]), f'This is {"a What if" if named == "what_if" else "a plan"} now.')
    mode = pack_modes.choose(text)['mode']
    if mode not in TOOLS:
        return None
    rest, asked = pack_modes.take(text, mode)
    # "How do I change the stock?" and "What if I made a mistake?" are about the card, and are answered as before.
    if not asked or not (pack_modes.asks_for_a_plan(text, now == 'plan') if mode == 'plan' else what_if.names_a_change(fields, asked)):
        return None
    if now == mode:
        return TOOLS[mode].again(fields, tool, asked) if not rest else None
    change = _change(TOOLS[mode].start(asked), f'This is {"a What if" if mode == "what_if" else "a plan"} now.')
    if rest:                                                   # more was typed than the request, so it is confirmed
        return {'kind': 'ask', 'question': f'Change this to {"a What if" if mode == "what_if" else "a plan"}?', 'hint': f'“{rest[:120]}” will not be used.',
                'options': [dict(change, label='Yes, change it')]}
    return change


async def run(prepared, pack, **options):
    module = _of(prepared.get('tool'))
    return await (pack_runs.execute if module is None else module.run)(prepared, pack, **options)


def chat_summary(doc):
    return (TOOLS[doc['mode']] if 'mode' in doc else pack_runs).chat_summary(doc)
