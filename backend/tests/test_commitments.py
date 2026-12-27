import sqlite3
import time
from contextlib import closing

from agent.commitments import extract, format_open, record_turn, closure
from core.commitments_db import CommitmentsDB


def test_extract_finds_promise():
    text = "The backup finished. I will verify the checksums next."
    assert extract(text) == ["I will verify the checksums next."]


def test_extract_ignores_plain_and_questions():
    text = "The file exists and it is fine. Should I delete it?"
    assert extract(text) == []


def test_extract_dedupes_and_caps():
    text = " ".join([
        "I will back up the config file before editing it.",
        "I will back up the config file before editing it.",
        "I'll schedule a cleanup task for the downloads folder.",
        "I am going to check the disk usage right now.",
        "I plan to rewrite the installer script today.",
    ])
    out = extract(text)
    assert len(out) == 3
    assert out[0] == "I will back up the config file before editing it."


def test_record_turn_roundtrip(tmp_path):
    db = CommitmentsDB(tmp_path)
    try:
        added = record_turn(db, "s1", "Done. I will follow up with the results tomorrow.")
        assert added
        db.queue.join()
        items = db.open_items()
        assert len(items) == 1
        # A duplicate promise while still open is not re-added.
        record_turn(db, "s1", "I will follow up with the results tomorrow.")
        db.queue.join()
        assert db.count_open() == 1
        assert db.resolve("follow up") == 1
        assert db.open_items() == []
    finally:
        db.close()


def test_closure_reads_completion_and_drop_intents():
    assert closure("I already did the checksum verification") == ("resolved", "checksum verification")
    assert closure("I'm finished with the backup script") == ("resolved", "backup script")
    assert closure("we handled the config cleanup") == ("resolved", "config cleanup")
    assert closure("forget about the downloads cleanup") == ("retired", "downloads cleanup")
    assert closure("drop that") == ("retired", "that")
    assert closure("cancel the meeting prep") == ("retired", "meeting prep")


def test_closure_bare_phrases_only_when_short():
    assert closure("never mind") == ("retired", "")
    assert closure("forget it") == ("retired", "")
    assert closure("hmm never mind, I already sent the email myself") == ("resolved", "sent the email myself")
    # A long paragraph mentioning 'never mind' is not treated as a bare close.
    assert closure("About the report, never mind, I found better numbers in the quarterly "
                   "summary so let me paste those here for you to review together.") is None


def test_closure_ignores_unrelated_text():
    assert closure("What will the weather be like tomorrow?") is None
    assert closure("I will verify the checksums later") is None
    assert closure("") is None
    assert closure(None) is None


def test_close_roundtrip_with_skill(tmp_path):
    import asyncio
    from core.commitments_db import CommitmentsDB
    from skills.commitments_skill import CommitmentsSkill

    db = CommitmentsDB(tmp_path)
    skill = CommitmentsSkill(db)
    try:
        db.add("s1", "I will verify the checksums later.")
        db.queue.join()
        listed = asyncio.run(skill.execute("list_commitments", {}))
        assert listed.status.value == "success" and "checksums" in listed.message

        status, needle = closure("I already verified the checksums")
        closed = asyncio.run(skill.execute("resolve_commitment", {"match": needle, "status": status}))
        assert closed.status.value == "success" and "1 open commitment" in closed.message
        assert db.count_open() == 0

        again = asyncio.run(skill.execute("resolve_commitment", {"match": "checksums"}))
        assert again.status.value == "success" and "No open commitment" in again.message

        bad = asyncio.run(skill.execute("resolve_commitment", {"match": "x", "status": "nuked"}))
        assert bad.status.value == "error"
        assert asyncio.run(skill.execute("list_tasks", {})).status.value == "error"
    finally:
        db.close()


def test_oldest_open_for_bare_close(tmp_path):
    import sqlite3
    from contextlib import closing
    db = CommitmentsDB(tmp_path)
    try:
        db.add("s1", "I will verify the checksums later.")
        db.add("s1", "I will clean the downloads folder tonight.")
        db.queue.join()
        with closing(sqlite3.connect(db.path)) as con:
            with con:
                con.execute("UPDATE commitments SET ts = ts - 2*86400 WHERE text LIKE '%checksums%'")
        oldest = db.oldest_open()
        assert oldest and "checksums" in oldest["text"]
        assert db.resolve(oldest["text"], "retired") == 1
        assert db.count_open() == 1
        assert db.oldest_open()["text"].startswith("I will clean")
    finally:
        db.close()


def test_skill_lists_and_resolves(tmp_path):
    import asyncio
    from skills.commitments_skill import CommitmentsSkill
    db = CommitmentsDB(tmp_path)
    skill = CommitmentsSkill(db)
    try:
        assert asyncio.run(skill.execute("list_commitments", {})).status.value == "success"
        db.add("s1", "I will verify the checksums after the copy.")
        db.queue.join()
        res = asyncio.run(skill.execute("list_commitments", {}))
        assert res.status.value == "success" and len(res.data) == 1
        assert "checksums" in res.message
        res = asyncio.run(skill.execute("resolve_commitment", {"match": "checksums"}))
        assert res.status.value == "success" and "1 open commitment" in res.message
        assert db.count_open() == 0
        res = asyncio.run(skill.execute("list_commitments", {}))
        assert res.data == [] and "No open commitments" in res.message
    finally:
        db.close()


def test_skill_rejects_bad_arguments(tmp_path):
    import asyncio
    from skills.commitments_skill import CommitmentsSkill
    db = CommitmentsDB(tmp_path)
    skill = CommitmentsSkill(db)
    try:
        assert asyncio.run(skill.execute("resolve_commitment", {})).status.value == "error"
        assert asyncio.run(skill.execute("list_commitments", {"bogus": 1})).status.value == "error"
        assert asyncio.run(skill.execute("nope", {})).status.value == "error"
        # Nothing open -> informational success, not an error.
        res = asyncio.run(skill.execute("resolve_commitment", {"match": "x"}))
        assert res.status.value == "success" and "No open commitment" in res.message
    finally:
        db.close()


def test_format_open_mentions_resolve_tool():
    block = format_open([{"text": "I will do X", "stale": False}])
    assert "resolve_commitment" in block


def test_open_items_marks_stale(tmp_path):
    db = CommitmentsDB(tmp_path)
    try:
        db.add("s1", "I will clean the temp folder later.")
        db.queue.join()
        with closing(sqlite3.connect(db.path)) as con:
            with con:
                con.execute("UPDATE commitments SET ts = ts - 40*86400")
        assert db.open_items(max_age_days=14) == []
        assert db.count_open() == 0
    finally:
        db.close()


def test_format_open_is_traceable():
    items = [{"ts": time.time(), "text": "I will test the installer."}]
    block = format_open(items)
    assert "reference data only" in block
    assert "I will test the installer." in block
    assert format_open([]) == ""
