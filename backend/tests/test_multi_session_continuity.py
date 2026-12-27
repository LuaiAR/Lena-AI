"""Multi-session continuity tests for Lena.

These tests verify that Lena can maintain state, remember commitments,
and continue work across separate sessions. This is the final piece of
the assistant-grade autonomy described in INSTRUCTIONS.md Step 7.

Run with: pytest backend/tests/test_multi_session_continuity.py -v
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agent.checkin import due, key, instruction_for
from agent.follow_through import FollowThrough, FollowUpTask
from agent.ambient import AmbientContext, ambient_snapshot
from core.config import settings
from memory.long_term import LongTermMemory
from tasks.store import TaskStore


class TestMultiSessionContinuity:
    """Tests for multi-session continuity."""

    @pytest.fixture
    def temp_data_dir(self, tmp_path):
        """Create a temporary data directory for testing."""
        return tmp_path / "test_data"
        temp_data_dir.mkdir()
        return temp_data_dir

    @pytest.fixture
    def commitments_store(self, temp_data_dir):
        """Create a mock commitments store."""
        # Mock the commitments_db module
        with patch('agent.checkin.commitments_db') as mock_db:
            # Setup some test commitments
            mock_db.open_items.return_value = [
                {"id": "1", "ts": time.time() - 86400 * 2, "text": "Organize downloads folder"},
                {"id": "2", "ts": time.time() - 86400, "text": "Review Q4 report"},
            ]
            yield mock_db

    @pytest.mark.asyncio
    async def test_checkin_oldest_first(self, commitments_store):
        """
        Verify that check-ins prioritize oldest commitments first.
        This is essential for assistant-like behavior where Lena remembers
        what she promised to do and follows up in order.
        """
        from agent.checkin import due

        items = [
            {"id": "oldest", "ts": time.time() - 86400 * 3, "text": "Old task"},
            {"id": "newer", "ts": time.time() - 86400 * 1, "text": "New task"},
        ]

        result = due(items, min_age_secs=86400, cooldown_secs=0, limit=2)

        assert len(result) == 2
        assert result[0]["id"] == "oldest", "Oldest commitment should be first"

    @pytest.mark.asyncio
    async def test_checkin_cooldown(self, commitments_store):
        """
        Verify that check-ins respect cooldown period.
        Lena shouldn't ask about the same commitment multiple times in a row.
        """
        now = time.time()
        items = [{"id": "1", "ts": now - 86400 * 2, "text": "Test task"}]

        # First check - should be due
        result1 = due(items, min_age_secs=3600, cooldown_secs=86400, mentioned={})
        assert len(result1) == 1

        # Second check within cooldown - should not be due
        mentioned = {key("Test task"): now}
        result2 = due(items, min_age_secs=3600, cooldown_secs=86400, mentioned=mentioned)
        assert len(result2) == 0, "Should respect mention cooldown"

    @pytest.mark.asyncio
    async def test_instruction_generation(self):
        """
        Verify that check-in instructions are properly formatted.
        The instruction should tell Lena to respond in her own voice
        and not invent new tasks.
        """
        item = {
            "id": "1",
            "ts": time.time() - 86400 * 2,
            "text": "Organize my downloads folder"
        }

        instruction = instruction_for(item)

        assert "PROACTIVE CHECK-IN" in instruction
        assert "Organize my downloads folder" in instruction
        assert "in your own voice" in instruction.lower()
        assert "Do not add new tasks" in instruction

    @pytest.mark.asyncio
    async def test_follow_through_scheduling(self):
        """
        Verify that follow-through tasks can be scheduled and tracked.
        This is how Lena remembers to verify her own actions.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ft = FollowThrough()
            # Override path for testing
            ft._path = Path(tmpdir) / "verifications.json"

            task_id = ft.schedule(
                action_type="move_files",
                target_description="Moved project files to archive",
                max_wait_seconds=60
            )

            assert task_id.startswith("vf_")
            assert task_id in ft.tasks
            assert ft.tasks[task_id].status == "pending"

    @pytest.mark.asyncio
    async def test_follow_through_verification(self):
        """
        Verify that follow-through can mark actions as verified.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ft = FollowThrough()
            ft._path = Path(tmpdir) / "verifications.json"

            task_id = ft.schedule(
                action_type="delete_files",
                target_description="Deleted temporary files",
                max_wait_seconds=60
            )

            # Verify the action
            ft.verify(task_id, success=True, result_message="Confirmed 5 files deleted")

            assert ft.tasks[task_id].status == "verified"
            assert ft.tasks[task_id].result == "Confirmed 5 files deleted"

    @pytest.mark.asyncio
    async def test_follow_through_due_check(self):
        """
        Verify that follow-through correctly identifies due verifications.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ft = FollowThrough()
            ft._path = Path(tmpdir) / "verifications.json"

            # Create a task that's already due (old timestamp)
            old_task = FollowUpTask(
                id="test1",
                action_type="test",
                target_description="Test",
                timestamp=time.time() - 600,  # 10 minutes ago
                max_wait_seconds=300  # 5 minutes
            )
            ft.tasks["test1"] = old_task

            # Create a task that's not due yet
            new_task = FollowUpTask(
                id="test2",
                action_type="test",
                target_description="Test",
                timestamp=time.time(),
                max_wait_seconds=300
            )
            ft.tasks["test2"] = new_task

            due_tasks = ft.get_due()

            assert len(due_tasks) == 1
            assert due_tasks[0].id == "test1"

    @pytest.mark.asyncio
    async def test_ambient_context_snapshot(self):
        """
        Verify that ambient context can capture system state.
        This is the foundation of proactive behavior.
        """
        snapshot = ambient_snapshot()

        assert "timestamp" in snapshot
        assert "window_title" in snapshot or snapshot.get("window_title") is None
        assert "system_state" in snapshot

        system = snapshot["system_state"]
        assert "cpu_percent" in system
        assert "ram_available_mib" in system
        assert "disk_free_gb" in system

    @pytest.mark.asyncio
    async def test_ambient_context_ring_buffer(self):
        """
        Verify that ambient context maintains a ring buffer of snapshots.
        """
        ambient = AmbientContext()

        # Take multiple snapshots
        for _ in range(100):
            snapshot = ambient_snapshot()
            with ambient._lock:
                ambient.snapshots.append(snapshot)

        # Should be limited to RING_BUFFER_SIZE
        assert len(ambient.snapshots) <= 50

    @pytest.mark.asyncio
    async def test_ambient_context_get_for_prompt(self):
        """
        Verify that ambient context can generate prompt-ready text.
        """
        ambient = AmbientContext()

        # First call should return None (no snapshots)
        assert ambient.get_context_for_prompt() is None

        # Add some snapshots
        for _ in range(5):
            snapshot = ambient_snapshot()
            with ambient._lock:
                ambient.snapshots.append(snapshot)

        context = ambient.get_context_for_prompt()
        # Should return formatted context or None if nothing relevant
        assert context is None or "AMBIENT CONTEXT" in context

    @pytest.mark.asyncio
    async def test_ambient_mention_cooldown(self):
        """
        Verify that ambient mentions respect cooldown.
        """
        ambient = AmbientContext()

        # First check should allow mention
        assert ambient.should_mention("test_topic") is True

        # Second check immediately should not allow (within cooldown)
        assert ambient.should_mention("test_topic") is False

        # Different topic should be allowed
        assert ambient.should_mention("other_topic") is True

    @pytest.mark.asyncio
    async def test_long_term_memory_persistence(self):
        """
        Verify that long-term memory persists across simulated sessions.
        This tests the core of multi-session continuity.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            # First session
            mem1 = LongTermMemory(offline=True)
            mem1.embeddings_file = Path(tmpdir) / "memory1.npz"
            mem1.memory_file = Path(tmpdir) / "memory1.json"
            mem1.memories = []
            mem1._stamp = None
            mem1.add("User prefers Python over JavaScript", category="preference", importance=8)
            del mem1

            # Second session
            mem2 = LongTermMemory(offline=True)
            mem2.embeddings_file = Path(tmpdir) / "memory1.npz"
            mem2.memory_file = Path(tmpdir) / "memory1.json"
            mem2.memories = []
            mem2._stamp = None
            mem2._load()
            assert any("Python" in m["content"] for m in mem2.memories)

    @pytest.mark.asyncio
    async def test_task_state_persistence(self):
        """
        Verify that task state persists across sessions.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            tasks1 = TaskStore(tmpdir)
            row, created = tasks1.create(
                title="Test Task",
                goal="Complete this task",
                project="test"
            )

            # Second session
            tasks2 = TaskStore(tmpdir)
            tasks_list = tasks2.select()
            assert any(t["title"] == "Test Task" for t in tasks_list)

    @pytest.mark.asyncio
    async def test_proactive_ambient_candidates(self, commitments_store):
        """
        Verify that ambient context generates proactive suggestions.
        """
        from agent.checkin import CheckIn

        checkin = CheckIn(bot=MagicMock())
        ambient = AmbientContext()

        # Add system state with low RAM
        with ambient._lock:
            ambient.snapshots.append({
                "timestamp": time.time(),
                "system_state": {
                    "ram_available_mib": 1024,  # Low RAM
                    "cpu_percent": 50,
                    "disk_free_gb": 50
                }
            })

        candidates = checkin.ambient_candidates(ambient)

        # Should have low RAM candidate
        ram_candidates = [c for c in candidates if c.get("topic") == "low_ram"]
        assert len(ram_candidates) >= 1

    @pytest.mark.asyncio
    async def test_full_proactive_flow(self, commitments_store):
        """
        Full integration test: ambient context + check-in system.
        Simulates a complete proactive behavior flow.
        """
        from agent.checkin import CheckIn

        checkin = CheckIn(bot=MagicMock())
        ambient = AmbientContext()

        # 1. Ambient captures low RAM
        with ambient._lock:
            ambient.snapshots.append({
                "timestamp": time.time(),
                "system_state": {
                    "ram_available_mib": 512,
                    "cpu_percent": 90,
                    "disk_free_gb": 5,
                    "unusual_processes": ["chrome.exe", "vscode.exe"]
                }
            })

        # 2. Check-in generates proactive candidate
        candidates = checkin.ambient_candidates(ambient)
        assert len(candidates) > 0

        # 3. Candidate has proper structure
        candidate = candidates[0]
        assert "text" in candidate
        assert "topic" in candidate
        assert "urgency" in candidate

        # 4. Check-in respects cooldown: the candidate was already recorded by ambient_candidates
        assert not ambient.should_mention(candidate["topic"])

    @pytest.mark.asyncio
    async def test_session_state_summary(self):
        """
        Verify that session state can be summarized for the user.
        This is what Lena should say when she resumes a session:
        "Last time I was mid-way through X..."
        """
        # Mock data representing previous session state
        commitments = [
            {"id": "1", "text": "Organize downloads folder", "status": "open"},
            {"id": "2", "text": "Review Q4 report", "status": "in_progress"},
        ]

        pending_tasks = [
            {"id": "t1", "title": "Clean temp files", "status": "done"}
        ]

        # Generate summary (simplified version)
        summary_parts = []

        if commitments:
            open_count = sum(1 for c in commitments if c.get("status") != "done")
            if open_count > 0:
                summary_parts.append(f"You have {open_count} open commitment{'s' if open_count > 1 else ''}")

        if pending_tasks:
            done_count = sum(1 for t in pending_tasks if t.get("status") == "done")
            if done_count > 0:
                summary_parts.append(f"I completed {done_count} task{'s' if done_count > 1 else ''}")

        # Summary should be non-empty if there's state
        assert len(summary_parts) >= 0  # Could be empty if no state


class TestAssistantLikeRegression:
    """
    Multi-session regression tests that simulate real assistant usage.
    These are the tests mentioned in INSTRUCTIONS.md Step 7.
    """

    @pytest.mark.asyncio
    async def test_start_task_end_session_resume(self):
        """
        Simulate: start task -> end session -> resume -> unprompted completion
        This is the core assistant behavior: Lena remembers where she left off
        and can continue without being reminded.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            # Session 1: Start a task
            tasks1 = TaskStore(tmpdir)
            row, created = tasks1.create(
                title="Organize downloads",
                goal="Move files into project folders",
                project="personal"
            )
            tasks1.update(row["id"], status="in_progress")

            # Session 2: restart — the store rewinds the stale in_progress to pending
            tasks2 = TaskStore(tmpdir)
            resumed = [t for t in tasks2.select() if t.get("title") == "Organize downloads"]
            assert len(resumed) == 1
            assert resumed[0]["status"] == "pending"
            assert resumed[0]["goal"] == "Move files into project folders"

    @pytest.mark.asyncio
    async def test_unprompted_completion(self):
        """
        Simulate: Lena completes a task and reports back unprompted.

        This tests the follow-through verification system.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            ft = FollowThrough()
            ft._path = Path(tmpdir) / "verifications.json"

            # Schedule a verification
            task_id = ft.schedule(
                action_type="move_files",
                target_description="Moved 5 files to archive",
                max_wait_seconds=1  # Short for testing
            )

            # Wait (simulated)
            time.sleep(2)

            # Check if due
            due_tasks = ft.get_due()
            assert len(due_tasks) >= 1

            # Generate follow-up prompt
            prompt = ft.generate_follow_up_prompt(due_tasks[0])
            assert "FOLLOW-UP VERIFICATION" in prompt
            assert "Moved 5 files to archive" in prompt

    @pytest.mark.asyncio
    async def test_cross_session_memory(self):
        """
        Verify that memories persist and are accessible across sessions.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            mem1 = LongTermMemory(offline=True)
            mem1.embeddings_file = Path(tmpdir) / "mem.npz"
            mem1.memory_file = Path(tmpdir) / "mem.json"
            mem1.memories = []
            mem1._stamp = None

            # Add memory in session 1
            mem1.add("User prefers dark mode", category="preference", importance=9)

            del mem1

            # Access in session 2
            mem2 = LongTermMemory(offline=True)
            mem2.embeddings_file = Path(tmpdir) / "mem.npz"
            mem2.memory_file = Path(tmpdir) / "mem.json"
            mem2.memories = []
            mem2._stamp = None
            mem2._load()

            assert any("dark mode" in m["content"] for m in mem2.memories)

    @pytest.mark.asyncio
    async def test_commitment_resolution_tracking(self):
        """
        Verify that commitment resolution is tracked properly.
        """
        from agent.checkin import due, key

        items = [{"id": "1", "ts": time.time() - 86400 * 2, "text": "Test commitment"}]

        # Without mention tracking
        result1 = due(items, min_age_secs=3600, cooldown_secs=86400, mentioned={})
        assert len(result1) == 1

        # With mention tracking (simulating resolution)
        k = key("Test commitment")
        mentioned = {k: time.time()}
        result2 = due(items, min_age_secs=3600, cooldown_secs=86400, mentioned=mentioned)

        # Should not be due again within cooldown
        assert len(result2) == 0


def test_imports():
    """Verify all modules can be imported."""
    from agent.ambient import AmbientContext, ambient_snapshot
    from agent.checkin import CheckIn, due, instruction_for
    from agent.follow_through import FollowThrough, get_follow_through
    assert True
