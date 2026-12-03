"""Read-only discovery of published Phase 26 evaluation reports for the local HUD.

Only `data/reports/evaluation-<report_sha256>/report.json` is ever read. IDs are the
64-hex `report_sha256`; no path or name is accepted from a caller. Every open is
relative to a pinned directory descriptor with O_NOFOLLOW, the opened descriptor
must be a regular file, and the canonical bytes must hash to the report ID.

Bounds: one report may be at most MAX_REPORT_JSON_BYTES; a listing inspects at most
MAX_SCAN_ENTRIES directory entries, parses at most MAX_LISTED_REPORTS reports and reads
at most MAX_LIST_BYTES in total. Anything unreadable, oversized, malformed or
incomplete is skipped (listing) or reported as not found (detail).
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading

# Stdlib only: the signed desktop bundle serves these routes in-process and ships no `core`.
# The frozen app points REPORTS_ROOT at the installation's data/reports (app/desktop.py).
REPORTS_ROOT = Path(__file__).resolve().parent.parent / 'data' / 'reports'
MAX_REPORT_JSON_BYTES = 4 * 1024 * 1024
MAX_LIST_BYTES = 64 * 1024 * 1024
MAX_SCAN_ENTRIES = 4096
MAX_LISTED_REPORTS = 200
_ID = re.compile(r'[0-9a-f]{64}')
_DIRECTORY = re.compile(r'evaluation-([0-9a-f]{64})')
_COMPANIONS = ('report.md', 'runtime.json')
_cache = {}
_cache_lock = threading.Lock()


def canonical(value):
    """Byte-for-byte the evaluator's canonical JSON (core.ingestion.canonical)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


class ReportNotFound(LookupError):
    """Deliberately generic: callers must not learn why a report is unavailable."""


def valid_report_id(report_id):
    return isinstance(report_id, str) and _ID.fullmatch(report_id) is not None


def _open_root(root):
    try:
        return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None


def _regular(directory_fd, name):
    try:
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)


def _read(root_fd, report_id, budget=MAX_REPORT_JSON_BYTES):
    """Return (canonical bytes, report, identity) or raise ReportNotFound."""
    directory_fd = fd = None
    try:
        directory_fd = os.open('evaluation-' + report_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                               dir_fd=root_fd)
        if not all(_regular(directory_fd, name) for name in _COMPANIONS):
            raise ReportNotFound  # Publication is not complete.
        # O_NONBLOCK: a FIFO planted in place of report.json cannot stall the request.
        fd = os.open('report.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory_fd)
        info = os.fstat(fd)
        limit = min(MAX_REPORT_JSON_BYTES, budget)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ReportNotFound
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, min(1 << 20, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        body = b''.join(chunks)
        if len(body) > limit:
            raise ReportNotFound
        report = json.loads(body.decode('utf-8'), object_pairs_hook=_unique_object)
        if (not isinstance(report, dict) or report.get('kind') != 'held_out_evaluation'
                or report.get('schema_version') != 1 or report.get('report_sha256') != report_id):
            raise ReportNotFound
        payload = {key: value for key, value in report.items() if key != 'report_sha256'}
        if (hashlib.sha256(canonical(payload).encode()).hexdigest() != report_id
                or body != (canonical(report) + '\n').encode()):
            raise ReportNotFound  # Corrupt, edited or non-canonical.
        return body, report, (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
    except ReportNotFound:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError, TypeError):
        raise ReportNotFound from None
    finally:
        for descriptor in (fd, directory_fd):
            if descriptor is not None:
                os.close(descriptor)


def _window(report, side, key, pick):
    values = [fold.get(side, {}).get(key) for fold in report.get('folds', []) if isinstance(fold, dict)]
    values = [value for value in values if isinstance(value, str)]
    return pick(values) if values else None


def summarize(report):
    """The fields the HUD drawer needs; all copied from the stored report."""
    dataset, parameters = report.get('dataset') or {}, report.get('parameters') or {}
    metrics = (report.get('aggregate') or {}).get('metrics') or {}
    pack = parameters.get('pack') if isinstance(parameters.get('pack'), dict) else None
    return {
        'report_id': report['report_sha256'], 'task': parameters.get('mode'),
        'dataset_version': dataset.get('dataset_version'), 'dataset_sha256': dataset.get('sha256'),
        'dataset_rows': dataset.get('rows'), 'dataset_first_decision': dataset.get('first_decision'),
        'dataset_last_decision': dataset.get('last_decision'),
        'evaluation_first_decision': _window(report, 'evaluation', 'first_decision', min),
        'evaluation_last_decision': _window(report, 'evaluation', 'last_decision', max),
        'held_out_ticks': metrics.get('labeled_ticks'), 'scored_ticks': metrics.get('scored_ticks'),
        'folds': parameters.get('folds'), 'seed': parameters.get('seed'), 'agent_count': parameters.get('agent_count'),
        'pack': None if pack is None else {'id': pack.get('id'), 'name': pack.get('name')},
        'calibration_method': (report.get('method') or {}).get('calibration'),
    }


def list_reports(root=None):
    """Stable order: newest evaluation window first, then report ID. Never raises."""
    root_fd = _open_root(REPORTS_ROOT if root is None else root)
    if root_fd is None:
        return []
    summaries, budget = [], MAX_LIST_BYTES
    try:
        with os.scandir(root_fd) as entries:
            names = []
            for index, entry in enumerate(entries):
                if index >= MAX_SCAN_ENTRIES:
                    break
                match = _DIRECTORY.fullmatch(entry.name)
                if match:
                    names.append(match.group(1))
        for report_id in sorted(names)[:MAX_LISTED_REPORTS]:
            if budget <= 0:
                break
            try:
                summary = _cached_summary(root_fd, report_id, budget)
            except ReportNotFound:
                continue  # One corrupt or incomplete report never breaks the list.
            budget -= summary[1]
            summaries.append(summary[0])
    except OSError:
        return []
    finally:
        os.close(root_fd)
    summaries.sort(key=lambda item: item['report_id'])
    summaries.sort(key=lambda item: item['evaluation_last_decision'] or '', reverse=True)
    return summaries


def _cached_summary(root_fd, report_id, budget):
    try:
        directory_fd = os.open('evaluation-' + report_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                               dir_fd=root_fd)
    except OSError:
        raise ReportNotFound from None
    try:
        if not all(_regular(directory_fd, name) for name in _COMPANIONS):
            raise ReportNotFound
        info = os.stat('report.json', dir_fd=directory_fd, follow_symlinks=False)
    except OSError:
        raise ReportNotFound from None
    finally:
        os.close(directory_fd)
    identity = (report_id, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
    with _cache_lock:
        cached = _cache.get(identity)
    if cached is not None:
        return cached, 0
    body, report, _ = _read(root_fd, report_id, budget)
    summary = summarize(report)
    with _cache_lock:
        if len(_cache) >= MAX_LISTED_REPORTS:
            _cache.clear()
        _cache[identity] = summary
    return summary, len(body)


def read_report(report_id, root=None):
    """Canonical report.json bytes for one ID, or ReportNotFound."""
    if not valid_report_id(report_id):
        raise ReportNotFound
    root_fd = _open_root(REPORTS_ROOT if root is None else root)
    if root_fd is None:
        raise ReportNotFound
    try:
        return _read(root_fd, report_id)[0]
    finally:
        os.close(root_fd)


__all__ = ['ReportNotFound', 'list_reports', 'read_report', 'summarize', 'valid_report_id',
           'MAX_REPORT_JSON_BYTES', 'MAX_LIST_BYTES', 'MAX_SCAN_ENTRIES', 'MAX_LISTED_REPORTS']
