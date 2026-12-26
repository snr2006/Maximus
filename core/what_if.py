"""What if: the same decision voted on twice, once on today's figures and once with the change the user typed.

The state is today's approved fields plus a short list of changes (figure, row, value). The What if fields are always built
from both, so a correction to today's figures reaches both halves and nothing else can differ. The change is read by
``core.corrections``, the same plain code that reads a typed correction: a figure, number or unit that is not plain is asked
about, and a value the user never gave for "now" is asked for. Each half is one normal pack run (``pack_runs.ask``).
"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import re

from core import corrections, pack_runs, plain_words, seed_files, seed_input
from core.calculator import show
from core.live_replay import digest
from core.pack_modes import CONTROLS
from core.plain_words import label, phrase
from utils import pack_ledger
from utils.seed_readers import SeedError

MAX_SAID = 300
MAX_CHANGES = 16
MAX_SEVERAL = 8
MAX_REASONS = 3
MAX_ROWS_SHOWN = 6
EXAMPLE = {'supply_chain': 'For example: the supplier is 10 days late', 'finance': 'For example: the last price is 90', 'defense': 'For example: the disruption lasts 40 days'}
HALVES = ('now', 'what_if')
SAME_UNIT = 'Use the same unit as now.'

# "What if sales rose to 300": the same words a correction uses. Growth without "to" stays a difference, which is asked about.
_UP, _DOWN = r'(?:rises?|rose|grows?|grew|jumps?|jumped|climbs?|climbed|increases?|increased|go(?:es)?\s+up|went\s+up)', r'(?:drops?|dropped|falls?|fell|shrinks?|shrank|declines?|declined|decreases?|decreased|reduces?|go(?:es)?\s+down|went\s+down)'
WORDING = ((re.compile(r'\b(?:lasts|lasted|last(?=\s+(?:for\s+)?\d)|(?:continues?|goes\s+on)\s+for|being)\b', re.I), 'is'), (re.compile(r'\b(?:was|were|would\s+be|will\s+be|becomes?|became|gets?|got|(?:turns?|turned)\s+out\s+to\s+be)\b', re.I), 'is'),
           (re.compile(r'\bhad\b', re.I), 'have'),
           (re.compile(rf'\b(?:{_UP}|{_DOWN}|changes?|changed|go(?:es)?|went|moves?|moved)\s+to\s+(?=[$€£¥₹]?\s?\d)', re.I), 'is '),
           (re.compile(r'\b(?:doubles?|doubled)\b', re.I), 'increase by 100%'), (re.compile(r'\b(?:triples?|tripled)\b', re.I), 'increase by 200%'),
           (re.compile(r'\b(?:halves?|halved)\b', re.I), 'decrease by 50%'),
           (re.compile(rf'\b{_UP}\b', re.I), 'increase'), (re.compile(rf'\b{_DOWN}\b', re.I), 'decrease'))


def shape(tool):
    """Strict schema for the What if part coming back from the card; returns a clean copy."""
    stale = SeedError('The review card is out of date. Review the data again.')
    if (not isinstance(tool, dict) or set(tool) != {'mode', 'said', 'several', 'pick', 'changes'} or tool['mode'] != 'what_if'
            or not isinstance(tool['changes'], list) or len(tool['changes']) > MAX_CHANGES or not isinstance(tool['several'], list) or len(tool['several']) > MAX_SEVERAL):
        raise stale
    for part, limit in ((tool['said'], MAX_SAID), (tool['pick'], 64), *((part, MAX_SAID) for part in tool['several'])):
        if not isinstance(part, str) or len(part) > limit or any(ord(char) < 32 and char not in '\n\t' for char in part):
            raise SeedError(f'Describe the change in at most {MAX_SAID} characters.')
    for change in tool['changes']:
        if (not isinstance(change, dict) or set(change) != {'row', 'name', 'value', 'unit'} or type(change['row']) is not int or not 0 <= change['row'] < seed_input.MAX_ROWS
                or any(not isinstance(change[key], str) or len(change[key]) > 64 for key in ('name', 'value', 'unit'))):
            raise stale
    places = [(change['row'], change['name']) for change in tool['changes']]
    if len(set(places)) != len(places):
        raise stale
    return {'mode': 'what_if', 'said': ' '.join(tool['said'].split()), 'several': [' '.join(part.split()) for part in tool['several']], 'pick': tool['pick'].strip(), 'changes': [dict(change) for change in tool['changes']]}


def new(said='', changes=(), several=(), pick=''):
    return {'mode': 'what_if', 'said': said if len(said) <= MAX_SAID else '', 'several': [part for part in several if len(part) <= MAX_SAID][:MAX_SEVERAL], 'pick': pick, 'changes': list(changes)}


def start(asked):
    """The What if part for what was typed: one supposed change, or several, which are asked about."""
    if len(asked) > MAX_SEVERAL or any(len(text) > MAX_SAID for text in asked):
        raise SeedError(f'A What if can have at most {MAX_SEVERAL} changes of {MAX_SAID} characters each. You typed {len(asked)}. Leave some out or make them shorter.')
    return new(asked[0]) if len(asked) == 1 else new(several=asked)


def _index(fields, name):
    return next((at for at, metric in enumerate(fields['metrics']) if metric['use'] and metric['name'] == name), None)


def changed(fields, changes):
    """Today's fields with the changes made, or None when a changed figure or row is no longer in use, or has another unit."""
    fields = deepcopy(fields)
    for change in changes:
        at = _index(fields, change['name'])
        if at is None or change['row'] >= len(fields['rows']) or not fields['rows'][change['row']]['use'] or fields['metrics'][at]['unit'] != change['unit']:
            return None
        fields['rows'][change['row']]['values'][at] = change['value']
    return fields


def split(fields, edits):
    """A correction's edits as (today's fields, changes): what they change goes to the What if, and a figure that was not on
    the list is added to today's fields without a value. None when they touch anything but values."""
    after = corrections.applied(fields, edits)
    if any(after[key] != fields[key] for key in after if key not in ('metrics', 'rows')) or [row['use'] for row in after['rows']] != [row['use'] for row in fields['rows']]:
        return None
    before, changes = {metric['name']: at for at, metric in enumerate(fields['metrics'])}, []
    today = deepcopy(after)
    for at, metric in enumerate(after['metrics']):
        old = before.get(metric['name'])
        if old is not None and (fields['metrics'][old]['unit'] != metric['unit'] or fields['metrics'][old]['use'] and not metric['use']):
            return None
        for row, values in enumerate(after['rows']):
            now = fields['rows'][row]['values'][old] if old is not None else ''
            if values['values'][at] != now:
                changes.append({'row': row, 'name': metric['name'], 'value': values['values'][at], 'unit': metric['unit']})
            today['rows'][row]['values'][at] = now
    return (today, changes) if changes else None


def _edits(fields, today, tool):
    """What a button carries: today's lists only when they gained a figure, and the whole What if part."""
    return ([{'field': key, 'value': today[key]} for key in ('metrics', 'rows') if today[key] != fields[key]]) + [{'field': 'tool', 'value': tool}]


def _understood(fields, said, pick):
    """The same as ``_read_change``. A figure that is there twice, with one of them left out, is read as the one in use."""
    names = {metric['name'] for metric in fields['metrics'] if metric['use']}
    twice = [at for at, metric in enumerate(fields['metrics']) if not metric['use'] and metric['name'] in names]
    if not twice:
        return _read_change(fields, said, pick)
    real, fields = [metric['name'] for metric in fields['metrics']], deepcopy(fields)
    for at in twice:
        fields['metrics'][at]['name'] = f'left_out_{at}'

    def back(today):
        today = deepcopy(today)
        for metric in today['metrics']:
            if metric['name'].startswith('left_out_'):
                metric['name'] = real[int(metric['name'].removeprefix('left_out_'))]
        return today
    found = _read_change(fields, said, pick)
    return (back(found[0]), found[1]) if len(found) == 2 else (*found[:2], [(text, back(today), changes) for text, today, changes in found[2]])


def _read_change(fields, said, pick):
    """(today, changes) when the words are plain, else (question, hint, [(label, today, changes)])."""
    text = said
    if (corrections.DATE.search(said) or corrections.ROW.search(said)) and (corrections.LAST.search(said) or corrections.FIRST.search(said)):
        return '', 'Name one day at a time, for example “the price on 2 March is 90”.', []
    if pick and re.fullmatch(r'[$€£¥₹]?\s?[+-]?\d[\d.,]*\s*[^\W\d]*[%]?(?:\s?(?:/|a|per)\s?day)?', said):
        text = f'{label(pick)} {said}'
    for pattern, words in WORDING:
        text = pattern.sub(words, text)
    answer = corrections.read({'fields': fields, 'text': text})
    if sum(row['use'] for row in fields['rows']) > 1 and (rows := _by_row(fields, text, answer, said)) is not None:
        return rows
    if answer['kind'] == 'change':
        if found := split(fields, answer['edits']):
            if any(change['name'].casefold() == 'backup_extra_cost' for change in found[1]) and not re.search(r'%|per\s?cent|backup|extra|surcharge|premium|\bmore\b|dearer|higher', said, re.I):
                value = phrase(found[1][-1]['value'], found[1][-1]['unit'])          # "the price is 90": of what, and in what?
                return f'Do you mean that the backup supplier costs {value} more?', '', [(f'Yes, {value} more', *found)]
            return found
        return '', SAME_UNIT, []
    if answer['kind'] == 'ask':
        options = [(option['label'], *found) for option in answer['options'] if (found := split(fields, option['edits']))]
        if len(options) == 1 and len(options[0][1]['metrics']) > len(fields['metrics']):
            # The figure is not on today's list. With a place for it there, the words are read again; its value now is asked for.
            again = corrections.read({'fields': options[0][1], 'text': text})
            if again['kind'] == 'change' and (found := split(options[0][1], again['edits'])):
                return found
        if options:
            return answer['question'], answer['hint'] or _other_money(options[0][1], options[0][2], said), options
        return '', SAME_UNIT if len(answer['options']) else answer['hint'], []
    return '', corrections.plain_reason(answer['text']) if answer['kind'] == 'answer' else '', []


def _by_row(fields, text, answer, said):
    """"What if the price drops 10%?" with several rows: the new value is worked out for each row, and the user picks one.
    None when the words are not about growth, so that they are read as usual."""
    percent = re.search(r'%|per\s?cent', text, re.I)
    grows = re.search(r'\b(?:(?P<up>increase)|(?P<down>decrease))\b', text, re.I) or percent and re.search(r'(?:%|per\s?cent)\s+(?:(?P<up>more|higher|dearer)|(?P<down>less|lower|cheaper|fewer))\b', text, re.I)
    if not (grows or percent):
        return None
    options = [answer] if answer['kind'] == 'change' else answer.get('options', [])
    places = {(int(match[1]), int(match[2])) for option in options for edit in option['edits'] if (match := re.fullmatch(r'rows\.(\d+)\.values\.(\d+)', edit['field']))}
    figures, numbers = {at for _, at in places}, re.findall(r'\d[\d,]*(?:\.\d+)?', corrections.ROW.sub(' ', corrections.DATE.sub(' ', text)))
    if len(figures) == 1 and fields['metrics'][next(iter(figures))]['unit'].casefold() in ('%', 'percent'):
        return None                                            # 30% is then the new value itself
    if len(figures) != 1 or len(numbers) != 1 or not grows or re.search(r"\bnot\b|n't\b", text, re.I):
        return '', 'Type the new number itself, for example “the last price is 90”.', []
    at, = figures
    metric, amount = fields['metrics'][at], Decimal(numbers[0].replace(',', ''))
    used = sorted((row for row, item in enumerate(fields['rows']) if item['use']), key=lambda row: (seed_input._moment(fields['rows'][row]['timestamp']) or 0, row))
    several = re.search(r'\b(?:first|last|latest|newest|oldest)\s+(?:\d+|two|three|four|five|six|few)\b', text, re.I)
    if corrections.DATE.search(text) or corrections.ROW.search(text):
        chosen = [row for row in used if row in {row for row, _ in places}]
    else:
        chosen = used if several else [used[-1]] if corrections.LAST.search(text) else [used[0]] if corrections.FIRST.search(text) else used
    found = []
    for row in chosen:
        value = fields['rows'][row]['values'][at]
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value):
            continue
        new_value = Decimal(value) + (Decimal(value) * amount / 100 if percent else amount) * (-1 if grows['down'] else 1)
        if new_value < 0 <= Decimal(value):
            continue                                           # a price or a stock below zero makes no sense
        change = {'row': row, 'name': metric['name'], 'value': show(new_value), 'unit': metric['unit']}
        found.append((f'{_where(fields, change)}: {phrase(value, metric["unit"])} → {phrase(change["value"], metric["unit"])}', deepcopy(fields), [change]))
    if not found:
        return '', 'That would be below zero. Type the new number itself.', []
    hint = f'Only that one row changes.{"" if len(found) <= MAX_ROWS_SHOWN else f" These are the newest {MAX_ROWS_SHOWN} rows. For another one, type its new number."}'
    return f'Which {label(metric["name"]).lower()} should change?', ' '.join(filter(None, (_other_money(fields, found[0][2], said), hint))), found[-MAX_ROWS_SHOWN:]


def _other_money(fields, changes, said):
    """Say it when the words hold another currency than the figure."""
    units = {change['unit'].casefold() for change in changes}
    wrote = [money for word, money in corrections.MONEY.items() if re.search(rf'(?<!\w){re.escape(word)}s?(?!\w)' if word.isalpha() or ' ' in word else re.escape(word), said, re.I)]
    wrote += [money for money in set(corrections.MONEY.values()) if re.search(rf'\b{money}\b', said, re.I)]
    known = {corrections.MONEY.get(unit, unit) for unit in units}
    return f'You wrote another currency. This figure is in {changes[0]["unit"]}.' if wrote and known & set(corrections.MONEY.values()) and not set(wrote) & known else ''


def names_a_change(fields, asked):
    """True when the words after "what if" name a figure or a value of this card, so that they can be a change."""
    if seed_input.prepare(fields)['missing']:
        return any(re.search(r'\d', text) and not CONTROLS.search(text) for text in asked)
    if any(CONTROLS.search(text) for text in asked):
        return False                                           # "What if I made a mistake?" is about the card
    for text in asked:
        try:
            found = _understood(seed_input.prepare(fields)['fields'], text, '') if len(text) <= MAX_SAID else ()
        except SeedError:
            continue
        if len(found) == 2 or len(found) == 3 and found[2] and not found[0].startswith('Which one should be'):
            return True
    return False


def _about(fields, tool, hint='', typed=''):
    """Ask for the change itself. One figure can be tapped first, so that only its number is left to type."""
    tool, options = dict(tool, said=''), []
    if tool['pick'] and (at := _index(fields, tool['pick'])) is not None:
        now = next((row['values'][at] for row in reversed(fields['rows']) if row['use']), '')
        ask = {'question': f'{label(tool["pick"])}: what should it be in the What if?', 'hint': ' '.join(filter(None, (hint, f'It is {phrase(now, fields["metrics"][at]["unit"])} now.' if sum(row['use'] for row in fields['rows']) == 1 else ''))),
               'options': [{'label': 'Another figure', 'edits': [{'field': 'tool', 'value': dict(tool, pick='')}]}], 'typed': 'For example 10'}
    else:
        rows = [row for row in fields['rows'] if row['use']]
        for metric, at in ((metric, at) for at, metric in enumerate(fields['metrics']) if metric['use']):
            now = f' (now {phrase(rows[0]["values"][at], metric["unit"])})' if len(rows) == 1 else ''
            options.append({'label': label(metric['name']) + now, 'edits': [{'field': 'tool', 'value': dict(tool, pick=metric['name'])}]})
        ask = {'question': 'What should change in the What if?', 'hint': hint or 'Type the change, or tap the figure that changes.', 'options': options, 'typed': EXAMPLE.get(fields['pack'], 'For example: price is 90')}
    return dict(ask, field='tool.said', value=typed)


def _open(base, tool, ask, message=''):
    """The card with one question left. Nothing can run from it."""
    return dict(base, tool=tool, asking=ask, missing=base['missing'] or [{'field': ask['field'], 'message': message or ask['question']}],
                text=None, text_sha256=None, plain=[], fact=None, example=None)


def not_used(fields, several, others):
    """``left_out`` with those of the ``several`` sentences that are not the change. They are listed from the start, so that none
    is lost whatever is typed or tapped next: one of them may have been a figure of today."""
    listed = [{'item': (text[:1].upper() + text[1:])[:200], 'reason': 'you typed it as a possible change. Type it as a correction if it is true today'} for text in several]
    return seed_files._limited([item for text, item in zip(several, listed) if text in others] + [item for item in fields['left_out'] if item not in listed])


def prepare(fields, tool):
    """The card for a What if: both halves checked and calculated, or the one question to put first."""
    tool = shape(tool)
    base = seed_input.prepare(fields)
    if base['missing']:
        return _open(base, tool, _today(base, tool))
    if tool['several']:
        together = ' and '.join(tool['several'])
        return _open(base, tool, {'field': 'tool.said', 'question': 'Which change should the What if have?', 'hint': 'You typed more than one.' + ('' if len(together) <= MAX_SAID else ' Together they are too long. Type them shorter to use all of them.'), 'typed': '', 'options': [
            {'label': text[:1].upper() + text[1:], 'edits': [{'field': 'tool', 'value': new(text)}, {'field': 'left_out', 'value': not_used(base['fields'], tool['several'], [other for other in tool['several'] if other != text])}]} for text in tool['several']]
            + [{'label': 'All of them together', 'edits': [{'field': 'tool', 'value': new(together)}, {'field': 'left_out', 'value': not_used(base['fields'], tool['several'], [])}]}] * (len(together) <= MAX_SAID)})
    if tool['said']:
        said = tool['said']
        try:
            found = _understood(base['fields'], said, tool['pick'])
        except SeedError as error:
            found = '', str(error), []
        if len(found) == 3:
            question, hint, options = found
            if not options:
                return _open(base, dict(tool, said=''), _about(base['fields'], tool, hint, said))
            return _open(base, tool, {'field': 'tool.said', 'question': question, 'hint': hint, 'typed': '', 'options': [
                {'label': text, 'edits': _edits(base['fields'], today, new(changes=merged(tool['changes'], changes)))} for text, today, changes in options]})
        today, changes = found
        tool = new(changes=merged(tool['changes'], changes))
        if today != base['fields']:
            base = seed_input.prepare(today)
            if base['missing']:
                return _open(base, tool, _today(base, tool))
    if not tool['changes'] or tool['pick']:
        return _open(base, tool, _about(base['fields'], tool))
    if other := next((change for change in tool['changes'] if (at := _index(base['fields'], change['name'])) is not None and base['fields']['metrics'][at]['unit'] != change['unit']), None):
        tool = new(changes=[change for change in tool['changes'] if change['name'] != other['name']], pick=other['name'])       # 10 days never becomes 10 weeks
        return _open(base, tool, _about(base['fields'], tool, f'Its unit changed from {other["unit"]}.'))
    after = changed(base['fields'], tool['changes'])
    if after is None:
        return _open(base, new(), _about(base['fields'], new(), 'The figure that changed is no longer on the list.'))
    real = [change for change in tool['changes'] if not _same(change['value'], base['fields']['rows'][change['row']]['values'][_index(base['fields'], change['name'])])]
    if not real:
        only = tool['changes'][0]
        return _open(base, new(), _about(base['fields'], new(), f'{label(only["name"])} is already {phrase(only["value"], base["fields"]["metrics"][_index(base["fields"], only["name"])]["unit"])} now.'))
    tool = dict(tool, changes=real)
    then = seed_input.prepare(changed(base['fields'], real))
    if then['missing']:
        return _open(base, new(), _about(base['fields'], new(), then['missing'][0]['message']))
    if len(then['data']['rows']) != len(base['data']['rows']):          # a longer calculated fact pushed one more row out
        keep = min(len(then['data']['rows']), len(base['data']['rows']))
        used = [at for at, row in enumerate(base['fields']['rows']) if row['use']]
        used.sort(key=lambda at: seed_input._moment(base['fields']['rows'][at]['timestamp']))
        ask = {'field': 'rows', 'question': 'Now and What if must use the same rows, and they do not both fit.', 'hint': '', 'typed': '',
               'options': [{'label': f'Use the newest {keep} rows', 'edits': [{'field': f'rows.{at}.use', 'value': False} for at in used[:-keep]]}]}
        return _open(base, tool, ask)
    return dict(base, tool=tool, text_sha256=digest(['what_if', base['text_sha256'], then['text_sha256'], real]),
                what_if={'lines': lines(base, then, real), 'text': then['text'], 'facts': then['facts'], 'skipped': then['skipped'], 'fact': then['fact']}, then=then)


def _today(base, tool):
    """The open question about today's figures, saying which half it is for when the What if already has a value."""
    ask = base['asking']
    match = re.fullmatch(r'rows\.(\d+)\.values\.(\d+)', ask['field'])
    change = match and next((item for item in tool['changes'] if item['row'] == int(match[1]) and item['name'] == base['fields']['metrics'][int(match[2])]['name']), None)
    if not change:
        return ask
    metric = base['fields']['metrics'][int(match[2])]
    options = [option for option in ask['options'] if not option['label'].startswith('Leave out')]
    if metric['name'].casefold() == 'backup_extra_cost':
        options.append({'label': 'Same price (0%)', 'edits': [{'field': ask['field'], 'value': '0'}]})
    return dict(ask, question=f'{label(metric["name"])}: what is it now?', hint=f'Your data does not say. In the What if it is {phrase(change["value"], metric["unit"])}.', options=options)


def _same(one, other):
    try:
        return Decimal(one) == Decimal(other)
    except ArithmeticError:
        return one == other


def merged(old, more):
    """The earlier changes with the new ones; a figure that is changed again gets the new value."""
    places = {(change['row'], change['name']): change for change in [*old, *more]}
    return list(places.values())


def _where(fields, change):
    row = fields['rows'][change['row']]
    return label(change['name']) + (f' on {plain_words._day(row["timestamp"])}' if row['timestamp'] else f' in row {change["row"] + 1}')


def lines(base, then, changes):
    """The list with both halves side by side. With many rows, a changed day gets a line of its own."""
    found = [{'label': now['label'], 'now': now['value'], 'then': after['value'], 'field': now.get('field', ''), 'changed': now['value'] != after['value']} for now, after in zip(base['plain'], then['plain'])]
    if len(base['data']['rows']) > 1:
        for change in changes:
            unit = base['fields']['metrics'][_index(base['fields'], change['name'])]['unit']
            at = _index(base['fields'], change['name'])
            found.append({'label': _where(base['fields'], change), 'now': phrase(base['fields']['rows'][change['row']]['values'][at], unit), 'then': phrase(change['value'], unit), 'field': '', 'changed': True})
    return found


def summary(base, changes):
    """What changed, as "Delay: 0 days → 10 days", for the result, the saved list and Chat."""
    fields, many = base['fields'], len(base['data']['rows']) > 1
    found = []
    for change in changes:
        at = _index(fields, change['name'])
        unit = fields['metrics'][at]['unit']
        found.append({'label': _where(fields, change) if many else label(change['name']), 'now': phrase(fields['rows'][change['row']]['values'][at], unit), 'then': phrase(change['value'], unit)})
    return found


# ---- what is typed while the card is open

def correct(fields, tool, text):
    """A correction while a What if is open. A figure that has two values is only changed on the side the words plainly name."""
    tool = shape(tool)
    now = corrections.read({'fields': fields, 'text': text})
    base = seed_input.prepare(fields)
    if now['kind'] == 'undo' or base['missing']:           # the open question is about today
        return now
    if tool['said'] or tool['several'] or tool['pick'] or not tool['changes']:
        return _the_change(base['fields'], tool, text, now)
    after = changed(fields, tool['changes'])
    if after is None:
        return now
    then = corrections.read({'fields': after, 'text': text})
    if now['kind'] == 'answer' or then['kind'] == 'answer':
        return _answered(fields, tool, now, then, text)
    both = {(change['row'], change['name']) for change in tool['changes']}
    if now['kind'] == then['kind'] == 'change':
        ours, theirs = _touched(fields, now['edits']), _touched(after, then['edits'])
        if not (ours | theirs) & both:
            return now                                     # a figure with one value: it is the same in both halves
        if ours == theirs and len(ours) == 1:
            place, = ours
            name = label(place[1])
            return {'kind': 'ask', 'question': f'Which {name.lower()} is {now["changes"][0]["new"]}?', 'hint': 'Now and What if have different values.', 'options': [
                dict(now, label=f'Now ({now["changes"][0]["old"]})'), dict(_other_side(fields, tool, then), label=f'What if ({then["changes"][0]["old"]})')]}
        return {'kind': 'answer', 'text': f'Now and What if have different values. Type one correction at a time. {corrections.NOTHING}', 'again': True}
    # "The delay is 12, not 10": only the side where it is 10 understands it at once.
    clear, unsure = (now, then) if now['kind'] == 'change' else (then, now)
    if clear['kind'] == 'change' and _touched(fields if clear is now else after, clear['edits']) <= both and re.search(r"\b(?:not|from|instead\s+of|rather\s+than)\b|n't\b", text, re.I):
        return clear if clear is now else _other_side(fields, tool, then)
    options = []
    for side, answer in (('Now', now), ('What if', then)):
        for option in [dict(answer, label=answer['changes'][0]['new'])] if answer['kind'] == 'change' else answer['options']:
            places = _touched(fields if side == 'Now' else after, option['edits'])
            if side == 'What if' and not places & both:
                continue                                   # the same figure is already offered once, for both halves
            changed_option = option if side == 'Now' else _other_side(fields, tool, option)
            if changed_option:
                options.append(dict(changed_option, label=f'{side}: {option["label"]}' if places & both else option['label']))
    ask = now if now['kind'] == 'ask' else then
    return {'kind': 'ask', 'question': ask['question'], 'hint': 'Now and What if have different values.' if any(option['label'].startswith('What if') for option in options) else ask['hint'], 'options': options[:corrections.MAX_BUTTONS]}


def _the_change(fields, tool, text, now):
    """Typed while the card asks what should change: the words are the change, never a correction of today."""
    said = ' '.join(text.split())
    if now['kind'] == 'change' and all(edit['field'] == 'statement' or edit['field'].endswith('.use') for edit in now['edits']) or len(said) > MAX_SAID:
        return now                                             # the decision, or a figure that is left out of both halves
    today = re.compile(r'\b(?:right\s+now|now|today|currently|at\s+the\s+moment)\b[\s,:]*', re.I)
    if today.search(said) and now['kind'] in ('change', 'ask'):
        for_now = [dict(now, label='Now')] if now['kind'] == 'change' else [dict(option, label=f'Now: {option["label"]}') for option in now['options']]
        later = {'kind': 'change', 'edits': [{'field': 'tool', 'value': dict(tool, said=' '.join(today.sub(' ', said).split()), several=[])}], 'changes': [], 'note': 'This is the change for the What if. Type “undo” to take it back.'}
        return {'kind': 'ask', 'question': 'Is this for today, or for the What if?', 'hint': '', 'options': [*for_now[:corrections.MAX_BUTTONS - 1], dict(later, label='What if')]}
    try:
        found = _understood(fields, said, tool['pick'])
    except SeedError as error:
        return {'kind': 'answer', 'text': f'{error} {corrections.NOTHING}', 'again': True}
    if len(found) == 2 or found[2]:
        return {'kind': 'change', 'edits': [{'field': 'tool', 'value': dict(tool, said=said, several=[])}] + ([{'field': 'left_out', 'value': not_used(fields, tool['several'], [text for text in tool['several'] if not re.search(rf'(?<!\w){re.escape(text)}(?!\w)', said, re.I)])}] if tool['several'] else []), 'changes': [], 'note': 'This is the change for the What if. Type “undo” to take it back.'}
    return now if now['kind'] == 'answer' else {'kind': 'answer', 'text': f'{found[1] or "Type the change with its new number."} {corrections.NOTHING}', 'again': True}


def _touched(fields, edits):
    """The (row, figure) places these edits give a new value; anything else is a place of its own."""
    found = set()
    for edit in edits:
        match = re.fullmatch(r'rows\.(\d+)\.values\.(\d+)', edit['field'])
        found.add((int(match[1]), fields['metrics'][int(match[2])]['name']) if match else (-1, edit['field']))
    return found


def _other_side(fields, tool, answer):
    """The same correction made in the What if half only, or None when it changes more than values."""
    after = changed(fields, tool['changes'])
    found = split(after, answer['edits'])
    if not found or found[0]['metrics'] != after['metrics']:
        return None
    changes = [dict(change, key='then:' + change['key'], label=f'What if, {change["label"][:1].lower()}{change["label"][1:]}') for change in answer['changes']]
    told = '; '.join(f'{change["label"]}: {change["old"]} → {change["new"]}' for change in changes)
    return dict(answer, edits=[{'field': 'tool', 'value': new(changes=merged(tool['changes'], found[1]))}], changes=changes, note=f'{told}. Type “undo” to take it back.')


def _answered(fields, tool, now, then, text):
    if now['kind'] == 'answer' and then['kind'] == 'answer':
        if now['text'] == then['text']:
            return now
        known = [(side, corrections.plain_reason(answer['text'])) for side, answer in (('Now', now), ('What if', then)) if 'is not on this list.' not in answer['text']]
        return dict(now, text=' '.join(f'{side}: {text}' for side, text in known) + f' {corrections.NOTHING}') if known else now
    both = {(change['row'], change['name']) for change in tool['changes']}
    ours, side = (now, 'Now') if now['kind'] != 'answer' else (then, 'What if')
    places = _touched(fields if side == 'Now' else changed(fields, tool['changes']), ours.get('edits', []))
    if ours['kind'] == 'change' and places & both and not re.search(r"\b(?:not|from|instead\s+of|rather\s+than)\b|n't\b", text, re.I):
        option = now if side == 'Now' else _other_side(fields, tool, then)          # one side has this value already
        if option:
            told = '; '.join(f'{change["label"]} {change["old"]} → {change["new"]}' for change in ours['changes'])
            return {'kind': 'ask', 'question': f'Change this {"for now" if side == "Now" else "in the What if"} too?', 'hint': 'Then it is the same now and in the What if.',
                    'options': [dict(option, label=f'{side}: {told}')]}
    if now['kind'] == 'answer':                            # "the delay is 10, not 12" is news only to the What if
        return _other_side(fields, tool, then) if then['kind'] == 'change' else now
    return now


def again(fields, tool, asked):
    """Another "what if" typed while a What if is open: it replaces the same figure, and is asked about beside another one."""
    tool = shape(tool)
    said = ' and '.join(asked)
    if len(said) > MAX_SAID:
        return {'kind': 'answer', 'text': f'Describe the change in at most {MAX_SAID} characters. {corrections.NOTHING}', 'again': True}
    fresh = dict(new(said), changes=[])
    changes = {'kind': 'change', 'edits': [{'field': 'tool', 'value': fresh}], 'changes': [], 'note': 'The What if was changed. Type “undo” to take it back.'}
    found = _understood(fields, said, '') if tool['changes'] else ()
    told = [found[1]] if len(found) == 2 else [option[2] for option in found[2]] if found else []
    if all({(item['row'], item['name']) for item in tool['changes']} <= {(item['row'], item['name']) for item in more} for more in told):
        return changes
    kept = '; '.join(label(item['name']).lower() for item in tool['changes'])
    return {'kind': 'ask', 'question': 'Only this change, or both together?', 'hint': f'The What if already changes {kept}.', 'options': [
        dict(changes, label='Only this one'), dict(changes, label='Both together', edits=[{'field': 'tool', 'value': new(said, tool['changes'])}])]}


# ---- the run

async def run(prepared, pack, *, worker=None, incognito=False, cancelled=lambda: False, progress=lambda state: None):
    """Both votes, one after the other, on one pack snapshot and one random seed. Stops after a half that did not finish."""
    reports, documents = [], []
    for stage, half in zip(HALVES, (prepared, prepared['then'])):
        def told(state, stage=stage):
            progress(dict(state, stage=stage))
        told({'completed': 0, 'failed': 0})
        try:
            report = await pack_runs.ask(half, pack, worker=worker, incognito=incognito, cancelled=cancelled, progress=told)
        except asyncio.CancelledError:
            if not documents:
                raise
            break
        reports.append(report)
        documents.append(pack_runs.document(report, half))
        if documents[-1]['status'] != 'complete':
            break
    return document(prepared, documents, reports, stopped=cancelled())


def document(prepared, halves, reports, stopped=False):
    """The result of both halves. Nothing is compared unless both finished."""
    now, then = (halves + [None])[:2]
    done = [half for half in halves if half['status'] == 'complete']
    whole = len(done) == 2
    status = 'complete' if whole else 'partial' if any(half['answered'] for half in halves) else 'failed'
    return {'schema_version': 1, 'mode': 'what_if', 'created': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'status': status, 'stopped': stopped, 'pack': prepared['pack'], 'fields': prepared['fields'], 'tool': prepared['tool'], 'seed': prepared['fields']['seed'],
            'lines': prepared['what_if']['lines'], 'changes': summary(prepared, prepared['tool']['changes']), 'now': now, 'then': then,
            'finished': [name for name, half in zip(HALVES, halves) if half['status'] == 'complete'],
            'compare': compare(*reports) if whole else None, 'result': f'{now["result"]} → {then["result"]}' if whole else 'not compared',
            'elapsed_seconds': sum(half['elapsed_seconds'] for half in halves)}


def compare(now, then):
    """How many personas answered both times, how many changed their vote, and what those said in the What if half."""
    before = {row['id']: row['assessment'] for row in now['results']}
    both = [(before[row['id']]['position'], row) for row in then['results'] if row['assessment'] and before[row['id']]]
    moves = {}
    for old, row in both:
        if old != row['assessment']['position']:
            moves.setdefault((old, row['assessment']['position']), []).append(row)
    found = []
    for (old, position), rows in sorted(moves.items(), key=lambda item: (-len(item[1]), item[0])):
        reasons = {}
        for row in sorted(rows, key=lambda row: row['id']):
            text = ' '.join(row['assessment']['summary'].split())
            reason = reasons.setdefault(text.casefold().rstrip('.!? '), {'text': text, 'count': 0, 'roles': []})
            reason['count'] += 1
            reason['roles'] = sorted({*reason['roles'], row['role']})
        ordered = sorted(reasons.values(), key=lambda item: (-item['count'], item['text'].casefold()))
        found.append({'from': old, 'to': position, 'count': len(rows), 'reasons': ordered[:MAX_REASONS], 'more': max(0, len(ordered) - MAX_REASONS)})
    return {'answered_both': len(both), 'switched': sum(move['count'] for move in found), 'moves': found}


def chat_summary(doc):
    """What Chat receives: checked names, numbers and counts of both halves, and the quoted statement. No reason or quote."""
    now, then, compared = doc['now'], doc['then'], doc['compare']
    lines = pack_runs.opening(f'What if run: {doc["pack"]["name"]}', f'simulated votes from {now["personas"]} personas, asked twice', doc)
    lines += ['What changed in the What if: ' + '; '.join(f'{change["label"]}: {change["now"]} → {change["then"]}' for change in doc['changes']) + '.', '']
    lines += ['| Vote | Now | What if |', '|---|---|---|'] + [f'| {position} | {now["votes"][position]} | {then["votes"][position]} |' for position in pack_runs.POSITIONS]
    lines += ['', f'{compared["switched"]} of the {compared["answered_both"]} personas that answered both times changed their vote'
              + (': ' + '; '.join(f'{move["count"]} from {move["from"]} to {move["to"]}' for move in compared['moves']) if compared['moves'] else '') + '.']
    for title, half in (('now', now), ('in the What if', then)):
        if half['facts']:
            lines += ['', f'Calculated facts {title} (worked out in code; use these numbers and do not redo the maths):', ''] + pack_runs.fact_lines(half)
    return '\n'.join(lines + ['', 'Data used, now and in the What if:', ''] + [f'- {line["label"]}: {line["now"]}' + (f' → {line["then"]}' if line['changed'] else '') for line in doc['lines']])
