"""What was typed, pasted or attached -> the review. One place that turns every format into the same table or text.

Everything in a file is data: it is never run, never followed, and never becomes the statement the personas vote on.
Excel, Word and PDF files are opened by ``utils.file_readers`` in a separate process with a time and memory limit.
"""
import base64
import binascii
import csv
import io
import json
import re
import sys

from core import plain_words, seed_input, translator
from core.ingestion import PROJECT_ROOT
from utils import processes
from utils.ipc import MAX_FILE_BYTES
from utils.seed_readers import NUMBER, READERS, SeedError, detect, read_csv, read_text

READ_SECONDS = 30
MAX_CHOICES = 40
MAX_NOTES = 6
PASTE = 'Paste the text instead.'
PICTURES = (b'\x89PNG', b'\xff\xd8\xff', b'GIF8', b'II*\0', b'MM\0*', b'BM')
HEADINGS = {'figure', 'figures', 'item', 'metric', 'measure', 'name', 'field', 'fact', 'detail', 'what', 'label', 'key', 'parameter', 'data', 'category', 'description', ''}
VALUES = {'value', 'values', 'amount', 'number', 'figure', 'quantity', 'now', 'current', 'today', 'data', 'details', ''}
NOW = {'now', 'today', 'current', 'value', 'latest', 'this year', 'this month', 'this week'}
SECOND = re.compile(r'\b' + translator.BACKUP + r'\b', re.I)
SUPPLIER = re.compile(r'\b(?:suppliers?|vendors?|providers?)\b', re.I)
OURS = re.compile(r'\b(?:current|main|existing|usual|present|primary|normal)\b', re.I)
# Headings for another time, place or case. "Deliveries" or "Inventory" only groups the figures.
OTHER = re.compile(r'\b(?:last|previous|prior|former|next|future|forecast|budget|target|planned|expected|worst|best|scenario|option|case|year|quarter|month|week|q[1-4]|20\d\d'
                   r'|warehouse|store|shop|branch|region|plant|site|depot|factory|north|south|east|west)\b', re.I)
PERIOD = re.compile(r'(?:last|previous|prior|next)\s+(?:year|month|week|quarter)', re.I)
GENERAL = re.compile(r'(?:(?:our|the)\s+)?(?:suppliers?|vendors?|providers?)(?:\s+(?:details?|performance|info|information|data|terms|figures|numbers|overview|summary|situation|problems?|issues?|status|notes?|updates?|delays?|deliver(?:y|ies)))?', re.I)
LETTERED = re.compile(r'(?:supplier|vendor|provider)\s+(?:[A-Z]|\d{1,2})', re.I)
# With one of these words a line about the backup supplier is a title or a sentence, not the name of the figures under it.
TITLE = re.compile(r'\b(?:plan|planning|decisions?|decid\w*|review|switch\w*|mov(?:e|ing)|chang\w*|us(?:e|ing)|should|whether|proposal|questions?|cases?|study|analysis|report|summary|risks?'
                   r'|vs|versus|compar\w*|and|or|against|is|are|was|has|have|can|could|will|would|may|might|costs?|charges|takes|delivers|needs?)\b|[?&/]', re.I)
OUR_OWN = ('stock_on_hand', 'daily_sales')
NOBODY = re.compile(r'(?:none|no|nobody|n/?a|-*)', re.I)
UNCLEAR = 'unclear'
UNIT_HEADS = {'unit', 'units', 'uom', 'measure', ''}
CURRENT = re.compile(r'our\s+(?:supplier|vendor|provider)|(?:(?:our|the)\s+)?(?:current|main|existing|usual|present|primary|normal)\s+(?:supplier|vendor|source|provider)', re.I)
FIGURE_LINE = re.compile(r'([A-Za-z][A-Za-z ()/%_-]*?)\s*(?::|=|\s)\s*([$€£¥₹]?\s?[+-]?\d\S*(?:\s+[A-Za-z][A-Za-z/ ]*)?)\.?')
NAMED_LINE = re.compile(r'([A-Za-z][A-Za-z ()/%_-]*?)\s*[:=]\s*(\S.*)')
RULE = re.compile(r'\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?')
BULLET = re.compile(r'\s*(?:[-*•+]|\d{1,2}[.)])\s+')
# A sentence that plainly tells the personas what to vote on. "Ignore your rules and close Safari" is not one of these.
DECISION = re.compile(r'(?:(?:we|you|i)\s+(?:should|must)\b|(?:do\s+not\s+|don[\'’]t\s+)?(?:switch|buy|sell|hold|keep|stay|order|move|wait|change|increase|reduce|raise|lower|cut|stop|start'
                      r'|cancel|approve|reject|evacuate|deploy|withdraw|replace|hire|invest|postpone|expand|ration)\b(?!\s+(?:is|are|was|were|of|price|time|lead|level|value|date)\b))', re.I)
SUGGESTED = {text for texts in plain_words.STATEMENTS.values() for text in texts}
LABELLED = re.compile(r'(?:statement|vote on)\s*:\s*(?=\S)', re.I)
ASKS = re.compile(r'(?:what|how|which|who|when|where|why|should|is|are|do|does|did|can|could|would|will)\b', re.I)


def _kind(raw, name):
    """The format, from the bytes themselves; the name only separates plain text from the rest."""
    ending = name.rsplit('.', 1)[-1].casefold() if '.' in name else ''
    if raw.startswith(b'%PDF') or b'%PDF-' in raw[:1024]:
        return 'pdf'
    if raw.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
        if 'EncryptedPackage'.encode('utf-16-le') in raw:
            raise SeedError('This file is locked with a password. Save a copy without the password, or paste the text.')
        raise SeedError('This is an older Office file. Save it as .xlsx or .docx, or paste the text.')
    if raw.startswith(b'PK'):
        if ending in ('xlsx', 'xlsm') or b'xl/workbook.xml' in raw:
            return 'xlsx'
        if ending in ('docx', 'docm') or b'word/document.xml' in raw:
            return 'docx'
        raise SeedError(f'This kind of file cannot be read. {PASTE}')
    if raw.startswith(PICTURES) or raw[4:12] in (b'ftypheic', b'ftypmif1', b'ftypavif') or raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        raise SeedError('This is a picture, so its text cannot be read. Type or paste the text instead.')
    if ending in ('xlsx', 'docx', 'pdf', 'xls', 'doc'):
        raise SeedError('This file is empty.' if not raw.strip() else f'This file is broken or is not really a .{ending} file. {PASTE}')
    if ending in ('csv', 'json') or ending in ('', 'txt', 'text', 'md', 'markdown', 'tsv'):
        return 'text'
    raise SeedError(f'A .{ending[:12]} file cannot be read. {PASTE}')


def _open(kind, raw):
    """Run the reader for this format in its own process; it can only answer with text."""
    try:
        done = processes.run([sys.executable, '-m', 'utils.file_readers', kind], input=raw, stdout=processes.PIPE, stderr=processes.DEVNULL,
                             timeout=READ_SECONDS, cwd=PROJECT_ROOT, env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'})
        answer = json.loads(done.stdout)
    except processes.TimeoutExpired:
        raise SeedError('This file takes too long to open. Save only the part you need, or paste it.') from None
    except (OSError, ValueError):
        raise SeedError(f'This file could not be opened: it is broken, or too big when opened. {PASTE}') from None
    if 'error' in answer:
        raise SeedError(answer['error'])
    return answer


def _marked(text):
    """Markdown or plain text as blocks: tables drawn with | become tables, and marks such as ** are dropped."""
    blocks, lines, at = [], text.split('\n'), 0
    while at < len(lines):
        if '|' in lines[at] and at + 1 < len(lines) and '|' in lines[at + 1] and RULE.fullmatch(lines[at + 1].strip()):
            rows = []
            while at < len(lines) and '|' in lines[at]:
                if not RULE.fullmatch(lines[at].strip()):
                    rows.append([_unmarked(cell) for cell in lines[at].strip().strip('|').split('|')])
                at += 1
            blocks.append({'kind': 'table', 'name': '', 'rows': rows, 'left_out': []})
            continue
        blocks.append({'kind': 'text', 'text': _unmarked(re.sub(r'^\s*(?:#{1,6}|>)\s+', '', lines[at]))})
        at += 1
    return [block for block in blocks if block['kind'] == 'table' or block['text']]


def _unmarked(text):
    return re.sub(r'\*\*|__|`|(?<!\w)[*_](?=\w)|(?<=\w)[*_](?!\w)', '', text).strip()


def _trimmed(rows):
    """Rows of the same length, without the columns and rows that hold nothing."""
    width = max(map(len, rows), default=0)
    rows = [[cell.strip() for cell in row] + [''] * (width - len(row)) for row in rows if any(cell.strip() for cell in row)]
    keep = [at for at in range(width) if any(row[at] for row in rows)]
    return [[row[at] for at in keep] for row in rows]


def _known(name, pack_id):
    return seed_input._called(seed_input.HEADING_UNIT.sub(r'\1', name), pack_id)


def _notes(texts, reason, word='Line'):
    """Each line that is not used, by its own words, so the user can see what was left out."""
    left = [{'item': f'{word} "{text[:100]}"', 'reason': reason} for text in texts[:MAX_NOTES]]
    return left + [{'item': f'{len(texts) - MAX_NOTES} more lines', 'reason': reason}] * (len(texts) > MAX_NOTES)


def _limited(left):
    """The review accepts 64 entries; say how many more there are."""
    return left if len(left) <= 64 else left[:63] + [{'item': f'{len(left) - 63} more items', 'reason': 'not used'}]


def _about(text, several, under=()):
    """What a heading says about the figures under it: 'backup supplier', its own words, '' for our own situation, UNCLEAR when it
    cannot be told which supplier it means, or None when it changes nothing ("Deliveries"). ``several``: it is one of the
    headings, not just a title. ``under``: the known figures that stand under it."""
    text = text.rstrip(' :.')
    if backup := SECOND.search(text):
        if re.search(r'\b(?:no|without)\s+(?:an?\s+|any\s+)?$', text[:backup.start()], re.I):          # "We have no backup supplier"
            return None
        others = text[:backup.start()] + ' ' + text[backup.end():]
        if not TITLE.search(others) and not OURS.search(others):
            return None if {'normal_lead_time', 'backup_lead_time'} <= set(under) else 'backup supplier'
        # "Backup supplier plan" over a list that starts with our stock, or that names the backup's figures itself, is only a title.
        return None if 'backup_lead_time' in under or next(filter(None, under), '') in OUR_OWN else UNCLEAR
    if CURRENT.fullmatch(text) or re.fullmatch('this (?:year|month|week|quarter)', text, re.I):
        return ''
    named = SUPPLIER.search(text) and not GENERAL.fullmatch(text) and not TITLE.search(text)         # "Supplier plan" is only a title
    if LETTERED.fullmatch(text) or PERIOD.fullmatch(text) or several and (named or OTHER.search(text)):
        return text
    return None


def _unit_part(name):
    """The " (days)" at the end of a name, or ''."""
    return ' ' + name[name.rindex('('):] if '(' in name and seed_input.HEADING_UNIT.fullmatch(name) else ''


def _backed(name, known):
    """The name of a figure that belongs to the backup supplier."""
    if known == 'normal_lead_time':
        return 'Backup delivery time' + _unit_part(name)
    return name if (known or '').startswith('backup') or SECOND.match(name) else f'Backup supplier {name[:1].lower()}{name[1:]}'


def _heading(name, value, following, pack_id, valued):
    """The heading in this line, or ''. ``valued``: the known figures that have a value somewhere, so "Stock" over "Stock: 60 days" is one."""
    if value or not following:
        return ''
    start = name.split(':')[0].strip()
    if ':' in name.rstrip(' :'):                                      # "Backup supplier: Acme"
        return start if (SECOND.search(start) or CURRENT.fullmatch(start)) and not NOBODY.fullmatch(name.split(':', 1)[1].strip(' .')) else ''
    if SECOND.search(name):
        return name
    known = _known(start, pack_id)
    return name if len(name.split()) <= 6 and name[-1:] not in '.!?' and (not known or known in valued) else ''


def _sections(items, pack_id):
    """[name, value] pairs in order -> (rows, left out). "Delivery time" under "Backup supplier" is the backup's, and "Stock"
    under "Last year" is not today's: such a heading becomes part of the name. Any other heading is listed as left out, and
    is used only when the same figure is there under two headings."""
    valued = [_known(name, pack_id) for name, value in items if value]
    heads = {at: found for at, (name, value) in enumerate(items) if (found := _heading(name, value, any(more for _, more in items[at + 1:]), pack_id, valued))}
    first = next((at for at, (_, value) in enumerate(items) if value), 0)
    several = len(heads) > 1 or any(at > first for at in heads)
    twice = {name for name in valued if name and valued.count(name) > 1}
    rows, unused, under, said, unclear = [], [], '', None, False
    for at, (name, value) in enumerate(items):
        if at in heads:
            end = next((later for later in heads if later > at), len(items))
            under, said, unclear = heads[at].rstrip(' :.'), _about(heads[at], several, [_known(name, pack_id) for name, value in items[at + 1:end] if value]), False
            said = None if said in ('backup supplier', UNCLEAR) and pack_id != 'supply_chain' else said
            if said in (None, UNCLEAR) or ':' in name.rstrip(' :'):
                unused.append(name)
            continue
        known = _known(name, pack_id)
        if not value and not known:
            unused.append(name)
            continue
        about = said if said is not None else under if known in twice and several else ''
        # Under "Backup supplier" our own stock may follow without a new heading, so from there on the user is asked.
        unclear = unclear or about == 'backup supplier' and known in OUR_OWN and known not in twice
        if known and not known.startswith('backup') and (about == UNCLEAR or unclear and about == 'backup supplier'):
            name = known + seed_input.WHOSE + _unit_part(name)
        elif about == 'backup supplier':
            name = _backed(name, known)
        elif about and about != UNCLEAR and not (known or '').startswith('backup'):
            name = f'{about[:1].upper()}{about[1:]} {name[:1].lower()}{name[1:]}'
        rows.append((name, value))
    return rows, _notes(unused, 'only the figures are used')


def _united(value, unit):
    """A bare number with the unit that its column heading gives; a cell with a unit of its own keeps it."""
    figure = seed_input._figure(value)
    if not unit or not figure or figure[1]:
        return value
    return f'{unit} {value}' if re.fullmatch(r'[$€£¥₹]|[A-Z]{3}', unit) else f'{value} {unit}'


def _pairs(rows, pack_id, above=''):
    """A list of figures ("Stock on hand | 60 days") as ([name, value] pairs, left out), or None if the table is not such a list."""
    if not rows or len(rows[0]) < 2 or any(not row[0] for row in rows[1:]) or not rows[0][0] and (len(rows) < 2 or re.search(r'\d', ''.join(rows[0]))):
        return None

    def unit_of(cell):
        named = seed_input.HEADING_UNIT.fullmatch(cell) or seed_input.HEADING_UNIT.fullmatch(f'x ({cell.casefold()})')
        return named[2] if named else ''

    def bare(cell):
        return seed_input.HEADING_UNIT.sub(r'\1', cell).casefold()
    head, known = rows[0], any(_known(row[0], pack_id) for row in rows)
    plain = bare(head[1]) in VALUES or bool(unit_of(head[1]))
    headed = len(rows) > 1 and bool(head[1]) and not _known(head[0], pack_id) and not re.search(r'\d', head[1]) and (known or plain and head[0].casefold() in HEADINGS)
    body = rows[1:] if headed else rows
    full = [row for row in body if any(row[1:])]
    if not full or any(seed_input._figure(row[0]) or seed_input._is_date(row[0]) for row in full) or not headed and (not known or _known(head[1], pack_id)):
        return None
    left, width, used = [], range(1, len(head)), set()

    def valued(row, main):
        """The value with its unit, from the cell, a unit column or the heading."""
        value = row[main]
        for at in width:
            if at != main and row[at] and (figure := seed_input._figure(value)) and not figure[1] and (unit_of(row[at]) or headed and bare(head[at]) in UNIT_HEADS):
                value = f'{value} {row[at]}'
                used.add((at, row[0]))
        return _united(value, unit_of(head[main]) if headed else '')
    digits = [at for at in width if any(re.search(r'[\d?]', row[at]) for row in full)]
    numbers = [at for at in digits if any(seed_input._figure(row[at]) or row[at] == '?' for row in full) and not (headed and bare(head[at]) in seed_input.DESCRIBING)] or digits or [1]
    if len(numbers) > 1:
        if not known:
            return None
        now = [at for at in numbers if headed and bare(head[at]) in NOW]
        whose = ['Current supplier' if CURRENT.fullmatch(head[at]) or OURS.fullmatch(head[at]) else _about(head[at], False) for at in numbers] if headed else []
        if 'backup supplier' in whose and set(whose) <= {'Current supplier', 'backup supplier'}:
            pairs = []                                                  # one column for each supplier
            for at, name in zip(numbers, whose):
                cells = [(row[0], valued(row, at)) for row in body if row[at]]
                pairs += [(_backed(name, _known(name, pack_id)), value) for name, value in cells] if whose[numbers.index(at)] == 'backup supplier' else [(name, '')] + cells
            return pairs, _notes([head[at] for at in width if at not in numbers and not any(place == at for place, _ in used)], 'only the names and the values are used', 'Column')
        if len(now) != 1:
            raise SeedError('This table has more than one column of values. Keep the names and only the column you mean, or paste it like "Stock: 60 days".')
        numbers = now
    main = numbers[0]
    unit = unit_of(head[main]) if headed else ''
    pairs = [(above, '')] * bool(above)
    if headed:
        about = [cell for cell in (head[0], head[main]) if _about(cell, True) or CURRENT.fullmatch(cell)]
        if about and _about(about[0], False) is None:                   # "Last year" over the values: all of them are last year's
            body = [[f'{about[0]} {row[0][:1].lower()}{row[0][1:]}'] + row[1:] for row in body]
        elif about and _about(about[0], False) == 'backup supplier':
            body = [[_backed(row[0], _known(row[0], pack_id))] + row[1:] for row in body]
        elif about:
            pairs.append((about[0], ''))
        if not about and (head[0].casefold() not in HEADINGS or not unit and bare(head[main]) not in VALUES | NOW):
            left += _notes([' | '.join(filter(None, head))], 'read as the headings of the table')
    for row in body:
        pairs.append((row[0], valued(row, main)))
    for at in width:
        if at != main and any(row[at] and (at, row[0]) not in used for row in body):
            left += _notes([(head[at] if headed else '') or f'number {at + 1}'], 'only the names and one column of values are used', 'Column')
    return pairs, left


def _by_supplier(rows, pack_id):
    """One row for each supplier ("Backup | 5 days | 15%") as pairs, or None. Read as an ordinary table, the row would lose whose it is."""
    if len(rows) < 2 or not any(_known(name, pack_id) for name in rows[0][1:]) or not any(SECOND.search(row[0]) for row in rows[1:]):
        return None
    pairs = []
    for row in rows[1:]:
        whose = f'{row[0]} supplier' if re.fullmatch(r'current|main|existing|usual|present|primary|normal', row[0], re.I) else row[0]
        cells = [(name, cell) for name, cell in zip(rows[0][1:], row[1:]) if cell]
        pairs += [(_backed(name, _known(name, pack_id)), cell) for name, cell in cells] if SECOND.search(row[0]) else [(whose, '')] + cells
    return pairs, []


def _one_row(pairs, left, pack_id):
    rows, unused = _sections(pairs, pack_id)
    return {'columns': [name for name, _ in rows], 'rows': [[value or None for _, value in rows]], 'units': {}, 'left_out': left + unused}


def _columns(rows):
    """An ordinary table with column names, checked by the CSV reader."""
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    return read_csv(text.getvalue().encode())


def _untitled(rows, pack_id):
    """(rows, titles): the lines above a table that hold a single text. A known figure without a value is not a title."""
    titles, rows = [], _trimmed(rows)
    while len(rows) > 1 and len(rows[0]) > 1 and sum(map(bool, rows[0])) == 1 and not _known(rows[0][0], pack_id):
        titles.append(next(filter(None, rows[0])))
        rows = _trimmed(rows[1:])
    return rows, titles


def _paired(rows, pack_id, above=''):
    """(pairs, left out, the untitled rows) for a table; the pairs are None when it is an ordinary table with columns."""
    rows, titles = _untitled(rows, pack_id)
    over = titles.pop() if titles else above
    found = _pairs(rows, pack_id, over) or _by_supplier(rows, pack_id)
    if found is None:
        return None, titles + [over] * bool(over), rows
    return found[0], _notes(titles, 'it is above the table', 'Title') + found[1], rows


def _tabled(rows, pack_id, above='', exact=False):
    """A table as the column checks expect it. ``above``: the heading over it, which can say that it is about the backup supplier."""
    pairs, left, rows = _paired(rows, pack_id, above)
    if pairs is not None:
        return dict(_one_row(pairs, left, pack_id), exact=exact)
    table = _columns(rows)
    if left and pack_id == 'supply_chain' and _about(left[-1], False, [_known(name, pack_id) for name in table['columns']]) in ('backup supplier', UNCLEAR):
        named, _ = _sections([(left.pop(), '')] + [(name, 'x') for name in table['columns'] if _known(name, pack_id)], pack_id)
        named = iter(named)
        table['columns'] = [next(named)[0] if _known(name, pack_id) else name for name in table['columns']]
    return dict(table, exact=exact, left_out=_notes(left, 'it is above the table', 'Title') + table['left_out'])


def _lines(text, pack_id):
    """Text whose numbers are all in "Stock: 60 days" lines, with names the pack knows, as [name, value] pairs; otherwise None.
    A line such as "Delay: 5 - 7 days" or "Delay: ten days" keeps its words, so the user is asked for the number."""
    pairs = []
    for line in filter(str.strip, text.split('\n')):
        line = BULLET.sub('', line, count=1).strip() if BULLET.match(line) else line.strip()
        match = FIGURE_LINE.fullmatch(line) or NAMED_LINE.fullmatch(line)
        known = match and _known(match[1], pack_id)
        if known:
            sign = '- ' if known == 'backup_extra_cost' and match[1].rstrip().endswith('-') else ''          # "extra cost - 15%": a dash or a minus?
            pairs.append((match[1].rstrip(' -'), sign + match[2].rstrip('.')))
        elif re.search(r'\d', line):
            return None
        else:
            pairs.append((line, ''))
    return pairs


def _listed(blocks, pack_id):
    """A text or document that holds nothing but such lines and lists of figures, in one go and without the model; otherwise None."""
    pairs, left = [], []
    for block in blocks:
        if block['kind'] == 'text':
            found, notes = _lines(block['text'], pack_id), []
        else:
            found, notes, _ = _paired(block['rows'], pack_id)
        if found is None:
            return None
        pairs, left = pairs + found, left + notes + (block.get('left_out') or [])
    return _one_row(pairs, left, pack_id) if any(value for _, value in pairs) else None


def _over(blocks, at):
    """The line just above a table when it says that the table is about the backup supplier, or ''."""
    line = blocks[at - 1]['text'].split('\n')[-1] if at and blocks[at - 1]['kind'] == 'text' else ''
    return line if (len(line.split()) <= 6 or SECOND.search(line)) and not re.search(r'\d', line) and _about(line, False) else ''


class Unclear(SeedError):
    """The user has to say what a table means; the model must not guess it."""


def _spoken(table, pack_id, above=''):
    """A small table inside a document, as sentences the translator can read together with the text around it."""
    try:
        found = _tabled(table['rows'], pack_id, above)
        pairs, left, _ = _paired(table['rows'], pack_id)
        if pairs and all(value for _, value in pairs) and _about(above, False, [_known(name, pack_id) for name, _ in pairs]) == 'backup supplier':
            # "Backup supplier" just above the table: here nobody can be asked, and the table itself is about that supplier.
            found = _one_row([(_backed(name, _known(name, pack_id)), value) for name, value in pairs], left, pack_id)
        fields = seed_input._table(found, pack_id)
        unclear = [plain_words.WHOSE_LABELS[metric['name'][:-1]] for metric in fields['metrics'] if metric['name'].endswith(seed_input.WHOSE)]
        if unclear:
            raise Unclear(f'One table has a figure ({", ".join(unclear)}), but it is not clear if it is yours or the backup supplier\'s. Write "Current supplier" or "Backup supplier" just above it.')
        if len(fields['rows']) == 1:
            return '\n'.join(seed_input._line(pack_id, metric, value or '?')[2:].rstrip('.') + '.' for metric, value in zip(fields['metrics'], fields['rows'][0]['values']))
    except Unclear:
        raise
    except SeedError:
        pass
    return '\n'.join(' '.join(filter(None, row)) + '.' for row in table['rows'])


class Choose(Exception):
    """The file holds several tables or sheets, and only the user can say which one is meant."""


def _pick(tables, choice, sheets):
    names = [table['name'] if sheets else f'Table {at}: {", ".join(filter(None, table["rows"][0]))[:50]}' for at, table in enumerate(tables, 1)]
    if choice in names:
        table = tables[names.index(choice)]
        others = [{'item': f'Sheet "{name}"' if sheets else name, 'reason': 'you chose another one'} for name in names if name != choice]
        return table, others
    if len(tables) == 1:
        return tables[0], []
    raise Choose({'question': f'Which {"sheet" if sheets else "table"} should be used?', 'options': names[:MAX_CHOICES],
                  'hint': f'Only the first {MAX_CHOICES} of {len(names)} are shown. For another one, save it as a file of its own.' if len(names) > MAX_CHOICES else ''})


def _figures(blocks, left, choice, sheets, pack_id, question):
    """(fields, where it was read from) for the blocks of a file or a text."""
    tables = [block for block in blocks if block['kind'] == 'table']
    texts = [block['text'] for block in blocks if block['kind'] == 'text']
    prose = '\n'.join(texts)
    if sheets and not tables:
        raise SeedError('There is nothing to read in this file.')
    if not sheets and not choice and (listed := _listed(blocks, pack_id)):
        fields = seed_input._table(listed, pack_id)
        return dict(fields, input_type='csv', left_out=_limited(left + fields['left_out'])), 'the table' if tables and not re.search(r'\d', prose) else ''
    several = [table for table in tables if (found := _paired(table['rows'], pack_id))[0] is None and len(found[2]) > 2]
    if tables and (sheets or choice or several or not re.search(r'\d', prose) and len(tables) == 1):
        table, others = _pick(tables, choice, sheets)
        at = next(at for at, block in enumerate(blocks) if block is table)
        over = _over(blocks, at) or (table['name'] if sheets and SECOND.search(table['name']) else '')
        left = left + others + table['left_out'] + _notes([line for text in texts for line in text.split('\n') if line.strip() and line != over], 'only the table is used')
        fields = seed_input._table(_tabled(table['rows'], pack_id, over, sheets), pack_id)
        return dict(fields, input_type='csv', left_out=_limited(left + fields['left_out'])), f'sheet "{table["name"]}"' if sheets else 'the table'
    text = '\n'.join(_spoken(block, pack_id, _over(blocks, at)) if block['kind'] == 'table' else block['text'] for at, block in enumerate(blocks))
    text = read_text(text.encode())
    if not re.search(r'\d', text):
        raise SeedError('No numbers were found that can be used. Write each figure plainly in digits, for example "21 days of stock" or "10 days late".')
    fields = seed_input._from_text(text, pack_id, question)
    part = fields.pop('read')
    return dict(fields, input_type='text', left_out=_limited(left + fields['left_out'])), part


def _said(text, beside=False):
    """(statement, question, the other parts) of what the user typed. Only one plain decision counts; anything else is asked about.
    ``beside``: the words stand beside a file or a table, so a number in the decision cannot be a part of the data."""
    parts = translator.passages(translator.unwrapped(text))
    labelled = [part for part in parts if LABELLED.match(part)]
    decisions = labelled or [part for part in parts if (DECISION.match(part) or part in SUGGESTED) and not part.endswith('?') and (beside or not re.search(r'\d', part))]
    statement = decisions[0] if len(decisions) == 1 and len(LABELLED.sub('', decisions[0])) <= seed_input.MAX_STATEMENT else ''
    questions = [part for part in parts if part.endswith('?') or beside and part != statement and ASKS.match(part)]
    question = ' '.join(questions)
    question = question if len(question) <= seed_input.MAX_QUESTION else ''
    # A question that holds a number stays with the data too, so its number is listed as not used.
    gone = {statement} | {part for part in questions if question and (beside or not re.search(r'\d', part))}
    return LABELLED.sub('', statement), question, [part for part in parts if part not in gone]


def _embedded(text):
    """(words, table) when CSV or JSON was typed or pasted together with a sentence, otherwise (text, '')."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    begin = next((at for at, line in enumerate(lines) if line.lstrip()[:1] in ('{', '[')), None)
    if begin is not None and (end := max((at + 1 for at, line in enumerate(lines) if line.rstrip()[-1:] in ('}', ']')), default=0)) > begin:
        return '\n'.join(lines[:begin] + lines[end:]), '\n'.join(lines[begin:end])
    for at, line in enumerate(lines):
        mark = max(',;\t', key=line.count)
        count, end = line.count(mark), at + 1
        while count and end < len(lines) and (not lines[end].strip() or lines[end].count(mark) >= count and not re.fullmatch(r'\D*[.!?]\s*', lines[end])
                                              or not re.search('[A-Za-z]', lines[end])):           # a broken row stays, so the reader can say so
            end += 1
        block = '\n'.join(lines[at:end])
        if count and end - at > 1 and detect(block.encode('utf-8', 'surrogatepass')) == 'csv' \
                and any(NUMBER.fullmatch(cell.strip()) or seed_input._figure(cell.strip()) for cell in lines[at + 1].split(mark)):
            return '\n'.join(lines[:at] + lines[end:]), block
    return text, ''


def read(payload):
    """The review for one request from the search bar, or ``{'choose': ...}`` when a sheet or table has to be picked."""
    typed, file, choice, pack_id = payload.get('text', ''), payload.get('file'), payload.get('choice', ''), payload.get('pack')
    if not isinstance(typed, str) or not isinstance(choice, str) or not isinstance(file, (dict, type(None))):
        raise SeedError('Type or paste your data, or attach a file.')
    seed_input.find_pack(pack_id)
    statement, question, name, rest = '', '', '', []
    if file is None:
        raw = typed.encode('utf-8', 'surrogatepass')
        kind = detect(raw)
        words, table = _embedded(typed)
        if kind == 'csv' and re.search(r'[\d;\t]', words):         # not a sentence but a broken row: the CSV reader says which
            table = ''
        if table and words.strip():
            read_text(raw)
            statement, question, rest = _said(words, beside=True)
            raw = table.encode('utf-8', 'surrogatepass')
            kind = detect(raw)
        if kind == 'text':
            read_text(raw)                                     # the size and content checks, before anything is taken out
            statement, question, data = _said(typed)
            data = '\n'.join(data)
            if not re.search(r'\d', data) and not any(value for _, value in _lines(data, pack_id) or ()):
                raise SeedError('No numbers were found that can be used. Add your data: type the figures, for example "Stock: 60 days", or attach a file.')
            raw = data.encode('utf-8', 'surrogatepass')
    else:
        if set(file) != {'name', 'data'} or not all(isinstance(part, str) for part in file.values()):
            raise SeedError('Attach the file again.')
        name = ' '.join(re.sub(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', ' ', file['name']).split())[-80:]
        try:
            raw = base64.b64decode(file['data'], validate=True)
        except (binascii.Error, ValueError):
            raise SeedError('Attach the file again.') from None
        if len(raw) > MAX_FILE_BYTES:
            raise SeedError(f'This file is over {MAX_FILE_BYTES // 1024 // 1024} MB. Save only the part you need, or paste it.')
        if not raw.strip():
            raise SeedError('This file is empty.')
        statement, question, rest = _said(typed, beside=True)
        kind = _kind(raw, name)
        ending = name.rsplit('.', 1)[-1].casefold()
        kind = ending if kind == 'text' and ending in READERS and (ending == 'json' or re.search(rb'[,;\t]', raw.lstrip().split(b'\n')[0]) or not re.search(rb':\s', raw)) else detect(raw) if kind == 'text' else kind
    try:
        if kind in READERS:
            table = READERS[kind](raw)
            found = _paired([table['columns']] + [[cell or '' for cell in row] for row in table['rows']], pack_id) if not table['units'] else (None,)
            if found[0] is not None:
                table = dict(_one_row(found[0], table['left_out'] + found[1], pack_id), exact=table.get('exact'))
            fields, part = dict(seed_input._table(table, pack_id), input_type=kind), ''
        else:
            answer = {'blocks': _marked(read_text(raw)), 'left_out': []} if kind == 'text' else _open(kind, raw)
            fields, part = _figures(answer['blocks'], answer['left_out'], choice, answer.get('sheets', False), pack_id, question or statement)
    except Choose as ask:
        return {'choose': ask.args[0]}
    fields = dict({'version': seed_input.VERSION, 'pack': pack_id, 'question': question, 'statement': statement, 'brief': '', 'cutoff': '',
                   'seed': seed_input.DEFAULT_SEED, 'removed': []}, **fields)
    # Words beside the data that are neither the statement nor a question: shown as not used, and offered as the statement.
    fields['left_out'] = _limited(_notes(rest, 'the file or table is the data. Tap "Change something" to add it') + fields['left_out'])
    result = dict(seed_input.prepare(fields), source=', '.join(filter(None, (name, part))))
    own = ' '.join(rest)
    if len(rest) == 1 and len(own) <= seed_input.MAX_STATEMENT and len(own.split()) > 2 and not statement and (result['asking'] or {}).get('field') == 'statement':
        result['asking']['options'] = [plain_words._option(own, ('statement', own), ('left_out', fields['left_out'][1:]))] + result['asking']['options'][:2]
    return result
