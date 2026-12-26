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
_TO = r"(?:(?:please|ok(?:ay)?|no|actually|let's|just|only|do|run|make|it|this|that|change|switch|turn|go|back|to|into|i|want|instead|as)[\s,]+)*(?:(?:an?|the)\s+)?"
NAMED = {'what_if': re.compile(_TO + r"what[\s-]*if(?:\s+(?:instead|please|now|run))*[\s.!]*", re.I),
         'plan': re.compile(_TO + r"plan(?:\s+(?:instead|please|now))*[\s.!]*", re.I)}
NO_MORE = re.compile(r"(?:please\s+)?(?:cancel|stop|drop|remove|forget|no)\s+(?:(?:the|this|a)\s+)?(?:what[\s-]*if|plan)[\s.!]*", re.I)
_TABLE_ROW = re.compile(r'[^\n|]*\|[^\n]*\|[^\n]*|\s*\|?[\s:|-]*-{3}[\s:|-]*')
JUST_VOTE = re.compile(r"(?:(?:please|ok(?:ay)?|no|actually|let's|let\s+them|just|only|do|run|make\s+it|back\s+to|go\s+back\s+to|change\s+(?:it\s+)?to|switch\s+(?:it\s+)?to|i\s+(?:only\s+|just\s+)?want)[\s,]+)*(?:(?:an?|the)\s+)?(?:normal\s+|plain\s+|simple\s+)?vote(?:\s+(?:instead|only|please|now))*[\s.!]*", re.I)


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
    if detect(text.encode('utf-8', 'surrogatepass')) != 'text':
        return '', text
    lines = text.split('\n')                                    # the rows of a table with "|" are data too
    rows = [line for line in lines if _TABLE_ROW.fullmatch(line)]
    return ('\n'.join(line for line in lines if not _TABLE_ROW.fullmatch(line)), '\n'.join(rows)) if len(rows) > 1 else (text, '')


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
    if JUST_VOTE.fullmatch(text.strip()) or NO_MORE.fullmatch(text.strip()):
        return _change(None, 'This is a vote now.') if now != 'vote' else {'kind': 'answer', 'text': f'This is a vote already. {corrections.NOTHING}'}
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
