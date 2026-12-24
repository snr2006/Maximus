"""Excel, Word and PDF: bytes in, blocks of text and table cells out.

Run as its own process (``python -m utils.file_readers xlsx``), with the file on standard input, so a file that hangs or
crashes a parser cannot take the service with it. A reader only extracts: no macro, formula, link or script is run, and
everything found is data. ``{'blocks': [{'kind': 'text'|'table', ...}], 'left_out': [...]}`` or ``{'error': message}``.
"""
import datetime
from decimal import Decimal
import io
import json
import os
import re
import resource
import sys
import threading
import time
from xml.parsers import expat
import zipfile

from utils.seed_readers import SeedError, doubtful, plain_digits

MAX_UNPACKED = 20 * 1024 * 1024
MAX_PARTS = 2000
MAX_NODES = 400_000              # XML elements: a small file can still describe millions of cells
MAX_PAGES = 200
MAX_MEMORY = 1024 ** 3
TOO_BIG = 'This file is too big when opened. Save only the part you need, or paste it.'
LOCKED = 'This file is locked with a password. Save a copy without the password, or paste the text.'


def _unzip(raw):
    """The parts of an Office file, after checking its real size and refusing XML that declares its own entities."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            parts = archive.infolist()
            if len(parts) > MAX_PARTS or sum(part.file_size for part in parts) > MAX_UNPACKED:
                raise SeedError(TOO_BIG)
            if any(part.flag_bits & 1 for part in parts):
                raise SeedError(LOCKED)
            opened, left = {}, MAX_UNPACKED
            for part in parts:
                with archive.open(part) as stream:       # the size written in the file may be a lie, so count what comes out
                    opened[part.filename] = stream.read(left + 1)
                left -= len(opened[part.filename])
                if left < 0:
                    raise SeedError(TOO_BIG)
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError, ValueError, zipfile.zlib.error) as error:
        if isinstance(error, SeedError):
            raise
        raise SeedError('This file is broken and cannot be opened. Try saving it again, or paste the text.') from None
    nodes = 0

    def refuse(*_):
        raise SeedError('This file contains unsafe XML, so it was not opened. Save a fresh copy, or paste the text.')

    def count(*_):
        nonlocal nodes
        nodes += 1
        if nodes > MAX_NODES:
            raise SeedError(TOO_BIG)
    for name, body in opened.items():
        if not (name.lower().endswith(('.xml', '.rels', '.vml')) or body.lstrip(b'\xef\xbb\xbf\xff\xfe \r\n\t').startswith((b'<', b'\x00<'))):
            continue
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = refuse
        parser.EntityDeclHandler = refuse
        parser.StartElementHandler = count
        try:
            parser.Parse(body, True)
        except expat.ExpatError:
            if name.lower().endswith('.vml'):            # old drawings are often not well-formed, and are never read
                continue
            raise SeedError('This file is broken and cannot be opened. Try saving it again, or paste the text.') from None
    return opened


# ---- Excel

_LITERAL = re.compile(r'"([^"]*)"|\\(.)')
_CURRENCY = re.compile(r'\[\$([^\]-]*)[^\]]*\]')


def _plain(number):
    text = format(Decimal(repr(number)) if isinstance(number, float) else Decimal(number), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _cell(value, style):
    """A cell as the person sees it: 0.15 shown as 15% is "15%", and a currency or a "days" in the format stays with it."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, datetime.datetime):
        return value.date().isoformat() if value.time() == datetime.time() else value.isoformat(timespec='seconds')
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (datetime.time, datetime.timedelta)):
        return str(value)
    if isinstance(value, (int, float)):
        style = (style or 'General').split(';')[0]
        first = re.search(r'[0#?]', _LITERAL.sub(lambda text: '~' * len(text[0]), style))
        currency = _CURRENCY.search(style)
        words = ''.join(first or second for first, second in _LITERAL.findall(style)).strip()
        bare = _CURRENCY.sub('', _LITERAL.sub('', style))
        if '%' in bare:
            return _plain(Decimal(repr(value)) * 100) + '%'
        sign = currency.group(1).strip() if currency else next((mark for mark in '$€£¥₹' if mark in bare or mark in words), '')
        if sign:
            return f'{sign} {_plain(value)}'
        before = ''.join(one or two for one, two in _LITERAL.findall(style[:first.start()] if first else '')).strip()
        after = words[len(before):].strip() if words.startswith(before) else words
        if re.fullmatch(r'[^\W\d_]{1,4}\.?', before) and not after and before.casefold().rstrip('.') not in ('ca', 'c', 'max', 'min', 'est', 'abt', 'over'):
            return f'{_plain(value)} {before.rstrip(".")}'         # "Rs. 500"
        return f'{before} {_plain(value)} {after}'.strip()     # "< 6 days" stays as it is shown, and is asked about
    return doubtful(plain_digits(' '.join(str(value).split())))


def _hidden(dimensions):
    found = set()
    for key, item in dimensions.items():
        if item.hidden:
            found.update(range(item.min, item.max + 1) if hasattr(item, 'min') and item.min else [key])
    return found


def _sheet(shown, formulas):
    from openpyxl.utils import get_column_letter
    left, grid = [], []
    rows, columns = _hidden(shown.row_dimensions), _hidden(shown.column_dimensions)
    filled = {}
    for area in shown.merged_cells.ranges:                 # a label over merged cells belongs to all of them; a number does not
        cell = shown._cells.get((area.min_row, area.min_col))
        value = cell and cell.value
        if isinstance(value, str) and not re.search(r'\d', value) and area.max_row > area.min_row and area.max_col == area.min_col:
            filled.update({(row, area.min_col): value for row in range(area.min_row, min(area.max_row, area.min_row + 500) + 1)})
        elif value is not None and re.search(r'\d', str(value)) and area.max_row > area.min_row:
            left.append({'item': f'Merged cells {area.coord}', 'reason': 'the number is used only for the first of them'})
    unsaved, errors, crossed, remarks, hidden_rows = [], [], [], [], 0
    # Only places that hold something: one formatted cell in the last row would otherwise make a million empty rows.
    places = [place for place, cell in formulas._cells.items() if cell.value is not None]
    lines, across = sorted({row for row, _ in places}), sorted({column for _, column in places})
    if len(lines) * len(across) > MAX_NODES:
        raise SeedError(TOO_BIG)
    for number in lines:
        cells = []
        for cell in (shown.cell(number, column) for column in across):
            if cell.column in columns:
                continue
            value = filled.get((number, cell.column), cell.value)
            place = f'{get_column_letter(cell.column)}{number}'
            if value is None and formulas.cell(number, cell.column).data_type == 'f':
                unsaved.append(place)
                value = '?'                                # asked about later; it is never zero
            elif cell.data_type == 'e':
                errors.append(place)
                value = '?'
            elif value is not None and cell.font.strike:
                crossed.append(place)
                value = None
            if cell.comment:
                remarks.append(place)
            cells.append(_cell(value, cell.number_format) if value is not None else '')
        if number in rows:
            hidden_rows += any(cells)
            for found in (unsaved, errors, crossed, remarks):
                found[:] = [place for place in found if int(re.sub(r'\D', '', place)) != number]
        elif any(cells):
            grid.append(cells)
    if hidden_rows:
        left.append({'item': f'{hidden_rows} hidden row{"" if hidden_rows == 1 else "s"}', 'reason': 'hidden in the sheet'})
    used = [column for column in across if column in columns]
    if used:
        left.append({'item': 'Hidden columns ' + ', '.join(get_column_letter(column) for column in used)[:80], 'reason': 'hidden in the sheet'})
    if unsaved:
        left.append({'item': 'Formula in ' + ', '.join(unsaved[:8]), 'reason': 'it has no saved result, so you are asked for the number'})
    if errors:
        left.append({'item': 'Error in ' + ', '.join(errors[:8]), 'reason': 'the cell shows an error, so you are asked for the number'})
    if crossed:
        left.append({'item': 'Crossed-out cells ' + ', '.join(crossed[:8]), 'reason': 'crossed out in the sheet'})
    if remarks:
        left.append({'item': 'Comments on ' + ', '.join(remarks[:8]), 'reason': 'only the cells are read'})
    return grid, left


def read_xlsx(raw):
    parts = _unzip(raw)
    if 'xl/workbook.xml' not in parts:
        raise SeedError('This is not an Excel workbook. Save it as .xlsx, or paste the cells.')
    import openpyxl
    try:
        shown = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, keep_links=False)
        formulas = openpyxl.load_workbook(io.BytesIO(raw), data_only=False, keep_links=False)
    except Exception:                  # openpyxl raises many kinds of error for a damaged workbook
        raise SeedError('This Excel file is broken and cannot be opened. Try saving it again, or paste the cells.') from None
    blocks, left = [], []
    if any(name.startswith(('xl/media/', 'xl/charts/', 'xl/drawings/drawing')) for name in parts):
        left.append({'item': 'Pictures and charts', 'reason': 'only the cells are read'})
    for sheet in shown.worksheets:
        if sheet.sheet_state != 'visible':
            left.append({'item': f'Sheet "{sheet.title[:40]}"', 'reason': 'it is hidden in the file'})
            continue
        grid, notes = _sheet(sheet, formulas[sheet.title])
        if grid:
            blocks.append({'kind': 'table', 'name': sheet.title[:40], 'rows': grid, 'left_out': notes})
    return {'blocks': blocks, 'left_out': left, 'sheets': True}


# ---- Word

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_SKIP = {_W + 'del', _W + 'moveFrom', _W + 'instrText', '{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback'}


def _marked(run, name):
    mark = run.find(f'{_W}rPr/{_W}{name}')
    return mark is not None and mark.get(_W + 'val') not in ('0', 'false', 'none', 'baseline')


def read_docx(raw):
    from xml.etree import ElementTree          # safe here: _unzip has refused every document type declaration
    parts = _unzip(raw)
    if 'word/document.xml' not in parts:
        raise SeedError('This is not a Word document. Save it as .docx, or paste the text.')
    body = ElementTree.fromstring(parts['word/document.xml']).find(_W + 'body')
    blocks, hidden, crossed, unread = [], [], [], set()

    def words(node):
        said = []
        for child in node:
            if child.tag in _SKIP:
                continue
            kind = child.tag.rsplit('}', 1)[-1]
            if kind == 'tbl':
                unread.add('A table in a text box')
            elif kind in ('oMath', 'oMathPara'):
                unread.add('Equations')
                said.append(' \ufffd ')                    # never closes the gap between the numbers around it
            elif kind in ('blip', 'object', 'OLEObject', 'chart', 'imagedata'):
                unread.add('Pictures and embedded objects')
            if kind == 'tbl' or kind.startswith('oMath'):
                continue
            if child.tag == _W + 'r' and _marked(child, 'vanish'):
                hidden.append(''.join(part.text or '' for part in child.iter(_W + 't')))
            elif child.tag == _W + 'r' and (_marked(child, 'strike') or _marked(child, 'dstrike')):
                crossed.append(''.join(part.text or '' for part in child.iter(_W + 't')))
            elif child.tag == _W + 'r' and _marked(child, 'vertAlign') and re.search(r'\d', small := ''.join(part.text or '' for part in child.iter(_W + 't'))):
                said.append('^' + small)                    # a footnote mark or a power: never a digit of the number before it
            elif kind == 'noBreakHyphen':
                said.append('-')
            elif kind == 'sym':
                said.append('-' if (child.get(_W + 'char') or '').upper() in ('F02D', '2212', '002D') else '\ufffd')
            elif child.tag == _W + 't':
                said.append(child.text or '')
            elif child.tag in (_W + 'tab', _W + 'br', _W + 'cr'):
                said.append(' ' if child.tag == _W + 'tab' else '\n')
            else:
                said.append(words(child))
                if child.tag == _W + 'p':
                    said.append('\n')
        return ''.join(said)

    def table(node):
        rows, above = [], {}
        for line in node.iter(_W + 'tr'):
            cells, at = [], 0
            for cell in line.findall(f'{_W}tc') + line.findall(f'{_W}sdt/{_W}sdtContent/{_W}tc'):
                span = cell.find(f'{_W}tcPr/{_W}gridSpan')
                merged = cell.find(f'{_W}tcPr/{_W}vMerge')
                said = ' '.join(words(cell).split())
                if merged is not None and merged.get(_W + 'val') != 'restart':
                    said = above.get(at, '') if not re.search(r'\d', above.get(at, '')) else ''
                above[at] = said
                width = int(span.get(_W + 'val', '1')) if span is not None and span.get(_W + 'val', '1').isdigit() else 1
                cells += [said] + [''] * min(width - 1, 63)
                at += width
            rows.append(cells)
        width = max(map(len, rows), default=0)
        return [cells + [''] * (width - len(cells)) for cells in rows if any(cells)]

    def walk(node):
        for child in node:
            if child.tag == _W + 'p':
                if said := words(child).strip():
                    blocks.append({'kind': 'text', 'text': said})
            elif child.tag == _W + 'tbl':
                if any(True for _ in child.iterfind(f'.//{_W}tc//{_W}tbl')):
                    raise SeedError('This document has a table inside a table, so its numbers could be mixed up. Paste the table you need.')
                if rows := table(child):
                    blocks.append({'kind': 'table', 'name': '', 'rows': rows, 'left_out': []})
            elif child.tag not in _SKIP:
                walk(child)
    if body is not None:
        walk(body)
    left = [{'item': item, 'reason': reason} for item, reason, found in (('Hidden text', 'hidden in the document', hidden), ('Crossed-out text', 'crossed out in the document', crossed))
            if any(text.strip() for text in found)] + [{'item': item, 'reason': 'only the main text and its tables are read'} for item in sorted(unread)]
    for name, label in (('header', 'Page headers'), ('footer', 'Page footers'), ('footnotes', 'Footnotes'), ('endnotes', 'Endnotes'), ('comments', 'Comments')):
        if any(re.fullmatch(rf'word/{name}\d*\.xml', part) and re.search(rb'<w:t[ >][^<]*\S', body) for part, body in parts.items()):
            left.append({'item': label, 'reason': 'only the main text and its tables are read'})
    return {'blocks': blocks, 'left_out': left}


# ---- PDF, through the reader that is part of macOS

_NUMERIC = re.compile(r'[$€£¥₹]?[+-]?\d[\d.,:/TZ-]*%?')
JUMBLED = ('This PDF has a table that came out jumbled, so its numbers could be mixed up. '
           'Give me the table as Excel or CSV, or paste it.')


def _tables(lines):
    """Text and tables of a page. A table counts only when every row has exactly one value under every column name."""
    blocks, at = [], 0

    def numbers(line):
        return sum(bool(_NUMERIC.fullmatch(word)) for word in line.split())

    def like_row(line):
        words = line.split()
        return len(words) > 1 and numbers(line) > 1 and numbers(line) * 2 >= len(words)
    while at < len(lines):
        end = at
        while end < len(lines) and like_row(lines[end]):
            end += 1
        if end - at >= 2 or end > at and numbers(lines[at]) == len(lines[at].split()):       # rows, or one line of bare numbers
            head = blocks.pop()['text'].split() if blocks and blocks[-1]['kind'] == 'text' else []
            rows = [line.split() for line in lines[at:end]]
            if not head or numbers(' '.join(head)) or any(len(row) != len(head) for row in rows):
                raise SeedError(JUMBLED)
            blocks.append({'kind': 'table', 'name': '', 'rows': [head] + rows, 'left_out': []})
            at = end
            continue
        end = at
        while end < len(lines) and _NUMERIC.fullmatch(lines[end].strip()):
            end += 1
        if end - at >= 2:                    # a column of bare numbers: nothing says what each one is
            raise SeedError(JUMBLED)
        blocks.append({'kind': 'text', 'text': lines[at]})
        at += 1
    return blocks


def read_pdf(raw):
    import Foundation
    import Quartz
    document = Quartz.PDFDocument.alloc().initWithData_(Foundation.NSData.dataWithBytes_length_(raw, len(raw)))
    if document is None:
        raise SeedError('This PDF is broken and cannot be opened. Try saving it again, or paste the text.')
    if document.isLocked():
        raise SeedError(LOCKED)
    pages = document.pageCount()
    said = [document.pageAtIndex_(at).string() or '' for at in range(min(pages, MAX_PAGES))]
    if not any(text.strip() for text in said):
        raise SeedError('This PDF is a scan or a picture, with no text to read. Paste the text instead.')
    left = [{'item': f'Pages {MAX_PAGES + 1} to {pages}', 'reason': f'only the first {MAX_PAGES} pages are read'}] if pages > MAX_PAGES else []
    empty = [str(at + 1) for at, text in enumerate(said) if not text.strip()]
    if empty:
        left.append({'item': f'Page {", ".join(empty[:20])}', 'reason': 'it has no readable text (a picture or a scan)'})
    blocks = []
    for text in said:
        blocks += _tables([line.strip() for line in re.split(r'[\r\n\u2028\u2029]+', text) if line.strip()])
    return {'blocks': blocks, 'left_out': left}


READERS = {'xlsx': read_xlsx, 'docx': read_docx, 'pdf': read_pdf}


def _limits():
    """Stop this process when a file needs too much time or memory; the service then says that it could not be opened."""
    resource.setrlimit(resource.RLIMIT_CPU, (25, 25))

    def watch():
        while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < MAX_MEMORY:       # bytes on macOS, which has no working limit
            time.sleep(0.05)
        os._exit(3)
    threading.Thread(target=watch, daemon=True).start()


def main():
    _limits()
    try:
        answer = READERS[sys.argv[1]](sys.stdin.buffer.read())
        for block in answer['blocks']:
            if block['kind'] == 'text':
                block['text'] = plain_digits(block['text'])
            elif sys.argv[1] != 'xlsx':
                block['rows'] = [[doubtful(plain_digits(cell)) for cell in row] for row in block['rows']]
    except SeedError as error:
        answer = {'error': str(error)}
    except (MemoryError, RecursionError):
        answer = {'error': TOO_BIG}
    sys.stdout.write(json.dumps(answer))


if __name__ == '__main__':
    main()
