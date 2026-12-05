"""Focused checks for Phase 8's fact bank. Run: python3 -m tests.test_memory_bank"""

import tempfile
from pathlib import Path

from memory.memory_manager import MemoryBank


def main() -> int:
    with tempfile.TemporaryDirectory() as directory:
        bank = MemoryBank(Path(directory) / "memory_bank.db")
        assert bank.remember_fact("preference", "preferred_editor", "VS Code") == (
            "Saved memory: preference / preferred_editor."
        )
        assert bank.remember_fact("preference", "preferred_editor", "Cursor") == (
            "Updated memory: preference / preferred_editor."
        )
        bank.remember_fact("project", "name", "Maximus")

        editor_facts = bank.recall_facts("Which editor do I prefer?")
        assert "preferred_editor: Cursor" in editor_facts, editor_facts
        project_facts = bank.recall_facts("Tell me about the Maximus project")
        assert "[project] name: Maximus" in project_facts, project_facts
        assert "No saved facts found." in MemoryBank(Path(directory) / "empty.db").recall_facts("anything")

    print("memory bank: all checks passed")
    return 0


def load_tests(loader, tests, pattern):
    """Also run these script checks under `unittest discover` (see tests/script_checks.py)."""
    from tests.script_checks import suite
    return suite(main, __name__)


if __name__ == "__main__":
    raise SystemExit(main())
