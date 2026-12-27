"""100 offline-safe live scenarios, including 61 parameterized edge cases."""
import json
from pathlib import Path


def scenarios():
    here = Path(__file__).parent
    cases = []
    for file in ("live_cases/tool_shapes.json", "live_cases/capability.json", "cases/tools_30.json"):
        cases.extend(c for c in json.loads((here / file).read_bytes()) if c["group"] != "web")

    def add(tool, ask, check):
        cases.append(dict(group="variants", ask=ask, tool=tool, check=check, destructive=False))

    for title in ("Book the 9am train", "Call Sam", "Pay rent", "Buy bread", "Review Q4",
                  "Maya’s birthday", "File taxes", "Fix CI", "Check backup", "Pack bags",
                  "Renew ID", "Order café supplies", "Test audio 🎧", "Send résumé", "Read chapter 7"):
        add("create_task", f'Create a task named "{title}".', "task:" + title)
    for folder in ("Meeting notes", "R&D", "Drafts", "Tax 2026", "art-assets", "New York",
                   "Résumé", "Q1", "reports_final", "Project 04", "sprint.3", "Travel (UK)"):
        add("create_directory", f'Make a folder called "{folder}".', "dir:" + folder)
    for file, word in (("a.txt", "copper"), ("daily log.txt", "ready"), ("draft.md", "first"),
                       ("recipe.txt", "café"), ("greetings.txt", "hello"), ("name.txt", "Zoë"),
                       ("status.txt", "OK"), ("count.txt", "42"), ("version.txt", "v2.1"),
                       ("notes 03.txt", "north"), ("todo.md", "ship"), ("message.txt", "thanks")):
        add("write_file", f'Write exactly {word} to "{file}".', file + ":" + word)
    for file, value in (("old.txt","old"), ("hint.txt","JUNIPER"), ("tags.txt","red red"),
                        ("calc.py","return 3"), ("note.txt","blue")):
        add("read_file", f"Read {file} aloud.", "result:" + value)
        add("get_file_info", f"How big is {file}?", "result:" + file)
    for word in ("orange", "west", "Monday", "APR", "delta", "sand"):
        add("append_file", f"Append the word {word} to old.txt.", "old.txt:old" + word)
        add("edit_file", f"Replace blue with {word} in note.txt.", "note.txt:" + word)
    return cases
