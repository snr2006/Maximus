"""Builds small Excel, Word and PDF files for the seed input tests. Nothing here is a real document."""
import io
import re
import zipfile

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def rezip(raw, change):
    """The same archive with ``change(name, body)`` applied to every part (return None to drop it)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as old, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            body = change(name, old.read(name))
            if body is not None:
                new.writestr(name, body)
    return out.getvalue()


def xlsx(sheets, *, edit=None, saved=()):
    """``sheets``: {name: rows}. ``edit(workbook)`` may format it. ``saved``: {cell: result} for formulas on the first sheet."""
    import openpyxl
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    if edit:
        edit(book)
    out = io.BytesIO()
    book.save(out)

    def fill(name, body):
        if name == 'xl/worksheets/sheet1.xml':
            text = body.decode()
            for cell, result in dict(saved).items():
                text, times = re.subn(rf'(<c r="{cell}"[^>]*><f>[^<]*</f>)<v ?/>', rf'\g<1><v>{result}</v>', text)
                assert times == 1, (cell, text)
            body = text.encode()
        return body
    return rezip(out.getvalue(), fill)


def _paragraph(text, extra=''):
    return f'<w:p><w:r>{extra}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def docx(*parts, head='', others=None):
    """``parts``: a str is a paragraph, a list of rows is a table, and ``('xml', text)`` is raw markup."""
    body = ''
    for part in parts:
        if isinstance(part, str):
            body += _paragraph(part)
        elif isinstance(part, tuple):
            body += part[1]
        else:
            body += '<w:tbl>' + ''.join('<w:tr>' + ''.join(f'<w:tc>{_paragraph(cell)}</w:tc>' for cell in row) + '</w:tr>' for row in part) + '</w:tbl>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr('word/document.xml', f'<?xml version="1.0" encoding="UTF-8"?>{head}<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
        for name, text in (others or {}).items():
            archive.writestr(name, text)
    return out.getvalue()


def pdf(*pages, password=''):
    """One page per item. A str puts one line under another; a list of (x, y, text) places words exactly."""
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', None, b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    kids = []
    for page in pages:
        placed = [(72, 760 - 18 * at, line) for at, line in enumerate(page.split('\n'))] if isinstance(page, str) else page
        said = ''.join('BT /F1 11 Tf {} {} Td ({}) Tj ET\n'.format(x, y, re.sub(r'([()\\])', r'\\\1', text)) for x, y, text in placed if text).encode()
        objects.append(b'<< /Length %d >>\nstream\n%s\nendstream' % (len(said), said))
        objects.append(b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>' % len(objects))
        kids.append(b'%d 0 R' % len(objects))
    objects[1] = b'<< /Type /Pages /Kids [%s] /Count %d >>' % (b' '.join(kids), len(kids))
    raw, starts = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        starts.append(len(raw))
        raw += b'%d 0 obj\n%s\nendobj\n' % (number, body)
    table = b''.join(b'%010d 00000 n \n' % start for start in starts)
    raw += b'xref\n0 %d\n0000000000 65535 f \n%strailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, table, len(objects) + 1, len(raw))
    return locked_pdf(raw, password) if password else raw


def locked_pdf(raw, password):
    import Foundation
    import Quartz
    document = Quartz.PDFDocument.alloc().initWithData_(Foundation.NSData.dataWithBytes_length_(raw, len(raw)))
    return bytes(document.dataRepresentationWithOptions_({Quartz.PDFDocumentUserPasswordOption: password, Quartz.PDFDocumentOwnerPasswordOption: password}))


def old_office(*streams):
    """The first bytes of a password-protected or pre-2007 Office file, with the names of its parts."""
    return bytes.fromhex('d0cf11e0a1b11ae1') + b'\0' * 504 + b''.join(name.encode('utf-16-le') + b'\0' * 32 for name in streams)
