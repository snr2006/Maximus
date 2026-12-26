"""Turns pasted seed data into the approved fields and the exact text a pack's personas receive.

Seed data is the real situation the personas reason about; the random seed is a separate whole number. Everything pasted
is data: it is parsed with ordinary code, never executed, and never sent through the chat command path. Nothing is
guessed. Whatever is missing is listed so the user can supply it, and whatever is not used is listed with the reason.
"""
import math
import re

from core import ballots, plain_words, translator
from core.calculator import HEADING, MIXED, calculate
from core.ingestion import canonical, timestamp
from core.live_replay import digest
from core.swarm_packs import available_packs
from utils.seed_readers import MAX_BYTES, MAX_ROWS, NUMBER, READERS, SeedError, detect, doubtful, read_text

VERSION = 1
TEXT_LIMIT = 1600            # core.ballots shortens a longer brief without saying so; a test keeps the two in step
MAX_METRICS = 8
MAX_QUESTION, MAX_STATEMENT, MAX_BRIEF = 500, 300, 1500
DEFAULT_SEED = '7'
METRIC = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}')
UNIT = re.compile(r'[^\W_][\w%°/.^ -]{0,15}|[%°$€£¥₹][\w%°/.^ -]{0,15}')
TIME_COLUMNS = ('timestamp', 'observed_at', 'datetime', 'time', 'date')
ANSWER_COLUMNS = ('actual', 'outcome', 'target', 'outcome_timestamp')
PRIVATE_COLUMNS = ('private', 'personal', 'scope')
# Any text column whose rows differ means the rows are about different things, unless it only describes them.
DESCRIBING = {'note', 'notes', 'comment', 'comments', 'remark', 'remarks', 'description', 'detail', 'details', 'status', 'event', 'reason', 'source',
              'author', 'analyst', 'weather', 'trend', 'direction', 'signal', 'season', 'holiday', 'weekend', 'weekday', 'day', 'month', 'quarter', 'year', 'week', 'date', 'time',
              'session', 'rating', 'headline', 'news', 'promo', 'promotion', 'text', 'message', 'flag', 'sentiment'}
NAME_COLUMNS = ('symbol', 'ticker', 'asset', 'instrument', 'security', 'product', 'item', 'sku', 'name', 'code', 'company', 'store', 'shop',
                'branch', 'warehouse', 'depot', 'site', 'plant', 'supplier', 'vendor', 'customer', 'region',
                'factory', 'client', 'outlet', 'route', 'account', 'batch')          # also when they are numbers
# Figures, dates, times and yes/no say something about a row; they do not name what it is about.
NOT_A_NAME = re.compile(r'[+-]?[$€£¥₹]?\s?\d[\d.,\s]*(?:%|[kmb]n?|cr|lakh|crore)?|\d{1,4}[-/.:]\d{1,2}(?:[-/.:T\s].*)?|yes|no|y|n|true|false', re.I)
UNIT_COLUMNS = re.compile(r'(?:.*_)?(?:currency|currencies|curr|cur|ccy|uom|unit_of_measure|measure|denomination)'
                          r'|(?:(?:price|cost|sales|value|amount|volume|weight|quantity|qty|stock|base)_)?units?')
# What people call the figures a pack can calculate with. Finance is left alone: its columns can hold several prices.
CALLED = {
    'supply_chain': {'stock_on_hand': ('stock', 'current_stock', 'stock_days', 'days_of_stock', 'stock_left', 'stock_cover', 'inventory', 'inventory_on_hand'),
                     'daily_sales': ('sales', 'demand', 'daily_demand', 'sales_per_day', 'demand_per_day', 'average_daily_sales'),
                     'normal_lead_time': ('lead_time', 'delivery_time', 'normal_delivery', 'normal_delivery_time', 'usual_delivery_time', 'supplier_lead_time', 'current_lead_time',
                                          'current_supplier_lead_time', 'current_supplier_delivery_time'),
                     'current_delay': ('delay', 'delay_days', 'supplier_delay', 'current_supplier_delay'),
                     'backup_lead_time': ('backup_delivery', 'backup_delivery_time', 'backup_supplier_lead_time', 'backup_supplier_delivery_time'),
                     'backup_extra_cost': ('extra_cost', 'backup_supplier_extra_cost')},
    'defense': {'days_of_supply': ('supply', 'supplies', 'supply_days'), 'disruption_days': ('disruption', 'disruption_length', 'disruption_duration')}}
# "60 days", "15%", "$ 1234.5": a number and its unit in one cell. "5 million", "5 March" and "9 AM" are not a number and a unit.
# A comma, or the mark "?" after a doubtful 1.234, stays in the number, so it is asked about and never used as it is.
CELL = re.compile(r'([$€£¥₹]|[A-Z]{3}(?=\s)|Rs\.?(?=\s?\d))?\s*([+-]?(?:\d+(?:\.\d+)?\??|\d{1,3}(?:,\d+)+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?))\s*'
                  r'(%|(?<=\s)(?:US\s)?[^\W\d_]+(?:\s?/\s?[A-Za-z]+|\s(?:a|per)\s[A-Za-z]+|\s(?:each|every)\s(?:day|week|month|year)|\sdaily|\sof\s(?:stock|supply|sales))?|(?<=\d)[$€£¥₹])?')
# Words that only repeat what the figure is called: "10 days late", "15% more", "60 days left".
REPEATED = {'current_delay': 'late', 'backup_extra_cost': '(?:more|extra|higher)', 'stock_on_hand': '(?:left|on hand)'}
SHOWS_DECIMALS = re.compile(r'\D*(?:0\.\d+|\d{4,}|\d+\.(?:\d{1,2}|\d{4,}))(?![\d.,])')
NOT_A_UNIT = re.compile(r'(?:am|pm|jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december|to|or|and|of|ago|if|but|was|with|from|not|late|early|more|less)\b', re.I)
UNREADABLE = re.compile(r'\?|(?:[<>~≈≤≥±]=?|about|approx\.?|around|roughly|circa|ca\.?|max\.?|min\.?|est\.?|up to|under|over)\s*[$€£¥₹]?\s?\d.*', re.I)
HEADING_UNIT = re.compile(r'(.*\S)\s*[(\[]\s*(%|[$€£¥₹]|[A-Z]{3}|percent|days?|weeks?|months?|hours?|units?|pieces|pcs|items|boxes|cases|cartons|crates|bags|bottles|barrels|rolls|packs|pallets|shares|people|kg|g|tonnes?|tons?|lit(?:re|er)s?|km|[a-z]+(?:\s?/\s?| per | a | each | every )(?:day|week|month|year)|[a-z]+ daily)\s*[)\]]')
# At the end of a known name ("normal_lead_time?"): the text does not say if it is ours or the backup supplier's. It is
# never a valid name, so the user is asked.
WHOSE = '?'
KINDS = (*READERS, 'text')
ONLY_FIGURES = 'only the figures in them are sent. Put anything else the personas need in Brief.'
NOT_READ = 'only the figures in them are sent, and numbers written as words were not read. Put anything else the personas need in Brief.'
NUMBER_WORDS = re.compile(r'\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?'
                          r'|half|halves|halv(?:ed|ing)|thirds?|quarters?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?|(?:two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|many)fold|once|twice|thrice|couple|pair|double[ds]?|doubling|triple[ds]?|tripling)\b', re.I)
MODEL_ROOM = 3000            # bytes of pasted text the local model reads; the rest is listed as not read
# Measured with the facts-first ballot (docs/persona-vote-findings.md): a hidden set of clear-cut scenarios, 96 votes a pack, and one run of all 256.
WARNINGS = {'finance': '100% of votes were right in a small test of clear-cut cases; no full run was tested. Do not rely on votes. Check the calculated facts first.',
            'defense': '91% of votes were right in a small test of clear-cut cases; no full run was tested. Do not rely on votes. Check the calculated facts first.',
            'supply_chain': '95% of votes were right in a small test of clear-cut cases, but only 77% in one full run. Do not rely on votes. Check the calculated facts first.'}


def find_pack(pack_id):
    pack = next((pack for pack in available_packs() if pack.id == pack_id), None)
    if pack is None:
        raise SeedError('That pack is not available. Choose a pack from the list.')
    return pack


def translate(text, kind, pack_id, question=''):
    """Pasted text -> editable fields. ``kind`` is 'auto' or a format the user picked."""
    if not isinstance(text, str) or not isinstance(question, str):
        raise SeedError('Paste text, CSV or JSON.')
    raw = text.encode('utf-8', 'surrogatepass')
    kind = detect(raw) if kind == 'auto' else kind
    if kind not in KINDS:
        raise SeedError('Choose plain text, CSV or JSON as the input type.')
    question = ' '.join(question.split())
    statement = '' if question.endswith('?') else question
    fields = dict(version=VERSION, pack=pack_id, input_type=kind, question=question if question != statement else '',
                  statement=statement, brief='', cutoff='', seed=DEFAULT_SEED, removed=[])
    if kind == 'text':
        found = _from_text(read_text(raw), pack_id, question)
        found.pop('read')
        return dict(fields, **found)
    return dict(fields, **_table(READERS[kind](raw), pack_id))


def _from_text(text, pack_id, question):
    """The model points at the figures; only they go to the personas, never the pasted wording."""
    text = translator.unwrapped(text)
    parts = translator.passages(text)
    kept = translator.choose(parts, question, lambda candidate: _size(candidate) <= MODEL_ROOM)
    metrics, values, dropped, used = translator.extract('\n'.join(parts[at] for at in kept), pack_id)
    left = [{'item': plain_words.SENTENCES, 'reason': NOT_READ if NUMBER_WORDS.search(text) else ONLY_FIGURES}]
    left += dropped + translator.left_out(parts, kept, used)
    if len(left) > 64:                     # the review card accepts 64 entries
        left = left[:63] + [{'item': f'{len(left) - 63} more items', 'reason': 'not used'}]
    short = [str(at + 1) for at, part in enumerate(parts) if part in used]
    return {'brief': '', 'metrics': metrics, 'left_out': left, 'rows': [{'timestamp': '', 'available_at': '', 'values': values, 'use': True}],
            'read': '' if len(parts) == len(kept) and len(parts) < 12 else
            f'figures from sentence {", ".join(short[:12])} of {len(parts)}' + (f' ({len(parts) - len(kept)} not read)' if len(parts) > len(kept) else '')}


def _words(name):
    return re.sub(r'[^a-z0-9]+', '_', re.sub(r'(?<=[a-z])(?=[A-Z])', '_', name).casefold()).strip('_')


def _called(name, pack_id):
    """The pack's own name for a figure that is written another way, or None."""
    words = _words(name)
    return next((known for known, others in CALLED.get(pack_id, {}).items() if words == known or words in others), None)


def _figure(cell):
    """(number, unit) for a cell such as "60 days", "15%" or "$ 1234.5", or None. Nothing is converted."""
    match = None if plain_words.SLASHED.fullmatch(cell) else CELL.fullmatch(cell)
    if not match or NOT_A_UNIT.match(match[3] or '') or translator.MAGNITUDE.fullmatch(match[3] or '-') or translator.HEDGED.search(match[3] or '') or match[1] and match[3]:
        return None
    return match[2], translator._spelling((match[1] or match[3] or '').strip().removesuffix('.'))


def _measured(name, cells, unit):
    """(name, cells, unit) with the unit taken from the heading or from every cell. Cells that disagree are an error."""
    heading = HEADING_UNIT.fullmatch(name)
    if heading:
        name, unit = heading[1], unit or translator._spelling(heading[2])
    figures = [_figure(cell) if cell else None for cell in cells]
    said = {figure[1] for figure in figures if figure and figure[1]}
    if len(said | ({unit} - {''} if said else set())) > 1:
        raise SeedError(f'"{name[:40]}" is in different units ({", ".join(sorted(said | ({unit} - {""})))[:80]}), so one unit cannot be right for all of it. '
                        'Use one unit, or leave the others out.')
    if said and all(figure and figure[1] for figure, cell in zip(figures, cells) if cell and cell != '?'):
        cells, unit = [figure[0] if figure else cell for figure, cell in zip(figures, cells)], unit or said.pop()
    return name, cells, unit


def _identifies(name, numeric, cells):
    """Why a column that is not a measurement is left out, or None. Rows about different things are never calculated together."""
    words, kinds = _words(name), {(cell or '').casefold() for cell in cells}
    reference = re.search(r'_(?:id|no|code|number|ref|key)$', words)
    if numeric:
        if words in ('id', 'row_id', 'record_id', 'entry_id', 'line_id'):
            return 'it numbers the rows, so it is not a measurement'
        numbered = reference or words in {known + 'id' for known in NAME_COLUMNS}
        if numbered or words in NAME_COLUMNS:
            return MIXED if len(kinds) > 1 else 'it identifies something, so it is not a measurement' if numbered else None
        return None
    names = len(kinds) > 1 and kinds != {''} and words.split('_')[-1] not in DESCRIBING
    named = reference or words.split('_')[-1] in NAME_COLUMNS          # an SKU such as 100-20 looks like a figure, but is a name
    return MIXED if names and (named or not all(NOT_A_NAME.fullmatch(kind) for kind in kinds if kind)) else None


def _is_date(cell):
    return bool(cell) and (re.match(r'\d{4}-\d\d-\d\d(?:$|[T ])', cell) or plain_words.SLASHED.fullmatch(cell)) is not None


def _table(table, pack_id=''):
    """Sort a reader's columns into timestamps, numeric metrics, and columns that are left out with a reason."""
    columns, rows, left_out = table['columns'], table['rows'], list(table['left_out'])
    names = [name.casefold() for name in columns]
    time_name = next((name for name in TIME_COLUMNS if name in names), None)
    time_at = names.index(time_name) if time_name else None
    if time_at is None and len(rows) > 1:  # "Order date", "Day": the only column that holds nothing but dates
        dates = [at for at, name in enumerate(names) if name != 'available_at' and all(_is_date(row[at]) for row in rows)]
        time_at = dates[0] if len(dates) == 1 else None
    ready_at = names.index('available_at') if 'available_at' in names else None
    metrics, found, private = [], [], set()
    for index, name in enumerate(columns):
        cells = [row[index] for row in rows]
        if index in (time_at, ready_at):
            continue
        if not table.get('exact') and not any(cell and SHOWS_DECIMALS.match(cell) for cell in cells):
            cells = [cell and doubtful(cell) for cell in cells]
        label = f'Column "{name[:40]}"'
        kinds = {cell.casefold() for cell in cells if cell}
        plain = HEADING_UNIT.sub(r'\1', name)
        unclear = plain.endswith(WHOSE) and plain[:-1] in CALLED.get(pack_id, {})
        known = plain[:-1] if unclear else _called(plain, pack_id)
        if known in REPEATED:
            cells = [cell and re.sub(rf'(?<=[a-z%])\s+{REPEATED[known]}$', '', cell, flags=re.I) for cell in cells]
        if known == 'daily_sales':              # "150 a day": the number is plain, so only what is counted is asked about
            given = HEADING_UNIT.fullmatch(name)
            given = translator._spelling(given[2] if given else table['units'].get(name, ''))
            daily = [cell and re.fullmatch(r'([+-]?\d[\d.,]*)(?:\s*(?:/|\b(?:per|a|each|every)\b)\s*day|\s+daily)', cell, re.I) for cell in cells]
            if given.endswith('/day') or not given and all(match or not cell for match, cell in zip(daily, cells)):
                cells = [match[1] if match else cell for match, cell in zip(daily, cells)]
        # A figure the pack needs is asked about when its only cell is empty or holds words; it is not dropped.
        numeric = bool(known) and len(rows) == 1 or any(cell and (NUMBER.fullmatch(cell) or _figure(cell) or UNREADABLE.fullmatch(cell) or known and re.search(r'\d', cell)) for cell in cells)
        if names[index] in ANSWER_COLUMNS:
            left_out.append({'item': label, 'reason': 'it holds the answer, so personas must not see it'})
        elif names[index] in PRIVATE_COLUMNS:
            private |= {at for at, cell in enumerate(cells) if (cell or '').casefold() in ('true', '1', 'yes', 'private', 'personal')}
            left_out.append({'item': label, 'reason': 'it only marks which rows are private'})
        elif names[index] in TIME_COLUMNS:
            left_out.append({'item': label, 'reason': f'dates are read from "{columns[time_at]}"'})
        elif kinds and not numeric and UNIT_COLUMNS.fullmatch(_words(name)) and len(kinds) + (not all(cells)) > 1:
            shown = sorted(kinds)[:4] + ['nothing'] * (not all(cells))
            raise SeedError(f'The rows use different units or currencies ({", ".join(shown)[:80]} in "{name[:40]}"), so one unit cannot '
                            'be right for all of them. Paste only the rows that share one.')
        elif reason := _identifies(name, numeric, cells):
            left_out.append({'item': label, 'reason': reason})
        elif not any(cells) and not (known and len(rows) == 1):
            left_out.append({'item': label, 'reason': 'it is empty'})
        elif not numeric:
            left_out.append({'item': label, 'reason': 'its values are not numbers. Add it to the brief if it matters'})
        else:
            if known:                       # "60 TBC", "60 North": not a unit, so the cell is asked about as it is
                cells = [cell if not (figure := cell and _figure(cell)) or not figure[1] or HEADING_UNIT.fullmatch(f'x ({figure[1].casefold()})') else f'{cell} ' for cell in cells]
            unit = table['units'].get(name, '')
            shown, cells, unit = _measured(name, cells, translator._spelling(unit) if known == 'daily_sales' else unit)
            if known == 'daily_sales' and unit in ('days', 'weeks', 'percent'):
                unit = ''
            if known == 'daily_sales' and unit.casefold() in ('unit', 'units'):           # 200 units: a day, or in all?
                unit = 'units/day' if re.search('daily|day', _words(shown)) else ''
            found.append(cells)
            metrics.append({'name': (plain if unclear else known or re.sub(r'[\s()/%.?-]+', '_', shown).strip('_') or shown)[:64], 'unit': unit, 'use': True})
    if not metrics:
        raise SeedError('No column contains numbers, so there is nothing to measure.')
    if len(metrics) > MAX_METRICS:
        raise SeedError(f'There are {len(metrics)} number columns. The limit is {MAX_METRICS}. Paste only the ones you need.')
    if len(rows) == 1:                      # the same order as plain text, so the same facts give the same text
        known = translator.KNOWN.get(pack_id, ())
        order = sorted(range(len(metrics)), key=lambda at: (known.index(metrics[at]['name'].rstrip(WHOSE)) if metrics[at]['name'].rstrip(WHOSE) in known else len(known), at))
        metrics, found = [metrics[at] for at in order], [found[at] for at in order]
    if len(left_out) > 64:
        left_out = left_out[:63] + [{'item': f'{len(left_out) - 63} more columns', 'reason': 'not used'}]
    return {'metrics': metrics, 'left_out': left_out,
            'rows': [{'timestamp': (row[time_at] or '') if time_at is not None else '',
                      'available_at': (row[ready_at] or '') if ready_at is not None else '',
                      'values': [cells[at] or '' for cells in found], 'use': at not in private} for at, row in enumerate(rows)]}


def _shape(fields):
    """Strict schema for fields coming back from the review card; returns a clean copy."""
    def text(value, limit, label='A field'):
        if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 and char not in '\n\t' for char in value):
            raise SeedError(f'{label} is longer than {limit} characters or contains characters that cannot be used.')
        return value.strip()

    def only(value, *keys):
        if not isinstance(value, dict) or set(value) != set(keys):
            raise SeedError('The review card is out of date. Review the data again.')
        return value

    def flag(value):
        if type(value) is not bool:
            raise SeedError('The review card is out of date. Review the data again.')
        return value
    if isinstance(fields, dict) and 'removed' not in fields:
        fields = dict(fields, removed=[])          # fields saved before calculated facts existed
    only(fields, 'version', 'pack', 'input_type', 'question', 'statement', 'brief', 'cutoff', 'seed', 'metrics', 'rows', 'left_out', 'removed')
    if (type(fields['version']) is not int or fields['version'] != VERSION or fields['input_type'] not in KINDS
            or any(not isinstance(fields[key], list) for key in ('metrics', 'rows', 'left_out', 'removed')) or len(fields['removed']) > 32
            or not 1 <= len(fields['metrics']) <= MAX_METRICS or not 1 <= len(fields['rows']) <= MAX_ROWS or len(fields['left_out']) > 64):
        raise SeedError('The review card is out of date. Review the data again.')
    metrics = [{'name': text(only(item, 'name', 'unit', 'use')['name'], 64), 'unit': text(item['unit'], 64), 'use': flag(item['use'])}
               for item in fields['metrics']]
    rows = []
    for row in fields['rows']:
        only(row, 'timestamp', 'available_at', 'values', 'use')
        if not isinstance(row['values'], list) or len(row['values']) != len(metrics):
            raise SeedError('The review card is out of date. Review the data again.')
        rows.append({'timestamp': text(row['timestamp'], 64), 'available_at': text(row['available_at'], 64),
                     'values': [text(value, 2048) for value in row['values']], 'use': flag(row['use'])})
    return {'version': VERSION, 'pack': text(fields['pack'], 64), 'input_type': fields['input_type'],
            'question': ' '.join(text(fields['question'], MAX_QUESTION, 'The question').split()),
            'statement': ' '.join(text(fields['statement'], MAX_STATEMENT, 'The statement to vote on').split()), 'brief': text(fields['brief'], MAX_BRIEF, 'The brief'),
            'cutoff': text(fields['cutoff'], 64), 'seed': text(fields['seed'], 32), 'metrics': metrics, 'rows': rows,
            'removed': [text(item, 64) for item in fields['removed']],
            'left_out': [{'item': text(only(item, 'item', 'reason')['item'], 200), 'reason': text(item['reason'], 200)}
                         for item in fields['left_out']]}


def _moment(value):
    try:
        return timestamp(value)[1]
    except (ValueError, OverflowError):
        return None


def _numbers(rows):
    shown = ', '.join(str(number) for number in rows[:8])
    return ('row ' if len(rows) == 1 else 'rows ') + shown + (f' and {len(rows) - 8} more' if len(rows) > 8 else '')


def prepare(fields, asked=None, limit=TEXT_LIMIT):
    """Validate the fields and build the exact text. ``missing`` is empty only when a run may start.

    ``plain`` and ``fact`` are the short list the user checks; ``asking`` is the one question to put to them first.
    A suggested plan answers a question (``asked``) instead of voting on a statement, and drops no row by itself."""
    result = _prepare(fields, asked, limit)
    ready = not result['missing']
    return dict(result, asking=plain_words.asking(result['fields'], result['missing']), plain=plain_words.summary(result) if ready else [],
                fact=plain_words.important(result['facts']) if ready else None,
                suggested=plain_words.suggestions(result['fields']['pack'], result['fields']['question']))


def _prepare(fields, asked=None, limit=TEXT_LIMIT):
    fields = _shape(fields)
    pack = find_pack(fields['pack'])
    for row in fields['rows']:             # "65 days" typed as an answer: the number, and its unit if that is what was asked for
        for index, metric in enumerate(fields['metrics']):
            figure = _figure(row['values'][index]) if len(fields['rows']) == 1 else None
            if figure and figure[1] and metric['unit'] in ('', figure[1]) and HEADING_UNIT.fullmatch(f'x ({figure[1].casefold()})'):
                row['values'][index], metric['unit'] = figure[0], '' if metric['name'] == 'daily_sales' and figure[1] in ('unit', 'units') else figure[1]
    missing, used, left_out = [], [], list(fields['left_out'])

    def ask(field, message):
        missing.append({'field': field, 'message': message})
    if asked is not None:
        pass
    elif not fields['statement']:
        ask('statement', 'Write the statement personas will vote on, for example: Switch to the backup supplier now.')
    elif fields['statement'].endswith('?'):
        ask('statement', 'Personas can only support or oppose, so write a statement instead of a question.')
    if not re.fullmatch(r'[0-9]{1,19}', fields['seed']) or int(fields['seed']) >= 2 ** 63:
        ask('seed', f'The random seed must be a whole number from 0 to {2 ** 63 - 1}.')
    cutoff = _moment(fields['cutoff']) if fields['cutoff'] else None
    if fields['cutoff'] and fields['input_type'] == 'text':
        ask('cutoff', 'Plain text has no dates Maximus can filter by, so a cutoff cannot be applied. Clear it, or paste CSV or JSON with timestamps.')
    elif fields['cutoff'] and cutoff is None:
        ask('cutoff', 'The cutoff needs a date, time and time zone, for example 2026-03-01T09:00:00Z.')

    chosen = [index for index, metric in enumerate(fields['metrics']) if metric['use']]
    names = [fields['metrics'][index]['name'].casefold() for index in chosen]
    for index, metric in enumerate(fields['metrics']):
        if not metric['use']:
            left_out.append({'item': f'Metric "{metric["name"]}"', 'reason': 'not ticked'})
            continue
        if not METRIC.fullmatch(metric['name']):
            ask(f'metrics.{index}.name', f'Rename the metric "{metric["name"][:40]}": use letters, numbers and _, at most 32, starting with a letter.')
        elif names.count(metric['name'].casefold()) > 1:
            ask(f'metrics.{index}.name', f'Two metrics are called "{metric["name"]}". Untick one, or rename it.')
        if not metric['unit']:
            ask(f'metrics.{index}.unit', f'What unit is "{metric["name"][:40]}" in? For example USD, days or units.')
        elif not UNIT.fullmatch(metric['unit']):
            ask(f'metrics.{index}.unit', f'Shorten the unit for "{metric["name"][:40]}" to 16 characters or fewer, using letters, numbers and symbols such as % or /.')
    if not chosen:
        ask('metrics', 'Use at least one metric.')

    rows = []
    for number, row in enumerate(fields['rows'], 1):
        if not row['use']:
            left_out.append({'item': f'Row {number}', 'reason': 'not ticked (you left it out, or it is marked private)'})
            continue
        moment = _moment(row['timestamp']) if row['timestamp'] else None
        ready = _moment(row['available_at']) if row['available_at'] else moment
        if cutoff is not None and moment is not None and ready is not None and max(moment, ready) > cutoff:
            left_out.append({'item': f'Row {number} ({row["timestamp"]})', 'reason': 'it is from after the cutoff'})
            continue
        rows.append((number, row, moment, ready))
    if not rows:
        ask('rows', 'No rows are left to use. Tick a row or change the cutoff.')
    dated = len(rows) > 1 or bool(fields['cutoff']) and fields['input_type'] != 'text'
    without = [number for number, row, _, _ in rows if not row['timestamp']] if dated else []
    if without:
        ask(f'rows.{without[0] - 1}.timestamp', f'Add a timestamp to {_numbers(without)}, for example 2026-03-01T09:00:00Z, or untick it.')
    unclear = [number for number, row, moment, ready in rows if row['timestamp'] and moment is None or row['available_at'] and ready is None]
    if unclear:
        ask(f'rows.{unclear[0] - 1}.timestamp', f'The timestamp in {_numbers(unclear)} needs a date, time and time zone, for example 2026-03-01T09:00:00Z.')
    for index in chosen:
        name = fields['metrics'][index]['name'][:40]
        empty = [number for number, row, _, _ in rows if not row['values'][index]]
        if empty:
            ask(f'rows.{empty[0] - 1}.values.{index}', f'"{name}" is empty in {_numbers(empty)}. Enter the value or untick it.')
        wrong = [number for number, row, _, _ in rows if row['values'][index] and not _is_number(row['values'][index])]
        if wrong:
            ask(f'rows.{wrong[0] - 1}.values.{index}', f'"{name}" is not a plain number in {_numbers(wrong)}. Write it like 1234.5.')

    result = {'fields': fields, 'missing': missing, 'text': None, 'text_sha256': None, 'bytes': None, 'limit': limit,
              'used': used, 'left_out': left_out, 'example': None, 'facts': [], 'removed': [], 'skipped': [],
              'pack': {'id': pack.id, 'name': pack.name, 'sha256': pack.sha256, 'personas': len(pack.agents)},
              'warning': WARNINGS.get(pack.id, '')}
    if missing:
        return result
    if all(moment is not None for _, _, moment, _ in rows):
        rows.sort(key=lambda item: (item[2], item[0]))
    facts, skipped = calculate(fields['pack'], [fields['metrics'][index] for index in chosen],
                               [{'moment': moment, 'values': [row['values'][index] for index in chosen]} for _, row, moment, _ in rows],
                               mixed=any(item['reason'] == MIXED for item in fields['left_out']))
    removed = [fact for fact in facts if fact['id'] in fields['removed']]
    facts = [fact for fact in facts if fact['id'] not in fields['removed']]
    result.update(facts=facts, removed=removed, skipped=skipped)
    left_out += [{'item': f'Calculated fact: {fact["text"]}', 'reason': 'you removed it'} for fact in removed]
    kept = len(rows)
    if asked is not None:
        size = _size(_compose(fields, chosen, rows, len(rows), facts, asked))
        if size > limit:
            ask('brief', f'The text is {size} bytes, and a plan can use at most {limit}.')
            return dict(result, bytes=size)
    while asked is None and kept and _size(_compose(fields, chosen, rows[-kept:], len(rows), facts)) > TEXT_LIMIT:
        kept -= 1
    if not kept:
        over = _size(_compose(fields, chosen, rows[-1:], len(rows), facts)) - TEXT_LIMIT
        ask('brief', f'The text is {over} bytes over the {TEXT_LIMIT}-byte limit. Shorten the brief or question, use fewer metrics, or remove a calculated fact.')
        return result
    for number, row, _, _ in rows[:-kept]:
        left_out.append({'item': f'Row {number}' + (f' ({row["timestamp"]})' if row['timestamp'] else ''),
                         'reason': f'no room: the engine reads at most {TEXT_LIMIT} bytes, so the newest rows are kept'})
    text = _compose(fields, chosen, rows[-kept:], len(rows), facts, asked)
    used += ['Statement' if asked is None else 'The question for the plan'] + ['Question'] * bool(fields['question']) + ['Brief'] * bool(fields['brief'])
    used += [f'Row {number}: ' + ', '.join(([row['timestamp']] if row['timestamp'] else [])
             + [f'{fields["metrics"][index]["name"]} {row["values"][index]} {fields["metrics"][index]["unit"]}' for index in chosen])
             for number, row, _, _ in rows[-kept:]]
    first = min(pack.agents, key=lambda agent: agent.id)
    with ballots.facts_first():
        example = ballots.FACTS_INSTRUCTION + '\n\n' + ballots.task(text, first, pack.instructions)
    result.update(text=text, text_sha256=digest(text), bytes=_size(text), total=len(rows),
                  data={'metrics': [dict(name=fields['metrics'][index]['name'], unit=fields['metrics'][index]['unit']) for index in chosen],
                        'rows': [{'timestamp': row['timestamp'], 'values': [row['values'][index] for index in chosen]}
                                 for _, row, _, _ in rows[-kept:]]},
                  example=example)
    return result


def _is_number(value):
    return len(value) <= 32 and NUMBER.fullmatch(value) is not None and math.isfinite(float(value))


def _size(text):
    return len(canonical(text).encode())


# Supply figures are written as the sentences the personas were tested with: field names such as backup_lead_time were
# misread (docs/persona-vote-findings.md). Change the wording only with a new vote test.
SENTENCES = {
    'stock_on_hand': ('days', 'Stock on hand will last {}.'),
    'daily_sales': ('units/day', 'Daily sales are {} units.'),
    'normal_lead_time': ('days', 'The current supplier normally takes {} to deliver.'),
    'current_delay': ('days', 'The current supplier is {} late.'),
    'backup_lead_time': ('days', 'The backup supplier takes {} to deliver.'),
    'backup_extra_cost': ('percent', 'The backup supplier costs {} percent more than the current supplier.'),
}


def _line(pack, metric, value):
    """One figure as a plain sentence for a known supply figure in its expected unit, otherwise "name: value unit"."""
    kind, sentence = SENTENCES.get(metric['name'].casefold(), (None, None))
    unit = metric['unit'].casefold()
    if pack == 'supply_chain' and not value.startswith('-'):
        if kind == 'days' and unit in ('day', 'days'):
            return '- ' + sentence.format(f'{value} day{"" if value == "1" else "s"}')
        if kind == 'units/day' == unit or kind == 'percent' and unit in ('percent', '%'):
            return '- ' + sentence.format(value)
    return f'- {metric["name"]}: {value} {metric["unit"]}'


def _compose(fields, chosen, rows, total, facts, asked=None):
    metrics = fields['metrics']
    lines = ['Statement to vote on: ' + fields['statement'] if asked is None else 'Question to answer with a plan: ' + asked]
    if fields['question']:
        lines.append('Question: ' + fields['question'])
    if fields['brief']:
        lines += ['Situation:', fields['brief']]
    if len(rows) == total == 1:
        _, row, _, _ = rows[0]
        lines.append(f'Data ({row["timestamp"]}):' if row['timestamp'] else 'Data:')
        lines += [_line(fields['pack'], metrics[index], row['values'][index]) for index in chosen]
    else:
        lines.append(f'Data (oldest first, {"all" if len(rows) == total else "newest"} {len(rows)} of {total} rows):')
        lines.append(' | '.join(['timestamp'] + [f'{metrics[index]["name"]} ({metrics[index]["unit"]})' for index in chosen]))
        lines += [' | '.join([row['timestamp']] + [row['values'][index] for index in chosen]) for _, row, _, _ in rows]
    if facts:
        lines += [HEADING] + [f'- {fact["text"]}' + (f' (assumes {fact["assumption"]})' if fact['assumption'] else '') for fact in facts]
    return '\n'.join(lines)
