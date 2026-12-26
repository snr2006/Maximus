"""Runs one approved pack request, builds its result, and saves and replays it.

The engine is ``SwarmOrchestrator.run_pack``, unchanged. A replay returns the stored result and never calls the
translator or a persona. Persona quotes are shown on screen only: ``chat_summary`` is the single thing that ever reaches
Chat, and it is built from checked names, numbers and counts, never from text a persona or a paste supplied.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import uuid

from core import ballots, plan_check
from core.calculator import headline, why_none
from core.ingestion import PROJECT_ROOT, canonical, project_path
from core.live_replay import digest
from core.plain_words import label, phrase
from core.seed_input import WARNINGS
from utils import pack_ledger

POSITIONS = ('support', 'oppose', 'uncertain')
MAX_LISTED = 50


async def execute(prepared, pack, **options):
    """All 256 personas vote once on the approved text."""
    return document(await ask(prepared, pack, **options), prepared)


async def ask(prepared, pack, *, worker=None, incognito=False, cancelled=lambda: False, progress=lambda state: None):
    """The engine's own report of one vote. ``worker`` is a test stand-in for the local model."""
    from core.swarm import SwarmOrchestrator
    swarm = SwarmOrchestrator() if worker is None else SwarmOrchestrator(worker, concurrency=32)
    swarm.load_pack = lambda _: pack         # the reviewed snapshot, even if the file changes meanwhile
    with ballots.facts_first():              # only here: every other caller of run_pack keeps the original ballot
        return await swarm.run_pack(prepared['text'], pack.id, run_seed=int(prepared['fields']['seed']),
                                    incognito=incognito, cancelled=cancelled, on_update=progress)


def document(report, prepared):
    answered = [row for row in report['results'] if row['assessment']]
    votes = {position: sum(row['assessment']['position'] == position for row in answered) for position in POSITIONS}
    weights = report['consensus']['weighted_votes']
    total = sum(weights.values())
    unavailable = sum(row.get('error') == 'unavailable' for row in report['results'])
    return shown({
        'schema_version': 1, 'created': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
        'status': 'complete' if not unavailable else 'partial' if answered else 'failed',
        'pack': prepared['pack'], 'fields': prepared['fields'], 'data': prepared['data'], 'text': prepared['text'],
        'used': prepared['used'], 'left_out': prepared['left_out'], 'facts': prepared['facts'], 'skipped': prepared['skipped'],
        'seed': prepared['fields']['seed'],
        'result': 'none' if not total else 'tie' if report['consensus']['tied'] else report['consensus']['position'],
        'votes': votes, 'invalid': len(report['results']) - len(answered) - unavailable, 'unavailable': unavailable,
        'answered': len(answered), 'personas': len(report['results']),
        'scores': {position: f'{100 * weights[position] / total:.1f}%' if total else 'n/a' for position in POSITIONS},
        'model': report['model'], 'model_digest': report['model_digest'], 'request_key': report['request_key'],
        'elapsed_seconds': round(report['metrics']['elapsed_seconds']), 'retries': report['metrics']['retries'],
        'quotes': [{'role': row['role'], 'focus': row['focus'], 'position': row['assessment']['position'],
                    'confidence': row['assessment']['confidence'], 'text': row['assessment']['summary']}
                   for row in sorted(answered, key=lambda row: (-row['assessment']['confidence'], row['id']))]})


def shown(doc):
    """Adds what the result card needs: each fact's big number and short label, or why there are none."""
    if 'facts' not in doc:                                   # saved before calculated facts existed
        return doc
    facts = [dict(fact, **dict(zip(('value', 'label'), headline(fact)))) for fact in doc['facts']]
    why = '' if facts else why_none(doc['pack']['id'], doc.get('skipped'), doc['fields'].get('removed'))
    seen = dict(doc, facts=facts, no_facts=why)
    if doc.get('mode') == 'plan' and doc.get('plan'):        # worked out again each time, so an older saved plan is checked too
        seen['check'] = plan_check.check(doc)
    return seen


def quoted(text):
    return '“' + text.replace('“', '"').replace('”', '"') + '”'          # it cannot close its own quotes


def opening(title, about, doc):
    """The first lines of a vote or a What if in Chat: what ran, the quoted statement that marks it as data, and the warning."""
    warning = WARNINGS.get(doc['pack']['id'], 'This pack was not checked for accuracy.')
    return [f'**{title}** ({about})', '', pack_ledger.STATEMENT + quoted(doc['fields']['statement']), '',
            f'Accuracy warning: These votes are experimental. {warning}', '']


def fact_lines(doc):
    return [f'- {fact["text"]} Working: {fact["formula"]}.' + (f' Assumes {fact["assumption"]}.' if fact['assumption'] else '') for fact in doc['facts']]


def data_lines(doc):
    metrics = doc['data']['metrics']
    dated = any(row['timestamp'] for row in doc['data']['rows'])
    if len(doc['data']['rows']) == 1 and not dated:         # a list, because six columns do not fit a narrow window
        return ['', 'Data used:', ''] + [f'- {label(metric["name"])}: {phrase(value, metric["unit"])}' for metric, value in zip(metrics, doc['data']['rows'][0]['values'])]
    head = ['timestamp'] * dated + [f'{label(metric["name"])} ({metric["unit"]})' for metric in metrics]
    return ['', 'Data used:', '', '| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + [
        '| ' + ' | '.join([row['timestamp']] * dated + row['values']) + ' |' for row in doc['data']['rows']]


def chat_summary(doc):
    """The only thing Chat receives: pack, the statement voted on, the pack's accuracy warning, calculated facts,
    metrics, values, vote counts and scores.

    No quote, brief, question or pasted text. The statement is typed by the user (search bar or review card), never
    read from pasted data."""
    votes, scores = doc['votes'], doc['scores']
    lines = opening(f'Pack run: {doc["pack"]["name"]}', f'simulated votes from {doc["personas"]} personas', doc)
    if doc.get('facts'):
        lines += ['Calculated facts (worked out in code: the arithmetic is right if the data used below is right. Use these numbers; do not redo the maths, '
                  'and do not take a persona vote as proof of anything):', '']
        lines += fact_lines(doc) + ['']
    lines += ['| Vote | Personas | Weighted score |', '|---|---|---|']
    lines += [f'| {position} | {votes[position]} | {scores[position]} |' for position in POSITIONS]
    if doc['invalid']:
        lines += ['', f'{doc["invalid"]} personas gave no usable answer.']
    return '\n'.join(lines + data_lines(doc))


# ---- the local file. Incognito never reaches these functions.

def save(doc, session_id, path=None):
    """Store a complete result; returns it with its run ID."""
    if doc['status'] != 'complete':
        raise ValueError('Only a run in which every persona was reached can be saved')
    doc = dict(doc, run_id=uuid.uuid4().hex)
    with closing(sqlite3.connect(project_path(path or pack_ledger.path()), timeout=5)) as connection, connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS pack_runs (run_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
            created TEXT NOT NULL, checksum TEXT NOT NULL, document TEXT NOT NULL)''')
        connection.execute('INSERT INTO pack_runs VALUES(?,?,?,?,?)',
                           (doc['run_id'], pack_ledger.owner(session_id), doc['created'], digest(doc), canonical(doc)))
    return doc


def _select(session_id, path, clause='', *values):
    path = project_path(path or pack_ledger.path())
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as connection:
        return connection.execute('SELECT checksum, document FROM pack_runs WHERE owner=? ' + clause, (pack_ledger.owner(session_id), *values)).fetchall()


def _verified(row):
    doc = json.loads(row[1])
    if digest(doc) != row[0]:
        raise ValueError('The saved run was changed on disk')
    return doc


def saved(session_id, path=None):
    """This chat's saved runs, newest first."""
    docs = [_verified(row) for row in _select(session_id, path, 'ORDER BY created DESC, rowid DESC LIMIT ?', MAX_LISTED)]
    return [{'run_id': doc['run_id'], 'created': doc['created'], 'pack': doc['pack']['name'], 'statement': doc['fields']['statement'] if doc.get('mode') != 'plan' else doc['tool']['question'],
             'result': doc['result'], 'seed': doc['seed'], **({'mode': doc['mode']} if 'mode' in doc else {})} for doc in docs]


def delete(run_id, session_id, path=None):
    """Remove one of this chat's saved runs, overwriting its bytes in the file."""
    path = project_path(path or pack_ledger.path())
    if path.is_file():
        with closing(sqlite3.connect(path, timeout=5)) as connection, connection:
            connection.execute('PRAGMA secure_delete=ON')
            if connection.execute('DELETE FROM pack_runs WHERE run_id=? AND owner=?', (run_id, pack_ledger.owner(session_id))).rowcount:
                return {'deleted': run_id}
    raise LookupError('Unknown pack run for this chat')


def replay(run_id, session_id, path=None):
    """The saved result exactly as stored. Nothing is translated and no persona runs."""
    rows = _select(session_id, path, 'AND run_id=?', run_id)
    if not rows:
        raise LookupError('Unknown pack run for this chat')
    return shown(_verified(rows[0]))
