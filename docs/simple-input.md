# One search bar for every format

Built 2026-12-24 on branch `simple-input`. Pick a pack, put the data in the normal search bar, press Send, check one short
list, and run. With Chat selected nothing changed.

## What happens to the data

1. **Search bar.** Typed or pasted text, or one attached file (button or drag and drop). A file, or a paste over 1,500
   characters or 12 lines, becomes a chip with its name and a remove button. Words typed beside a file are the question or
   the statement; the file is the data. The page sends both to `POST /api/packs/input`.
2. **Format.** `core/seed_files.py` recognises it from the bytes, not from a choice. Excel, Word and PDF are opened by
   `utils/file_readers.py` in a separate process (30 s, 1 GB). The process only answers with text and table cells.
3. **One path for all.** Tables and "Stock: 60 days" lists go through the column checks in `core/seed_input.py`. Other text
   goes through the local model in `core/translator.py`, which only points at figures. The same facts give the same final
   text in every format (tested).
4. **Review.** `core/plain_words.py` writes the short list, or one question with buttons if something is missing or unclear.
   A button carries its exact changes, and everything is checked again after each tap. Everything technical is in Details.

| Format | Reader | Notes |
|---|---|---|
| Text, Markdown, CSV, JSON | standard library | 64 KB of text, 128 rows |
| Excel `.xlsx` | `openpyxl` (the one new library) | a cell is read as it looks: 0.15 shown as 15% is 15 percent |
| Word `.docx` | standard library | paragraphs and tables in order |
| PDF with text | PDFKit, part of macOS | a jumbled table is refused, not guessed |

## Rules it follows

- **Never guess.** Asked about: the sheet or table when there are several, a missing unit, a formula without a saved result,
  a cell with an error, 1,030 and 1.234 (thousands or decimals), "60 - 70 days", "about 60", "ten days", 03/04/2026 (day or month first), a time zone, a figure that appears twice.
- **A heading stays with its figures.** "Delivery time" under "Backup supplier" is the backup's (when it could be yours too, you are asked "Whose is this?"); "Stock" under "Last year" is
  shown as "Last year stock" and is never calculated with.
- **Never silent.** Hidden rows, columns and sheets, hidden Word text, crossed-out text, comments, headers, footnotes, text columns, titles and unread
  sentences are listed as left out. For text longer than the model can read, the review says which sentences were used.
- **A file never sets the statement.** Only words typed in the search bar can, and only one plain decision ("Switch to the
  backup supplier now."). Otherwise up to three statements are offered to tap, your own words among them.
- **Files are data.** No macro, formula, link or script is run. XML with its own document type or entities is refused in Word
  and Excel files.
- **Limits:** 5 MB a file, 20 MB unpacked, 2,000 parts, 400,000 XML elements, 200 PDF pages, 128 rows, 8 figures.

## Known limits

- Scans, pictures, locked files and old `.xls` or `.doc` files are refused with a reason.
- A table with several columns of values needs one called "Now" or "Value", or one for each supplier; otherwise it is refused with a reason.
- "Backup supplier proposal" over a list that starts with stock is read as a title over your own figures, and is listed as left out.
- "Whose are these?" has one answer for all figures it names. To split them, open Details.
- JSON with one object for each supplier is refused, with a reason. Finance tables headed "Current" and "Alternative" lose the word "Price".
- A last row that is one cell short is left out of a pasted table, with a note.
- A table that compares "Supplier A" with "Supplier B" is refused, because Maximus cannot know which one is yours.
- Pictures inside a PDF page that also has text are not noticed.
- A PDF has no real tables. Only a table with one word per heading and no empty cell can be read safely.
- Suggested statements are fixed per pack, plus one made from a "Should we ...?" question. The model does not write them.
- Plain sentences still take 20 to 50 seconds, because the local model reads them.
