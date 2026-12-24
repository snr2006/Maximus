"""One small reader per input format: bytes in, table rows or text out.

A reader only extracts. It never runs, follows or interprets what it reads, and it knows nothing about packs or units.
Adding a format means adding one function and one entry in ``READERS``; the translator and review card stay the same.

A table is ``{'columns': [name], 'rows': [[cell or None]], 'units': {name: unit}, 'left_out': [{'item', 'reason'}]}`` with
every cell kept as the exact text supplied, so no number is ever rounded.
"""
import csv
import io
import json
import re

MAX_BYTES = 64 * 1024
MAX_ROWS = 128
MAX_COLUMNS = 64
NUMBER = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?')
# 1.234 written as text is 1234 in some countries. The mark "?" keeps it from being used until the user has said which.
DOUBTFUL = re.compile(r'(?<![\d.,])([1-9]\d{0,2}\.\d{3})(?![\d.,?]|\s?[eE][+-]?\d)')
ROW_KEYS = ('observations', 'records', 'rows', 'data')


class SeedError(ValueError):
    """A problem the user can fix; the message is always safe to show."""


def plain_digits(text):
    """Digits of other scripts (６０) as 0 to 9; every other character stays."""
    return re.sub(r'[^\x00-\x7f]', lambda char: str(int(char[0])) if char[0].isdecimal() else char[0], text)


def doubtful(text):
    return DOUBTFUL.sub(r'\1?', text)


def _text(raw):
    if len(raw) > MAX_BYTES:
        raise SeedError(f'This input is {len(raw) // 1024 + 1} KB. The limit is {MAX_BYTES // 1024} KB.')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise SeedError('This is not readable UTF-8 text. Save it again as UTF-8 (in Excel: "CSV UTF-8"), or paste the text.') from None
    if '\x00' in text:
        raise SeedError('This looks like a binary file, not text.')
    if not text.strip():
        raise SeedError('There is nothing to read. Paste some data first.')
    return plain_digits(text)


def read_text(raw):
    """Plain text, with line endings unified and other control characters turned into spaces."""
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', ' ', _text(raw).replace('\r\n', '\n').replace('\r', '\n')).strip()


def _delimiter(line):
    return max(',;\t', key=line.count)


def _limits(columns, rows):
    if len(columns) > MAX_COLUMNS:
        raise SeedError(f'There are {len(columns)} columns. The limit is {MAX_COLUMNS}.')
    if len(rows) > MAX_ROWS:
        raise SeedError(f'There are more than {MAX_ROWS} rows. Paste only the rows you need.')
    if not rows:
        raise SeedError('There are column names but no rows of data.')


def read_csv(raw):
    text = _text(raw).strip('\r\n')
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=_delimiter(text.splitlines()[0]), strict=True)
    columns, rows = None, []
    try:
        for cells in reader:
            cells = [cell.strip() for cell in cells]
            if not any(cells):
                continue
            if columns is None:
                columns = cells
                continue
            if len(cells) != len(columns):
                raise SeedError(f'Line {reader.line_num} has {len(cells)} values, but there are {len(columns)} columns.')
            rows.append([cell or None for cell in cells])
            if len(rows) > MAX_ROWS:
                break
    except csv.Error:
        raise SeedError(f'The CSV is broken near line {reader.line_num}. Check for an unclosed quote.') from None
    if not all(columns):
        raise SeedError(f'Column {columns.index("") + 1} has no name. The first line must name every column.')
    if all(NUMBER.fullmatch(name) or re.match(r'\d{4}-\d\d', name) for name in columns):
        raise SeedError('The first line must name the columns, for example: timestamp,price,volume')
    if len({name.casefold() for name in columns}) != len(columns):
        raise SeedError('Two columns have the same name.')
    _limits(columns, rows)
    return {'columns': columns, 'rows': rows, 'units': {}, 'left_out': []}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SeedError(f'The field "{key[:40]}" appears twice in the same JSON object.')
        result[key] = value
    return result


def _constant(name):
    raise SeedError(f'{name} is not a usable number.')


def read_json(raw):
    text = _text(raw)
    try:
        # Numbers stay as the text that was supplied, so nothing is rounded.
        data = json.loads(text, object_pairs_hook=_unique, parse_int=str, parse_float=str, parse_constant=_constant)
    except json.JSONDecodeError as error:
        raise SeedError(f'The JSON is broken at line {error.lineno}, column {error.colno}.') from None
    except RecursionError:
        raise SeedError('The JSON is nested too deeply.') from None
    units, left_out = {}, []
    if isinstance(data, dict):
        key = next((name for name in ROW_KEYS if isinstance(data.get(name), list)), None)
        if key is None:
            data = [data]
        else:
            units = data.get('units') if isinstance(data.get('units'), dict) else {}
            units = {name: unit for name, unit in units.items() if isinstance(unit, str)}
            left_out = [{'item': f'Field "{name[:40]}"', 'reason': f'only "{key}" and "units" are read'}
                        for name in data if name not in (key, 'units')]
            data = data[key]
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise SeedError('JSON must be one object, or a list of objects with the same fields.')
    columns = list(dict.fromkeys(name for row in data for name in row))
    nested = {name for row in data for name, value in row.items() if isinstance(value, (dict, list))}
    left_out += [{'item': f'Field "{name[:40]}"', 'reason': 'contains nested data'} for name in columns if name in nested]
    columns = [name for name in columns if name not in nested]
    if not columns or not all(name.strip() for name in columns):
        raise SeedError('There are no usable named fields in this JSON.')
    if len({name.strip().casefold() for name in columns}) != len(columns):
        raise SeedError('Two fields have the same name.')

    def cell(value):
        return None if value is None or value == '' else str(value).strip().lower() if isinstance(value, bool) else value.strip() or None
    rows = [[cell(row.get(name)) for name in columns] for row in data]
    _limits(columns, rows)
    return {'columns': [name.strip() for name in columns], 'rows': rows, 'units': units, 'left_out': left_out, 'exact': True}


READERS = {'csv': read_csv, 'json': read_json}


def detect(raw):
    """The most likely format; the user can always correct it."""
    text = _text(raw).strip()
    if text[0] in '{[':
        return 'json'
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) > 1 and lines[0].rstrip()[-1] not in '.!?:':          # a sentence is not a list of column names
        mark = _delimiter(lines[0])
        names = lines[0].split(mark)
        if len(names) > 1 and lines[1].count(mark) == len(names) - 1 and all(len(name.split()) <= 4 for name in names):
            return 'csv'
        if len(names) == 1 and len(lines[0].split()) <= 4 and all(NUMBER.fullmatch(line.strip()) for line in lines[1:]):
            return 'csv'
    return 'text'
