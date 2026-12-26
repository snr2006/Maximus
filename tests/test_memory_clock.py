"""Finding a stored record must not depend on the hour or date it was stored.

The search index hashes words into a small signed vector, so a hashed time stamp could cancel a word of the record:
"26T08" cancelled "inventory", so an inventory note stored on the 26th from 08:00 to 09:00 UTC (13:30 to 14:30 IST) was
missed. Day and hour are hashed as one word, so every word has its own bad hours on its own days.
"""
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from core import graph_memory
from core.graph_memory import GraphMemory
from core.graph_writer import AsyncGraphWriter
from core.ingestion import PROJECT_ROOT, normalize_observations, timestamp
from core.vector_index import embed
from memory.graph_context import MemoryManager

HOURS = [f'2026-12-26T{hour:02d}:05:06.123456Z' for hour in range(24)]
MONTH = [f'2026-12-{day:02d}T{hour:02d}:05:06.123456Z' for day in range(1, 32) for hour in range(24)]
MIDNIGHTS = [f'2026-{month:02d}-{day:02d}T00:00:00.000000Z' for month in range(1, 12) for day in range(1, 29)]
WORDS = ('inventory stock capacity demand freight shipping delay port price cost sales orders budget revenue temperature '
         'rain power energy copper wheat fuel staff supplier warehouse bridge strike yield bond drone risk').split()
LATER = '2027-01-01T00:00:00Z'


def record(word, stamp, value=84.):
    """The record "Inventory update: inventory=84" becomes, exactly as Chat stores it."""
    rows, _ = normalize_observations({word: value}, as_of=stamp, received_at=stamp)
    return {'scope': 'swarm', **rows[0]}


class MemoryClockTests(unittest.TestCase):
    def folder(self):
        (PROJECT_ROOT / 'build').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=PROJECT_ROOT / 'build')
        self.addCleanup(temporary.cleanup)
        return Path(temporary.name)

    def test_note_is_found_whatever_hour_it_was_stored(self):
        for stamp in HOURS:
            for queued in (False, True):
                with self.subTest(stamp=stamp, queued=queued), GraphMemory(':memory:') as graph:
                    if queued:       # still in the write queue: scored by GraphMemory.search itself
                        writer = AsyncGraphWriter(graph)
                        with graph._lock:
                            writer.upsert_node('note', record('inventory', stamp), observed_at=stamp, available_at=stamp)
                            self.assertTrue(graph._pending)
                            found = MemoryManager(graph, lexical=lambda _: '', writer=False).retrieve_context(
                                'inventory', operational_only=True, as_of=LATER)
                        writer.close()
                    else:
                        graph.upsert_node('note', record('inventory', stamp), observed_at=stamp, available_at=stamp)
                        found = MemoryManager(graph, lexical=lambda _: '', writer=False).retrieve_context(
                            'inventory', operational_only=True, as_of=LATER)
                    self.assertIn('84', found)

    def test_no_hour_or_date_hides_any_common_word(self):
        stamps = MONTH + MIDNIGHTS
        for word in WORDS:
            for start in range(0, len(stamps), 256):          # a search returns at most 256 records
                group = stamps[start:start + 256]
                with self.subTest(word=word, start=start), GraphMemory(':memory:') as graph:
                    for stamp in group:
                        graph.upsert_node(stamp, record(word, stamp), observed_at=stamp, available_at=stamp)
                    self.assertEqual({hit['node_id'] for hit in graph.search(word, LATER, top_k=256)}, set(group))

    def test_search_without_numpy_finds_the_same_notes(self):
        with GraphMemory(':memory:') as graph:
            for stamp in HOURS:
                graph.upsert_node(stamp, record('inventory', stamp), observed_at=stamp, available_at=stamp)
            fast = graph.search('inventory', LATER, top_k=64)
            with patch('core.vector_index._numpy', return_value=None):
                slow = graph.search('inventory', LATER, top_k=64)
        self.assertEqual(len(fast), 24)
        self.assertEqual([hit['node_id'] for hit in slow], [hit['node_id'] for hit in fast])
        for left, right in zip(slow, fast):
            self.assertAlmostEqual(left['score'], right['score'], places=6)

    def test_time_stamp_inside_text_or_question_hides_nothing(self):
        stamps = ('2026-12-26T08:05:06Z', '2026-12-26T08:05', '2026-12-26 08:05:06', '2026-12-26T08:05:06.123456+05:30')
        with GraphMemory(':memory:') as graph:
            for stamp in stamps:
                graph.upsert_node(stamp, {'text': f'delay counted {stamp}'}, observed_at=HOURS[0], available_at=HOURS[0])
            graph.upsert_node('plain', {'text': 'delay counted'}, observed_at=HOURS[0], available_at=HOURS[0])
            for question in ('delay', *(f'delay at {stamp}' for stamp in stamps)):
                self.assertEqual({hit['node_id'] for hit in graph.search(question, LATER)}, {'plain', *stamps}, question)

    def test_other_numbers_and_plain_dates_stay_searchable(self):
        with GraphMemory(':memory:') as graph:
            graph.upsert_node('order', {'text': 'purchase 20418 due 2027-03-09'}, observed_at=HOURS[0], available_at=HOURS[0])
            graph.upsert_node('other', {'text': 'purchase'}, observed_at=HOURS[0], available_at=HOURS[0])
            for question in ('20418', '2027-03-09'):
                self.assertEqual(graph.search(question, LATER)[0]['node_id'], 'order')

    def test_two_connections_and_past_dates_always_see_the_newest_visible_version(self):
        path, chance = self.folder() / 'graph.db', random.Random(5)
        archive = {}
        with GraphMemory(path) as reader, GraphMemory(path) as writer:
            for step in range(160):
                stamp, name = chance.choice(HOURS), f'note:{chance.randrange(12)}'       # versions arrive out of order
                if stamp in archive.setdefault(name, {}):
                    continue
                gone = chance.random() < .3
                target = chance.choice((reader, writer))
                if gone:
                    target.delete(name, observed_at=stamp, available_at=stamp)
                else:
                    target.upsert_node(name, record('inventory', stamp), observed_at=stamp, available_at=stamp)
                archive[name][stamp] = gone
                for as_of in (LATER, chance.choice(HOURS)):
                    visible = {name: max(stamp for stamp in versions if stamp <= as_of) for name, versions in archive.items()
                               if min(versions, default=LATER + 'x') <= as_of}
                    expected = {(name, timestamp(stamp)[1]) for name, stamp in visible.items() if not archive[name][stamp]}
                    for graph in (reader, writer):
                        self.assertEqual({(hit['node_id'], hit['updated_at']) for hit in graph.search('inventory', as_of, 32)}, expected)

    def old_archive(self, path):
        """An archive as the earlier version wrote it: one vector for each record, with its time stamps hashed in."""
        with GraphMemory(path) as graph:
            for stamp in HOURS:
                graph.upsert_node('note:' + stamp, record('inventory', stamp), observed_at=stamp, available_at=stamp)
            graph.upsert_node('note:' + HOURS[8], record('inventory', HOURS[9], 90.), observed_at=HOURS[9], available_at=HOURS[9])
            graph.upsert_node('gone', record('inventory', HOURS[8]), observed_at=HOURS[8], available_at=HOURS[8])
            graph.delete('gone', observed_at=HOURS[9], available_at=HOURS[9])
            graph.upsert_edge('edge', 'note:' + HOURS[8], 'note:' + HOURS[9], 'next', observed_at=HOURS[9], available_at=HOURS[9])
            graph.vectors.upsert('loose', embed('inventory'), HOURS[0], version=10**9)     # no archived record behind it
            graph._conn.execute('DELETE FROM graph_vectors WHERE is_active=2')
            return self.contents(graph)

    @staticmethod
    def contents(graph):
        """Every archived record and every vector of the earlier version, byte for byte."""
        return (graph.fingerprint(), graph._conn.execute('''SELECT node_id,version,updated_at,is_active,observed_us,vector
            FROM graph_vectors WHERE is_active<2 ORDER BY node_id,version''').fetchall())

    def check_archive(self, graph, before):
        self.assertEqual(self.contents(graph), before)
        self.assertEqual({hit['node_id'] for hit in graph.search('inventory', LATER, top_k=64)},
                         {'loose', *('note:' + stamp for stamp in HOURS)})
        self.assertEqual({hit['node_id'] for hit in graph.search('inventory', HOURS[8], top_k=64)},      # point in time
                         {'loose', 'gone', *('note:' + stamp for stamp in HOURS[:9])})

    def test_old_archive_is_completed_once_and_nothing_in_it_changes(self):
        path = self.folder() / 'graph.db'
        before = self.old_archive(path)
        with GraphMemory(path) as graph:
            self.check_archive(graph, before)
            with graph.fork() as branch:
                self.check_archive(branch, before)
                branch.rollback_to(HOURS[8])
                self.assertEqual(len(branch.search('inventory', LATER, top_k=64)), 11)
        with patch.object(graph_memory, 'embed', side_effect=AssertionError('indexed twice')):
            again = GraphMemory(path)
        with again:
            self.check_archive(again, before)

    def test_interrupted_indexing_loses_nothing_and_continues(self):
        path = self.folder() / 'graph.db'
        before = self.old_archive(path)
        calls = []

        def failing(text):
            calls.append(text)
            if len(calls) > 5:
                raise OSError('interrupted')
            return embed(text)
        with patch.object(graph_memory, 'embed', failing), self.assertRaises(OSError):
            GraphMemory(path)
        with GraphMemory(path) as graph:
            self.check_archive(graph, before)


if __name__ == '__main__':
    unittest.main()
