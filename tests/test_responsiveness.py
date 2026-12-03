"""Phase 14 pacing, audio endpoint, and Ollama request checks; no real audio/LLM.

Run: python3 -m unittest tests.test_responsiveness
"""

import array
import copy
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import core.assistant as assistant_module
import memory.db as db
import models.llm as llm
from utils.tts import SentenceStream
from voice import stt
from tests.voice_pcm import voiced_frame


class SentencePacingTests(unittest.TestCase):
    def collect(self, fragments):
        stream = SentenceStream()
        chunks = []
        for fragment in fragments:
            chunks.extend(stream.feed(fragment))
        chunks.extend(stream.flush())
        self.assertEqual(stream.flush(), [])
        return chunks

    def test_short_tails_join_across_every_token_boundary(self):
        for tail in ("Sire.", "Boss.", "Sire,", "as requested.", "Go on now."):
            text = f"Google Chrome is now open, {tail}"
            for split in range(len(text) + 1):
                with self.subTest(tail=tail, split=split):
                    self.assertEqual(self.collect([text[:split], text[split:]]), [text])
            self.assertEqual(self.collect(list(text)), [text])

    def test_leading_honorific_and_standalone_short_reply_survive(self):
        text = "Sire, Google Chrome is open."
        self.assertEqual(self.collect(list(text)), [text])
        self.assertEqual(self.collect(["Yes."]), ["Yes."])
        self.assertEqual(self.collect(["All", " done"]), ["All done"])
        self.assertEqual(self.collect([" ", "\n", ""]), [])

    def test_streams_before_next_clause_finishes(self):
        stream = SentenceStream()
        self.assertEqual(stream.feed("Google Chrome is now open, "), [])
        self.assertEqual(stream.feed("Si"), [])
        self.assertEqual(stream.feed("re. "), [])
        self.assertEqual(
            stream.feed("Your next command"), ["Google Chrome is now open, Sire."]
        )
        self.assertEqual(stream.feed(" can be typed here"), [])
        self.assertEqual(stream.flush(), ["Your next command can be typed here"])

    def test_numbers_and_text_are_preserved_in_character_stream(self):
        text = "RAM is 1,000 MB, 21.22% used, Boss."
        self.assertEqual(self.collect(list(text)), [text])

    def test_reply_voice_queues_one_invocation_for_honorific_tail(self):
        import app.main as main

        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        with patch.object(main.tts, "speak") as speak:
            voice = main._ReplyVoice()
            voice.feed("Google Chrome is open, ")
            voice.feed("Sire.")
            speak.assert_not_called()
            voice.finish()
            speak.assert_called_once_with("Google Chrome is open, Sire.")

    def test_cancel_discards_pending_clause_and_tail(self):
        import app.main as main

        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)
        with patch.object(main.tts, "speak") as speak:
            voice = main._ReplyVoice()
            voice.feed("Google Chrome is open, ")
            llm.cancel_generation_flag.set()
            voice.feed("Sire.")
            voice.finish()
            speak.assert_not_called()


class SpeechEndpointTests(unittest.TestCase):
    def test_short_pause_resets_hangover_and_preserves_word_endings(self):
        listener = stt.VoiceListener(lambda _: None, lambda _: None, lambda _: None, lambda: True)
        silence = array.array("h", [0] * stt.FRAME_SAMPLES)
        # A 100 ms intra-word pause stays in the same utterance; 150 ms ends it.
        frames = ([voiced_frame(i, 1000) for i in range(20)] + [silence] * 10
                  + [voiced_frame(i, 1000) for i in range(30, 42)] + [silence] * 15)
        captured = []
        reads = []
        frame_iterator = iter(frames)

        def read_frame(_):
            frame = next(frame_iterator)
            reads.append(frame)
            return frame

        def handle(samples, *_):
            captured.append(samples)
            listener.stop()

        with patch.object(listener, "_read_frame", side_effect=read_frame), \
             patch.object(listener, "_submit_audio", side_effect=handle):
            listener._listen_loop(None)

        self.assertEqual(len(captured), 1)
        self.assertEqual(len(reads), len(frames))
        self.assertEqual(captured[0], array.array("h", (s for f in frames for s in f)))
        self.assertEqual(stt.SILENCE_HANGOVER_SECONDS, 0.15)
        self.assertEqual(stt.FRAME_MS, 10)


class LlmLatencyTests(unittest.TestCase):
    def setUp(self):
        llm.clear_cancellation()
        self.addCleanup(llm.clear_cancellation)

    @staticmethod
    def stream(*chunks):
        return io.BytesIO(b"".join(json.dumps(chunk).encode() + b"\n" for chunk in chunks))

    def test_generation_options_and_streaming_on_tool_and_final_rounds(self):
        for tools in (assistant_module.AVAILABLE_TOOLS, None):
            with self.subTest(with_tools=bool(tools)):
                fragments = []
                response = self.stream(
                    {"message": {"role": "assistant", "content": "Sire, "}},
                    {"message": {"content": "Google Chrome is open."}, "done": True},
                )
                with patch.object(llm, "_local_urlopen", return_value=response) as urlopen:
                    assembled = llm.query_ollama(
                        [{"role": "user", "content": "Open Chrome"}], tools=tools,
                        on_text=fragments.append,
                    )
                payload = json.loads(urlopen.call_args.args[0].data)
                self.assertEqual(payload["options"], {"num_ctx": 4096, "temperature": 0.1})
                self.assertTrue(payload["stream"])
                self.assertEqual("tools" in payload, bool(tools))
                self.assertEqual(fragments, ["Sire, ", "Google Chrome is open."])
                self.assertEqual(assembled["content"], "".join(fragments))

    def test_stream_still_assembles_tool_calls_and_honors_cancellation(self):
        calls = [{"function": {"name": "open_target", "arguments": {"target": "Chrome"}}}]
        response = self.stream({"message": {"tool_calls": calls}, "done": True})
        with patch.object(llm, "_local_urlopen", return_value=response):
            self.assertEqual(llm.query_ollama([])["tool_calls"], calls)

        response = self.stream({"message": {"content": "Must not be spoken"}})
        fragments = []
        llm.cancel_generation_flag.set()
        with patch.object(llm, "_local_urlopen", return_value=response):
            with self.assertRaises(llm.GenerationCancelled):
                llm.query_ollama([], on_text=fragments.append)
        self.assertEqual(fragments, [])
        self.assertTrue(llm._generation_idle.is_set())

    def test_six_saved_messages_preserve_system_facts_and_live_tool_chain(self):
        requests = []
        tool_response = {
            "role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "get_system_status", "arguments": {}}},
                {"function": {"name": "recall_facts", "arguments": {"query": "editor"}}},
            ],
        }

        def query(messages, tools, on_text):
            requests.append((copy.deepcopy(messages), tools))
            if tools is not None:
                return copy.deepcopy(tool_response)
            if on_text is not None:
                on_text("Sire, all checks finished.")
            return {"role": "assistant", "content": "Sire, all checks finished."}

        with tempfile.TemporaryDirectory() as directory, \
             closing(sqlite3.connect(Path(directory) / "history.db")) as connection, \
             patch.object(db, "DB_PATH", Path(directory) / "history.db"), \
             patch.object(assistant_module, "init_memory_bank"), \
             patch.object(assistant_module, "recall_facts", return_value="preferred editor: Code"), \
             patch.object(assistant_module, "query_ollama", side_effect=query), \
             patch.object(assistant_module, "execute_tool_call", return_value="tool result") as tool:
            assistant = assistant_module.MaximusAssistant()
            for turn in range(10):
                db.save_message("user", f"Old request {turn}")
                db.save_message("assistant", f"Old answer {turn}")
            command = "Check my system and preferred editor"
            expected_history = db.get_recent_history(5) + [{"role": "user", "content": command}]
            spoken = []
            self.assertEqual(assistant.process_input(command, spoken.append, modality="voice"), "all checks finished.")
            self.assertEqual(spoken, ["all checks finished."])
            self.assertEqual(len(db.get_recent_history(100)), 22)  # DB retention unchanged.

        self.assertEqual(len(requests), assistant_module.MAX_TOOL_ROUNDS + 1)
        self.assertEqual(tool.call_count, assistant_module.MAX_TOOL_ROUNDS * 2)
        for index, (messages, _) in enumerate(requests):
            self.assertEqual(messages[0], {"role": "system", "content": llm.SYSTEM_PROMPT})
            self.assertIn("preferred editor: Code", messages[1]["content"])
            self.assertEqual(messages[2:8], expected_history)
            chain = messages[8:]
            self.assertEqual(len(chain), index * 3)
            for offset in range(0, len(chain), 3):
                self.assertEqual(chain[offset], tool_response)
                self.assertEqual([r["tool_name"] for r in chain[offset + 1:offset + 3]],
                                 ["get_system_status", "recall_facts"])
        self.assertIsNone(requests[-1][1])


if __name__ == "__main__":
    unittest.main()
