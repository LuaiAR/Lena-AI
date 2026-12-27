"""Request routing and bounded recovery without model calls."""
import hashlib
import ntpath
import json
import re

CORE = {"recall", "remember", "list_directory", "read_file", "get_file_info", "get_system_info"}
HINT = ("Track requested outcomes, verify each result and report blockers. "
        "Create persistent tasks only when requested. Bookkeeping cannot verify an action. "
        "Respect approvals and never repeat successful changes. For plan-only requests take no actions.")
STOP = {"and", "for", "the", "from", "with", "into", "this", "that", "local", "please",
        "your", "you", "any", "can", "are", "use", "using", "all", "one", "what", "how"}


def words(text):
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.casefold())
            if len(w) > 2 and w not in STOP}


def plan_only(text):
    """Explicit dry runs never dispatch tools, even if the model emits a call."""
    return bool(re.search(
        r"\b(?:plan only|planning only|dry[ -]run|just give me a plan|"
        r"(?:do not|don't|don\u2019t) (?:execute|run anything|take action|make changes))\b",
        text, re.I))


def complex_request(text):
    if len(text) > 300 or re.search(r"\b(?:then|afterwards|set up|project|firstly|step by step)\b", text, re.I):
        return True
    verbs = re.findall(r"\b(?:create|make|move|rename|run|check|read|write|test|build|plan|install|"
                       r"verify|search|find|summarize|open|delete|copy|save|organize|import|update)\b", text, re.I)
    return len(verbs) >= 2



# Strong verb/object matches narrow the first model call only. Never dispatch
# directly from a pattern. Multi-step requests retain the broader skill set.
_INTENTS = (
    (r"(?:list|show|view|check) (?:my |all |pending |open )*tasks?", "list_tasks"),
    (r"(?:next task|what(?:'s| is) (?:my |the )?next task)", "next_task"),
    (r"(?:create|add|record) (?:a |another |new )*task", "create_task"),
    (r"(?:list|show|view) (?:my |all |saved )*(?:notes|memories)", "list_memories"),
    (r"(?:what do you remember|recall|search (?:my )?(?:notes|memories))", "recall"),
    (r"(?:list|show) (?:all |running )*processes|(?:what is |what's )?using (?:the most )?(?:ram|cpu)", "list_processes"),
    (r"(?:check|show|report) (?:my |the |system )*(?:ram|cpu|disk space|system info)", "get_system_info"),
    (r"(?:show|list) (?:me )?(?:the )?(?:files|folders|contents) (?:in|of|under)", "list_directory"),
    (r"(?:make|create) (?:a |new |the )*(?:folder|directory)", "create_directory"),
    (r"(?:read|display|show) (?:me )?(?:the )?(?:contents of (?:the )?)?file", "read_file"),
    (r"(?:what is |what's |show |check )(?:the )?(?:size of|file size|file info)", "get_file_info"),
    (r"(?:search (?:the )?(?:web|internet)|look up online)", "search_web"),
    (r"(?:search|query) (?:my |the )?knowledge(?: base)?", "search_knowledge"),
    (r"(?:take|capture) (?:a )?screenshot", "take_screenshot"),
    (r"(?:what(?:'s| is) on my screen|analy[sz]e (?:my |the )?screen)", "analyze_screen"),
)
_INTENTS = tuple((re.compile(r"^(?:" + pattern + r")\b", re.I), name) for pattern, name in _INTENTS)


def _scope_clause(text):
    return re.fullmatch(r"(?:work (?:only )?(?:in|inside) .+|use tools(?: and answer briefly)?|answer briefly)", text, re.I)


def read_pair(text):
    """Recognize only literal sibling files and an explicit missing-only fallback."""
    clauses = re.split(r"\.\s+", request_body(text))
    if len(clauses) < 2:
        return None
    folder = ""
    for prefix in clauses[:-2]:
        if re.fullmatch(r"use tools(?: and answer briefly)?|answer briefly", prefix, re.I):
            continue
        root = re.fullmatch(r'work (?:only )?(?:in|inside) ([a-z]:[\\/][^:*?"<>|;\r\n]+)', prefix, re.I)
        if folder or not root or ".." in re.split(r"[\\/]", root[1]):
            return None
        folder = root[1]
    filename = r'([\w-]+(?:\.[\w-]+)+)'
    first = re.fullmatch(r"read " + filename + r" first", clauses[-2], re.I)
    other = re.fullmatch(r"if (?:it is )?missing,? read " + filename + r"(?: instead)?\.?", clauses[-1], re.I)
    if not first or not other or first[1].casefold() == other[1].casefold():
        return None
    return tuple(ntpath.join(folder, m[1]) for m in (first, other))


def simple_action(text):
    """Narrow offered schemas for a single explicit action. Never execute or authorize."""
    body = request_body(text)
    clauses = re.split(r"\.\s+", body)
    # If both branches explicitly request the same primitive, one schema is sufficient.
    if len(clauses) >= 2:
        first, fallback = clauses[-2:]
        if (re.match(r"^(?:first )?try ", first, re.I)
                and re.match(r"^(?:on failure|if (?:missing|unsuccessful))[, ]+", fallback, re.I)
                and not re.search(r"[;\n?]|\b(?:and|then|also|before|after)\b", first + " " + fallback, re.I)
                and all(_scope_clause(c) for c in clauses[:-2])):
            for verb, name in ((r"renam(?:e|ing)|mov(?:e|ing)", "move_path"),
                               (r"edit(?:ing)?|replac(?:e|ing)", "edit_file")):
                if (re.match(rf"^(?:first )?try (?:{verb})\b", first, re.I)
                        and re.match(rf"^(?:on failure|if (?:missing|unsuccessful))[, ]+(?:{verb})\b", fallback, re.I)):
                    return name, "Try the first operation alone. Only use the fallback on the stated failure."
    # A list of literal words after a file destination can contain conjunctions.
    head, _, payload = clauses[-1].partition(": ")
    if not (re.match(r"append .+ lines? to ", head, re.I)
            and re.fullmatch(r"(?:first )?(?:the )?word \S+(?:,? (?:then |and )?(?:the )?word \S+)+", payload, re.I)):
        head = clauses[-1]
    if re.search(r"[;\n?]|\b(?:and|then|also|unless|if|after|before|or)\b", head, re.I):
        return None
    # Allow leading workspace or response constraints, but no other actions.
    if not all(_scope_clause(c) for c in clauses[:-1]):
        return None
    action = clauses[-1]
    if re.fullmatch(r"search (?:the )?(?:web|internet) for [\w '-]+\.?", action, re.I):
        return "search_web", "Use the exact query after 'for', without sentence punctuation. Report search failures honestly."
    if re.fullmatch(r"(?:create|add) (?:a |new )*task (?:named|titled|called) .+", action, re.I):
        return "create_task", "Use create_task once. Preserve the exact title, excluding sentence punctuation."
    if re.fullmatch(r'write exactly [\w.-]+ (?:to|in|into) "[^"]+"\.?', action, re.I):
        return "write_file", "Write the exact literal as content, without formatting or extra punctuation."
    if re.fullmatch(r'append .+ to .+\.\w{1,12}"?\.?(?:: .+)?', action, re.I):
        return "append_file", "Append only the requested text. For new lines use start_line=true. Never add spaces."
    if re.fullmatch(r"(?:list|show) (?:my |all )?tasks\.?", action, re.I):
        return "list_tasks", "Read the task store once before answering."
    if re.fullmatch(r'(?:rename|move) [^*?]+\.\w+"? (?:to|onto) .+', action, re.I):
        return "move_path", "Use source and destination. Only request overwrite if explicitly instructed."
    if re.fullmatch(r'replace .+ with .+ in .+\.\w+"?\.?', action, re.I):
        return "edit_file", "Replace the requested text only. Preserve the rest of the file."
    if re.fullmatch(r'edit .+\.\w+"? (?:by )?replac(?:e|ing) .+ with .+', action, re.I):
        return "edit_file", "Use old_text and new_text. Use replace_all=true for every occurrence."
    if re.fullmatch(r'(?:find|search) .+\bcontent search\.?', action, re.I):
        return "search_files", "Search inside the requested folder. Use mode=content and the symbol name as pattern."
    return None


def preserve_literals(request, name, args):
    """Preserve explicit title data and line boundaries before schema validation."""
    action = re.split(r"\.\s+", request_body(request))[-1]
    if name == "create_task" and isinstance(args.get("title"), str):
        title = re.split(r"\b(?:named|titled|called)\s+", action, maxsplit=1, flags=re.I)[-1]
        title = title.removesuffix(".")
        if len(title) > 1 and title[0] == title[-1] and title[0] in ("'", '"'):
            title = title[1:-1]
        # Only correct lost punctuation or symbols, never reinterpret different words.
        if re.findall(r"\w+", title) == re.findall(r"\w+", args["title"]):
            return dict(args, title=title)
    exact = re.fullmatch(r'write exactly ([\w.-]+) (?:to|in|into) "[^"]+"\.?', action, re.I)
    if name == "write_file" and exact and isinstance(args.get("content"), str):
        return dict(args, content=exact[1])
    literal = re.fullmatch(r'append (?:the )?word (\S+) to .+', action, re.I)
    if name == "append_file" and literal and isinstance(args.get("content"), str):
        if args["content"].strip() == literal[1]:
            return dict(args, content=literal[1], start_line=False)
    if name == "append_file" and re.match(
            r"append (?:exactly )?(?:a |one |two |three |\d+ )?(?:new )?lines? to ", action, re.I):
        return dict(args, start_line=True)
    return args


def request_body(text):
    """Remove greetings and courtesy, not the meaning of a question."""
    return re.sub(r"^(?:(?:hey\s+)?lena[,\s]+|please\s+)+",
                  "", text.strip(), flags=re.I)


def clarification(text):
    return bool(re.match(
        r"^(?:which|what|where|could you|can you|would you|please (?:provide|specify|clarify)|"
        r"i need (?:the|a|more))\b", text.strip(), re.I) and
        re.search(r"\b(?:path|file|folder|directory|destination|source|name|location|"
                  r"details|information|target|command|url|project|task|specify|clarify)\b", text, re.I)
        and ("?" in text or text.lower().startswith(("please ", "i need "))))


def route(registry, tools, request, complex_goal):
    """Advisory fallback when model-led selection is unavailable; never forces execution."""
    body = request_body(request)
    # "read file" and "check CPU" are single actions, even though the
    # existing complexity classifier can flag two verbs elsewhere.
    if not complex_goal and not re.search(r"\b(?:and|then|or|also)\b|[;\n]", body, re.I):
        matches = {name for pattern, name in _INTENTS if pattern.search(body)}
        first = [tool for tool in tools if tool["function"]["name"] in matches]
        if len(first) == 1:
            return first
    keys = words(request)
    chosen = set()
    for tool in tools:
        spec = tool["function"]
        skill = registry.get_skill_for_tool(spec["name"])
        if not skill:
            continue
        terms = " ".join((skill.name, skill.description, *getattr(skill, "triggers", ()),
                          spec["name"], spec.get("description", "")))
        if keys & words(terms) or (complex_goal and skill.name == "tasks"):
            chosen.add(skill.name)
    selected = [tool for tool in tools if tool["function"]["name"] in CORE or
                getattr(registry.get_skill_for_tool(tool["function"]["name"]), "name", None) in chosen]
    return selected or tools


# Keep the common tool prefix stable even when the topical suffix changes.
KEYWORD_CORE = CORE | {"write_file", "edit_file", "run_shell", "search_files", "web_search", "search_web"}


def keyword_tools(registry, tools, request, complex_goal):
    selected = route(registry, tools, request, complex_goal)
    common = [t for t in tools if t["function"]["name"] in KEYWORD_CORE]
    extra = [t for t in selected if t["function"]["name"] not in KEYWORD_CORE]
    return (common + extra)[:25]


def terminal(message):
    return "protected path refused" in message.casefold() or message.casefold().startswith(("blocked by rule", "local approval was not granted",
                                         "approval denied", "cancelled", "canceled", "protected path refused"))


class Recovery:
    """Bound non-test failures across intervening successes within one request."""
    def __init__(self):
        self.failed = {}
        self.attempts = 0

    def exhausted(self, name, args):
        key = hashlib.sha256(json.dumps([name, args], sort_keys=True).encode()).digest()
        self.attempts = self.failed[key] = self.failed.get(key, 0) + 1
        return self.attempts >= 3


def checkpoint(receipts, skipped):
    # Never promote arbitrary model-supplied names, arguments or tool output.
    successes = [i for i, item in enumerate(receipts, 1) if item["status"] == "success"]
    return (f"Recovery: successful call numbers {successes[-6:]}, "
            f"failed call {len(receipts)}, skipped {skipped} later calls in that batch. "
            "Check for partial effects. Do not repeat successful changes. Correct the failed "
            "step or use an in-scope alternative, then reconsider skipped steps in order. "
            "Verify before closing tasks. If unresolved, report partial progress and the blocker. "
            "No additional permission is granted.")


READS = {"search_files", "read_file", "get_file_info", "list_directory"}
FILE_ACTIONS = READS | {"edit_file", "append_file", "write_file", "write_code_file", "create_directory",
                        "move_path", "delete_path", "move_matching_files"}


def explicit_read(text):
    """A read request supplies a scope hint, never a replacement argument."""
    match = re.fullmatch(
        r'(?:(?:can|could|would|will) you )?(read|list) (?:the )?(?:file |folder |directory )?'
        r'(?:"([^"\r\n]+)"|([^\r\n";]+?))[.!?]?', request_body(text), re.I)
    if match and not re.search(r"\b(?:then|and)\b", match[3] or "", re.I):
        return ("read_file" if match[1].lower() == "read" else "list_directory", match[2] or match[3])
    return None


def diagnose(name, message):
    """Static classifications only. Never interpret an error as a command."""
    if name == "open_app_or_url" and message.startswith("Application not found"):
        return "Look up the app by its short name using resolve:Name, then use the returned executable."
    if name in {"run_shell", "run_command", "run_python"}:
        if message.startswith("Execution timed out"):
            return ("Check partial outputs first. Resume only unfinished work. Use a larger timeout "
                    "or a named process and verify its exit status.")
        if message.startswith("Exit code"):
            return ("Inspect stderr and stdout. Verify the executable with open_app_or_url target "
                    "resolve:Name and check input paths before retrying.")
    if name not in FILE_ACTIONS or terminal(message):
        return None
    text = message.casefold()
    if text.startswith(("file not found:", "path does not exist:", "path not found:",
                        "source not found:", "source directory not found:")):
        return ("Path not found. Recover without asking the user: list the parent directory with "
                "list_directory or search for a similar name with search_files, then retry once. "
                "Never ask the user to verify a path you can check yourself.")
    if text.startswith("not a directory:"):
        return ("That target isn't a directory. List its parent with list_directory to find the "
                "right folder, then retry once.")
    if text.startswith("not a file:"):
        return ("That target isn't a regular file. Search for a similar name with search_files "
                "or list its directory, then retry once.")
    if text.startswith(("file contents did not match after writing", "move could not be verified")):
        return "The change may have partially succeeded. Check the destination before retrying."
    if text.startswith("directory not empty"):
        return "The directory contains items. I left them in place."
    if text.startswith("cannot read file: "):
        text = text[len("cannot read file: "):]
    if text.startswith(("[winerror 5]", "[errno 13]", "permission denied", "access is denied")):
        return "Access was denied. Check the target's permissions."
    if text.startswith(("[winerror 32]", "[winerror 33]")):
        return "Windows reported a sharing or lock conflict. Close any app holding the file and try again."
    if text.startswith(("[winerror 112]", "[errno 28]")):
        return "The destination ran out of space. Check free space and any partial output."
    return None
