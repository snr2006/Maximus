"""The short "Is this right?" list, in plain words, and one question at a time when something is missing.

It only rewords what ``core.seed_input`` already checked. Every button carries the exact changes it makes (``edits``), so
nothing is chosen until the user taps it, and the changed fields are checked again from the start.
"""
from datetime import datetime
from decimal import Decimal
import re

from core.calculator import NAMES, show
from core.ingestion import timestamp
from utils.seed_readers import NUMBER

LABELS = {'stock_on_hand': 'Stock', 'daily_sales': 'Sales', 'normal_lead_time': 'Normal delivery time', 'current_delay': 'Delay',
          'backup_lead_time': 'Backup delivery time', 'backup_extra_cost': 'Backup extra cost', 'price': 'Price',
          'days_of_supply': 'Supplies', 'disruption_days': 'Disruption'}
WHOSE_LABELS = {'stock_on_hand': 'stock', 'daily_sales': 'sales', 'normal_lead_time': 'delivery time', 'current_delay': 'delay'}
DAY_FIGURES = ('stock_on_hand', 'normal_lead_time', 'current_delay', 'backup_lead_time', 'days_of_supply', 'disruption_days')
STATEMENTS = {'supply_chain': ('Switch to the backup supplier now.', 'Stay with the current supplier.', 'Order from both suppliers now.'),
              'finance': ('Buy now.', 'Sell now.', 'Wait and do nothing for now.'),
              'defense': ('The supplies will last until the disruption ends.', 'Ask for more supplies now.', 'Use less from today.')}
# Which calculated fact matters most, first match wins.
IMPORTANT = ('current', 'cover', 'change', 'backup', 'wait')
LOOSE_DATES = ('%d %B %Y', '%d %b %Y', '%B %d, %Y', '%b %d, %Y', '%B %d %Y', '%b %d %Y', '%Y/%m/%d')
SLASHED = re.compile(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})')
MAX_OPTIONS = 5
SENTENCES = 'Your sentences'            # how the words around the figures are listed among what was left out


def label(name):
    """A figure's name as a person would say it, never a raw name such as stock_on_hand."""
    folded = name.casefold()
    known = next((names[0] for names in NAMES.values() if folded in names), folded)
    if known in LABELS and (folded == known or folded not in NAMES['price']):
        return LABELS[known]
    words = ' '.join(re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name).replace('_', ' ').split())
    return (words[:1].upper() + words[1:]) or 'Figure'


def unused(item):
    """One item that was left out, by a name that says what it is."""
    return 'The rest of your text' if item == SENTENCES else item


def phrase(value, unit):
    if not unit:
        return value
    if unit.casefold() in ('percent', '%'):
        return f'{value}%'
    if re.fullmatch(r'[$€£¥₹]', unit):
        return f'{unit}{value}'
    if unit.casefold().endswith('/day'):
        return f'{value} {unit[:-4]} a day'
    return f'{value} {"day" if value == "1" and unit.casefold() == "days" else unit}'


def _day(text):
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).strftime('%-d %b %Y')
    except ValueError:
        return text


def summary(result):
    """The list itself: one line per figure, or the row count, dates and first and last values when there are many rows."""
    data = result['data']
    rows, metrics = data['rows'], data['metrics']
    if len(rows) == 1:
        # ``field`` is where the figure is kept; it is known only when one row was in use from the start.
        used = [at for at, row in enumerate(result['fields']['rows']) if row['use']]
        places = [f'rows.{used[0]}.values.{at}' if len(used) == 1 else '' for at, metric in enumerate(result['fields']['metrics']) if metric['use']]
        return [{'label': label(metric['name']), 'value': phrase(value, metric['unit']), 'field': field} for metric, value, field in zip(metrics, rows[0]['values'], places)]
    lines = [{'label': 'Rows', 'value': str(len(rows)) if result['total'] == len(rows) else f'the newest {len(rows)} of {result["total"]}; the rest do not fit'}, {'label': 'Dates', 'value': f'{_day(rows[0]["timestamp"])} to {_day(rows[-1]["timestamp"])}'}]
    return lines + [{'label': label(metric['name']), 'value': f'first {phrase(rows[0]["values"][at], metric["unit"])}, last {phrase(rows[-1]["values"][at], metric["unit"])}'}
                    for at, metric in enumerate(metrics)]


def important(facts):
    """The one calculated fact worth showing first, or None."""
    return next((fact['text'] for key in IMPORTANT for fact in facts if fact['id'] == key), None)


def suggestions(pack_id, question):
    """Up to three statements to tap. A "should we ...?" question gives the first one."""
    found = []
    match = re.fullmatch(r'(?:.*[,;:.]\s*)?(?:should\s+(?:we|i|you|they)|is\s+it\s+(?:(?:a\s+)?(?:good|right)\s+time|time|wise|smart)\s+to)\s+([^?.;:]{3,120})\?', question.strip(), re.I)
    if match and not re.search(r'\bor\b', match[1], re.I):
        words = match[1].strip()
        found.append(words[0].upper() + words[1:] + '.')
    seen = {item.casefold() for item in found}
    return (found + [item for item in STATEMENTS.get(pack_id, ()) if item.casefold() not in seen])[:3]


def _option(text, *edits):
    return {'label': text, 'edits': [{'field': field, 'value': value} for field, value in edits]}


def _naive(text, day_first):
    """A date without a time zone as ISO text, or None. "03/04/2026" needs the user to say which part is the day."""
    try:
        moment = datetime.fromisoformat(text)
        return moment if moment.tzinfo is None else None
    except ValueError:
        pass
    if match := SLASHED.fullmatch(text):
        if day_first is None:
            return None
        day, month = (match[1], match[2]) if day_first else (match[2], match[1])
        try:
            return datetime(int(match[3]) + 2000 * (len(match[3]) == 2), int(month), int(day))
        except ValueError:
            return None
    for style in LOOSE_DATES:
        try:
            return datetime.strptime(text, style)
        except ValueError:
            continue
    return None


def _rows_out(rows, numbers):
    word = f'row {numbers[0] + 1}' if len(numbers) == 1 else f'these {len(numbers)} rows'
    return [_option(f'Leave out {word}', *((f'rows.{at}.use', False) for at in numbers))] if len(numbers) < len(rows) else []


def _one_row(rows):
    return [_option(f'Only the {name} row', *((f'rows.{at}.use', False) for at, _ in rows if at != keep)) for name, keep in (('last', rows[-1][0]), ('first', rows[0][0]))]


def _dates(fields):
    """One question about the dates of all rows at once."""
    rows = [(at, row) for at, row in enumerate(fields['rows']) if row['use']]
    if not any(row['timestamp'] for _, row in rows):
        return {'question': 'No single column gives the date of each row. Which row should be used?', 'options': _one_row(rows),
                'hint': 'To use all of them, add one column called Date.'}
    empty = [at for at, row in rows if not row['timestamp']]
    if empty:
        return {'question': f'{"One row has" if len(empty) == 1 else f"{len(empty)} rows have"} no date. What should happen?', 'options': _rows_out(rows, empty)}

    def fixed(row, key):
        try:
            timestamp(row[key])
            return None
        except (ValueError, OverflowError):
            return row[key]
    wrong = [(at, key, text) for at, row in rows for key in ('timestamp', 'available_at') if row[key] and (text := fixed(row, key)) is not None]
    slashed = [text for _, _, text in wrong if SLASHED.fullmatch(text)]
    if slashed:
        options = []
        for name, day_first in (('Day first', True), ('Month first', False)):
            if all(_naive(text, day_first) for text in slashed):
                options.append(_option(f'{name}: {_naive(slashed[0], day_first):%-d %B %Y}', *(
                    (f'rows.{at}.{key}', _naive(text, day_first).isoformat()) for at, key, text in wrong if SLASHED.fullmatch(text))))
        if options:
            return {'question': f'What date is "{slashed[0]}"?', 'options': options}
    moments = [(at, key, _naive(text, None)) for at, key, text in wrong]
    if all(moment for _, _, moment in moments):
        def zoned(name, change):
            return _option(name, *((f'rows.{at}.{key}', change(moment)) for at, key, moment in moments))
        return {'question': 'Your dates have no time zone. Which one should be used?', 'options': [
            zoned('This Mac\'s time zone', lambda moment: moment.astimezone().isoformat()), zoned('UTC', lambda moment: moment.isoformat() + 'Z')]}
    bad = sorted({at for (at, _, _), (_, _, moment) in zip(wrong, moments) if moment is None})
    return {'question': f'The date "{fields["rows"][bad[0]]["timestamp"][:40]}" is not clear. What should happen?', 'options': _rows_out(rows, bad) or (
        _one_row(rows) if len(rows) > 1 else [_option('Use it without the date', (f'rows.{rows[0][0]}.timestamp', ''), (f'rows.{rows[0][0]}.available_at', ''))])}


def _read_as(value, point):
    """The number in "1.234,50" or "1,030" when ``point`` is the decimal sign, or None if it cannot be read that way."""
    value, group = value.rstrip('?'), ',' if point == '.' else '.'
    if not re.fullmatch(rf'[+-]?(?:\d+|\d{{1,3}}(?:{re.escape(group)}\d{{2,3}})*{re.escape(group)}\d{{3}})(?:{re.escape(point)}\d+)?', value):
        return None
    return show(Decimal(value.replace(group, '').replace(point, '.')))


def _value(fields, at, index):
    metric, row = fields['metrics'][index], fields['rows'][at]
    used = [(place, item) for place, item in enumerate(fields['rows']) if item['use']]
    name, value, many = label(metric['name']), row['values'][index], len(used) > 1
    where = f' in row {at + 1}' + (f' ({_day(row["timestamp"])})' if row['timestamp'] else '') if many else ''
    unit = f' ({phrase("", metric["unit"]).strip()})' if metric['unit'] else ''
    options, hint = [], ''
    if value == '?':
        hint = 'The cell has a formula or an error with no saved number.'
    elif value:
        hint = f'Your data says "{value[:60].rstrip("?")}".'
        # One tap settles every unclear number of this column, so only a way of reading that fits all of them is offered.
        unclear = [(place, item['values'][index]) for place, item in used if not NUMBER.fullmatch(item['values'][index]) and any(_read_as(item['values'][index], point) for point in '.,')]
        points = [point for point in '.,' if _read_as(value, point)]
        for point in [point for point in points if all(_read_as(text, point) for _, text in unclear)] or points:
            number = _read_as(value, point)
            if number not in [option['label'] for option in options]:
                options.append(_option(number, *((f'rows.{place}.values.{index}', _read_as(text, point)) for place, text in unclear if _read_as(text, point))))
    else:
        said = [item for item in fields['left_out'] if item['item'].startswith('"')]
        hint = 'Your text is not clear about it: ' + said[0]['item'][:140] if said and not many else ''
    if metric['name'].casefold() in NAMES['delay'] and not options:
        options.append(_option('Not late', (f'rows.{at}.values.{index}', '0')))
    if many:
        options.append(_option(f'Leave out row {at + 1}', (f'rows.{at}.use', False)))
    if sum(metric['use'] for metric in fields['metrics']) > 1:
        options.append(_option(f'Leave out {name.lower()}', (f'metrics.{index}.use', False)))
    return {'question': f'What is the number for {name.lower()}{where}{unit}?', 'hint': hint, 'options': options, 'typed': 'For example 60'}


def _unit(fields, index):
    metric = fields['metrics'][index]
    name = metric['name'].casefold()
    value = next((row['values'][index] for row in fields['rows'] if row['use'] and row['values'][index]), '')
    known = next((names[0] for names in NAMES.values() if name in names), name)
    units = (('days', 'days'), ('weeks', 'weeks')) if known in DAY_FIGURES else (('units a day', 'units/day'),) if known == 'daily_sales' else \
        (('%', 'percent'),) if known == 'backup_extra_cost' else (('US dollars', 'USD'), ('Rupees', 'INR'), ('Euros', 'EUR')) if known == 'price' else \
        (('units', 'units'), ('days', 'days'), ('%', 'percent'))
    what = f'{label(metric["name"])} is {value}. {value} what?' if value and value != '?' else f'What is {label(metric["name"]).lower()} measured in?'
    return {'question': what, 'options': [_option(shown, (f'metrics.{index}.unit', unit)) for shown, unit in units]
            + ([_option(f'Leave out {label(metric["name"]).lower()}', (f'metrics.{index}.use', False))] if sum(item['use'] for item in fields['metrics']) > 1 else []),
            'typed': 'Another unit, for example kg'}


def _name(fields, index):
    metric = fields['metrics'][index]
    if metric['name'][:-1] in WHOSE_LABELS and metric['name'][-1] == '?':          # seed_input.WHOSE; one answer settles all of them
        open_ = [(at, item['name'][:-1], item) for at, item in enumerate(fields['metrics']) if item['use'] and item['name'][:-1] in WHOSE_LABELS and item['name'][-1] == '?']
        shown = [f'{WHOSE_LABELS[name]} {phrase(next((row["values"][at] for row in fields["rows"] if row["use"]), ""), item["unit"])}' for at, name, item in open_]
        ours = 'Ours' if {'stock_on_hand', 'daily_sales'} & {name for _, name, _ in open_} else 'Current supplier'
        return {'question': f'Whose {"is this" if len(shown) == 1 else "are these"}: {", ".join(shown)}?', 'options': [
            _option(ours, *((f'metrics.{at}.name', name) for at, name, _ in open_)),
            _option('Backup supplier', *((f'metrics.{at}.name', 'backup_lead_time' if name == 'normal_lead_time' else f'Backup_supplier_{WHOSE_LABELS[name]}') for at, name, _ in open_))]}
    same = [at for at, item in enumerate(fields['metrics']) if item['use'] and item['name'].casefold() == metric['name'].casefold()]
    if len(same) > 1:
        def shown(at):
            return f'{label(fields["metrics"][at]["name"])} (no number)' if not any(row['values'][at] for row in fields['rows'] if row['use']) else phrase(next((row['values'][at] for row in reversed(fields['rows']) if row['use']), ''), fields['metrics'][at]['unit'])
        return {'question': f'{label(metric["name"])} is there {"twice" if len(same) == 2 else f"{len(same)} times"}. Which one is right?', 'options': [
            _option(shown(keep), *((f'metrics.{at}.use', False) for at in same if at != keep)) for keep in same]}
    return {'question': f'What should "{metric["name"][:40]}" be called?', 'hint': 'Use letters, numbers and _.', 'typed': 'A short name',
            'options': [_option('Leave it out', (f'metrics.{index}.use', False))] if sum(item['use'] for item in fields['metrics']) > 1 else []}


def asking(fields, missing):
    """The first open question in plain words: question, hint, options to tap, and whether an answer can be typed."""
    if not missing:
        return None
    field, message = missing[0]['field'], missing[0]['message']
    if re.fullmatch(r'metrics\.\d+\.unit', field):         # "60 - 70 days": the number has to be settled before its unit
        at = int(field.split('.')[1])
        value = next((row['values'][at] for row in fields['rows'] if row['use']), '')
        field = next((item['field'] for item in missing if re.fullmatch(rf'rows\.\d+\.values\.{at}', item['field'])), field) if value not in ('', '?') else field
    parts = field.split('.')
    ask = {'question': message, 'options': []}
    if field == 'statement':
        ask = {'question': 'What should the personas vote on?', 'hint': 'They can only support or oppose it, so it must be a statement.',
               'options': [_option(item, ('statement', item)) for item in suggestions(fields['pack'], fields['question'] or fields['statement'])],
               'typed': 'Or type your own statement'}
    elif field == 'metrics':
        ask = {'question': 'Which figure should be used?', 'options': [_option(
            f'{label(metric["name"])}: {phrase(fields["rows"][0]["values"][at], metric["unit"])}', (f'metrics.{at}.use', True)) for at, metric in enumerate(fields['metrics'])]}
    elif field == 'rows':
        ask = {'question': 'No rows are left to use. What should happen?',
               'options': [_option('Use all rows again', ('cutoff', ''), *((f'rows.{at}.use', True) for at in range(len(fields['rows']))))]}
    elif field == 'seed':
        ask['options'] = [_option('Use 7', ('seed', '7'))]
    elif field == 'cutoff':
        ask['options'] = [_option('No cutoff', ('cutoff', ''))]
    elif field == 'brief':
        ask = {'question': 'This is too long for the personas. What should be left out?', 'options': [_option('My note', ('brief', ''))] * bool(fields['brief'])
               + [_option('My question', ('question', ''))] * bool(fields['question'])
               + [_option(label(metric['name']), (f'metrics.{at}.use', False)) for at, metric in enumerate(fields['metrics']) if metric['use']]}
    elif parts[0] == 'metrics':
        ask = (_unit if parts[2] == 'unit' else _name)(fields, int(parts[1]))
    elif parts[0] == 'rows':
        ask = _dates(fields) if parts[2] == 'timestamp' else _value(fields, int(parts[1]), int(parts[3]))
    return {'field': field, 'question': ask['question'], 'hint': ask.get('hint', ''), 'typed': ask.get('typed', ''),
            'options': ask['options'][:8 if field in ('metrics', 'brief') else MAX_OPTIONS]}
