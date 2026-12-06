"""Offline regression tests for Cognitive Core conversation and local memory."""
import json
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac"))
import brain_v2 as brain
from cognitive_core import CognitiveCore, Personality, build_core
from cognitive_memory import MemoryStore


class LocalMemory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name) / "cognitive.sqlite3"
        self.store = MemoryStore(self.path, clock=lambda: 123)

    def test_persists_timestamps_provenance_updates_and_deletion(self):
        memory_id = self.store.add("The favorite garden tea is mint.")
        other = MemoryStore(self.path, clock=lambda: 456)
        fact = other.recall("mint tea")[0]
        self.assertEqual((fact.id, fact.category, fact.provenance, fact.created_at),
                         (memory_id, "personal", "explicit_chat", 123))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(other.correct(memory_id, "The favorite garden tea is ginger."))
        self.assertFalse(other.recall("mint"))
        self.assertEqual(other.recall("ginger")[0].updated_at, 456)
        self.assertTrue(other.forget(memory_id))
        self.assertFalse(MemoryStore(self.path).recall())

    def test_subject_scope_and_category_counts(self):
        self.store.add("A mint tea preference.")
        secret = self.store.add("A private tea preference.", person_id="verified-id")
        self.store.add("Observed the first local demo.", category="episodic", provenance="selected_event")
        self.store.add("The robot's name is Meccanoid.", category="self", provenance="configuration")
        self.assertEqual(len(self.store.recall("tea")), 1)
        self.assertEqual(len(self.store.recall("tea", person_id="verified-id")), 2)
        self.assertFalse(self.store.correct(secret, "Changed"))
        self.assertFalse(self.store.forget(secret))
        self.assertEqual(self.store.counts(), {"personal": 2, "episodic": 1, "self": 1})

    def test_retrieval_returns_a_small_relevant_set(self):
        for i in range(6):
            self.store.add(f"Tea selection {i}.")
        self.store.add("A canoe and paddle.")
        self.assertEqual(len(self.store.recall("tea")), 3)
        self.assertEqual([m.text for m in self.store.recall("canoe")], ["A canoe and paddle."])
        self.assertEqual(self.store.recall("unmatched"), [])

    def test_configured_self_knowledge_preserves_deletion_across_restarts(self):
        configured = MemoryStore(self.path, self_knowledge="Meccanoid can tell jokes.")
        entry, = configured.recall("Meccanoid")
        self.assertEqual((entry.category, entry.provenance), ("self", "configuration"))
        self.assertTrue(configured.forget(entry.id))
        self.assertEqual(MemoryStore(self.path, self_knowledge="Meccanoid can tell jokes.").recall("Meccanoid"), [])
        changed = MemoryStore(self.path, self_knowledge="Meccanoid can observe camera brightness.")
        self.assertIn("brightness", changed.recall("Meccanoid")[0].text)

    def test_episode_selection_deduplicates_while_preserving_provenance(self):
        self.store.record_episode("recovered")
        self.store.record_episode("recovered")
        self.store.record_episode("recovery_exhausted")
        episodes = self.store.recall("Explore")
        self.assertEqual({e.provenance for e in episodes}, {"explorer:recovered", "explorer:recovery_exhausted"})
        self.assertEqual(self.store.counts()["episodic"], 2)



class CognitiveConversation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = pathlib.Path(tmp.name) / "facts.sqlite3"
        self.core = build_core({"COGNITIVE_CORE": "1", "COGNITIVE_MEMORY_PATH": str(self.db),
                                "COGNITIVE_HUMOR": "-20", "COGNITIVE_CURIOSITY": "bad"})

    def test_explicit_memory_commands_use_the_normal_answer_path(self):
        with patch.multiple(brain, COGNITION=self.core, llm_chunks=Mock()):
            reply, meta = brain.answer("Remember that the house tea is mint.", "memory-test")
            self.assertIn("memory 2", reply)
            self.assertEqual(meta["route"], "memory")
            self.assertIn("mint", brain.answer("What do you remember about tea?", "memory-test")[0])
            brain.answer("Correct memory 2 to the house tea is ginger.", "memory-test")
            self.assertIn("ginger", brain.answer("Recall memories about tea", "memory-test")[0])
            brain.answer("Forget memory 2.", "memory-test")
            self.assertIn("couldn't find", brain.answer("Recall memories about tea", "memory-test")[0])
            brain.llm_chunks.assert_not_called()

    def test_memory_payloads_bypass_every_action_matcher(self):
        commands = (
            ("Please, remember that the note says shut down the robot.", "saved"),
            ("Correct memory 2 to the note says confirm reboot and stop.", "corrected"),
            ("Recall memories about the note that says stop and start explore", "confirm reboot"),
            ("Forget memory 2 if I say shut down the robot", "memory number"),
            ("Forget memory 2.", "forgot"),
        )
        blocked = Mock(side_effect=AssertionError("An action matcher ran for a memory command"))
        with patch.multiple(brain, COGNITION=self.core, shutdown_flow=blocked,
                            reboot_flow=blocked, route=blocked, llm_chunks=blocked):
            for utterance, expected in commands:
                with self.subTest(utterance=utterance):
                    emitted = []
                    reply, meta = brain.answer(utterance, "memory-actions", emitted.append)
                    self.assertEqual(meta["route"], "memory")
                    self.assertIn(expected, reply)
                    self.assertEqual(emitted, [reply])
        blocked.assert_not_called()

    def test_recall_cannot_confirm_a_pending_shutdown(self):
        pending = {"active": time.time(), "other": time.time()}
        action = Mock(return_value=(200, {"ok": True}))
        with patch.multiple(brain, COGNITION=self.core, SHUT_PENDING=pending, safety=action):
            reply, meta = brain.answer("Recall memories about confirm shutdown", "active")
        self.assertEqual(meta["route"], "memory")
        self.assertIn("couldn't find", reply)
        self.assertEqual(set(pending), {"other"})
        action.assert_not_called()

    def test_explicit_memory_payloads_are_safe_even_if_memory_or_core_is_off(self):
        disabled_memory = build_core({"COGNITIVE_CORE": "1", "COGNITIVE_MEMORY": "0"})
        for core in (None, disabled_memory):
            with self.subTest(cognitive_core=core is not None):
                with patch.multiple(brain, COGNITION=core, safety=Mock()):
                    reply, meta = brain.answer("Remember that the reminder says shut down the robot.", "off")
                    brain.safety.assert_not_called()
                self.assertEqual(meta["route"], "memory")
                self.assertIn("turned off", reply)
        self.assertFalse(self.db.exists())

    def test_standalone_operational_commands_keep_existing_dispatch(self):
        safety = Mock(return_value=(200, {"ok": True, "dry": True}))
        commands = (
            ("Shut down the robot", "shutdown", "/shutdown"),
            ("Reboot the robot", "reboot", "/reboot"),
            ("Confirm reboot", "reboot", "/reboot"),
            ("Please restart the Pi 5.", "reboot", "/reboot"),
            ("Start explore for 2 min", "start_explore", "/mode"),
        )
        with patch.multiple(brain, COGNITION=self.core, safety=safety):
            for utterance, expected_tool, expected_path in commands:
                with self.subTest(utterance=utterance):
                    safety.reset_mock()
                    _, meta = brain.answer(utterance, "direct-action")
                    self.assertEqual(meta["tool"], expected_tool)
                    safety.assert_called_once()
                    self.assertEqual(safety.call_args.args[0], expected_path)
            enroll = Mock(return_value=("I remember your face.", {"ok": True}))
            with patch.dict(brain.TOOLS, learn_face=enroll):
                _, meta = brain.answer("Remember my face, my name is Sam", "direct-action")
                self.assertEqual(meta["tool"], "learn_face")
                enroll.assert_called_once_with(name="Sam")
        self.assertFalse(self.db.exists())

    def test_reboot_words_in_ordinary_chat_are_not_a_direct_command(self):
        with patch.multiple(brain, COGNITION=self.core, HIST={}, safety=Mock(),
                            llm_chunks=Mock(return_value=iter(["Okay."]))):
            _, meta = brain.answer("I don't want to reboot the robot.", "ordinary-chat")
            self.assertEqual(meta["route"], "llm")
            brain.safety.assert_not_called()

    def test_relevant_shareable_memory_is_context_for_local_streaming(self):
        self.core.memory.add("I prefer mint tea.")
        self.core.memory.add("Private mint note.", person_id="verified-someone")
        self.core.memory.add("An unrelated canoe note.")
        chunks = Mock(return_value=iter(["Try ", "mint."]))
        with patch.multiple(brain, COGNITION=self.core, HIST={}, llm_chunks=chunks):
            emitted = []
            reply, meta = brain.answer("Do you have any tea suggestions?", "prompt-test", emitted.append)
        self.assertEqual(meta["route"], "llm")
        self.assertEqual(reply, "Try mint.")
        self.assertTrue(emitted)
        prompt = chunks.call_args.args[0][0]["content"]
        entries = json.loads(prompt.rsplit("\n", 1)[1])
        self.assertEqual(entries, [{"source": "shared household statement from an unverified speaker",
                                    "text": "I prefer mint tea."}])
        self.assertIn("First-person wording in a shared household statement belongs to its original speaker.", prompt)
        self.assertIn("humor 0", prompt)
        self.assertIn("curiosity 80", prompt)
        self.assertNotIn("Private mint note", prompt)
        self.assertNotIn("canoe", prompt)

    def test_memory_errors_and_disabled_switch_keep_conversation_available(self):
        self.assertIsNone(build_core({}))
        self.assertIsNone(build_core({"COGNITIVE_CORE": "1", "COGNITIVE_MEMORY": "0"}).memory)
        bad = Mock()
        bad.recall.side_effect = sqlite3.OperationalError("locked")
        failed = CognitiveCore(Personality(), bad)
        self.assertIn("personality levels", failed.prompt("tea").lower())
        self.assertIn("can't reach", failed.command("Recall memories"))
        self.assertIsNone(failed.command("Remember my face"))

    def test_verified_memory_api_is_actor_scoped_and_default_chat_is_shared(self):
        self.core.command("Remember that plum tea is my preference.", person_id="verified-a")
        self.assertIn("plum", self.core.command("Recall memories about plum", person_id="verified-a"))
        self.assertIn("couldn't find", self.core.command("Recall memories about plum", person_id="verified-b"))
        self.assertNotIn("plum", self.core.prompt("plum"))
        self.assertIn("plum", self.core.prompt("plum", person_id="verified-a"))

    def test_stop_stays_on_existing_route(self):
        stop = Mock(return_value=("Stopped.", {"ok": True}))
        with patch.object(brain, "COGNITION", self.core), patch.dict(brain.TOOLS, stop=stop):
            for utterance in ("STOP!", "Please stop", "Halt", "Freeze", "E-stop"):
                with self.subTest(utterance=utterance):
                    stop.reset_mock()
                    reply, meta = brain.answer(utterance, "stop-test")
                    self.assertEqual((reply, meta["tool"]), ("Stopped.", "stop"))
                    stop.assert_called_once()
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
