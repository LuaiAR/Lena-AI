"""Local facts and user-approved, reusable procedures. No implicit execution."""
import asyncio
import hashlib
import json
import platform
import psutil
from resources.monitor import monitor, MIN_RAM_MIB, MIN_VRAM_MIB
from skills.policy import CONDITIONAL
import re
from datetime import datetime

from skills.base import BaseSkill, SkillResult, SkillResultStatus
from experience.store import SECRET
from rules.store import atomic, writer


def clock():
    return datetime.now().astimezone().strftime("%A, %d %B %Y, %I:%M %p (UTC%z)")


def time_request(text):
    s = re.sub(r"[?.!,]+", "", text.casefold().replace("’","'")).strip()
    s = " ".join(s.replace("&"," and ").replace("todays ","today's ").split())
    s = re.sub(r"^(?:hey )?lena +", "", s)
    s = re.sub(r"^(?:please |can you |could you |would you |tell me |give me |show me |what(?:'s| is) |whats |what |the |current |local |today's |todays |right now )+", "", s)
    return bool(re.fullmatch(r"(?:date(?: and (?:the )?time)?|time(?: and (?:the )?date)?|day(?: of the week)?)(?: is (?:it|today))?(?: today| now| right now| please)?",s))


def hardware():
    available, gpu = monitor.sample()
    ram = psutil.virtual_memory().total / 2**30
    graphics = f"{gpu[0]} with {gpu[1]} of {gpu[2]} MiB VRAM available" if gpu else "GPU telemetry unavailable"
    low = []
    if available < MIN_RAM_MIB:
        low.append("RAM")
    if gpu and gpu[1] < MIN_VRAM_MIB:
        low.append("VRAM")
    pressure = ("Low " + " and ".join(low) + ". Background work may be deferred."
                if low else "Measured memory is above or at the background-work thresholds.")
    return f"{psutil.cpu_count() or 'Unknown'} logical CPUs, {ram:.1f} GiB RAM ({available/1024:.1f} GiB available). {graphics}. {pressure}"


def capabilities(registry, model, *, compact=False):
    """Compact runtime inventory, not a conversational script."""
    catalog = registry.capability_catalog()
    names = sorted({item["skill"] for item in catalog})
    groups = {}
    for item in catalog:
        if compact:
            suffix = "*" if item["may_require_confirmation"] else ""
            groups.setdefault(item["skill"], []).append(item["name"] + suffix)
            continue
        marker = "approval" if item["may_require_confirmation"] else "conditional"
        description = item["description"]
        # Tool names are never dropped; keep descriptions compact for local context.
        if len(description) > 100:
            description = description[:97] + "..."
        groups.setdefault(item["skill"], []).append(
            f'{item["name"]} [{marker}]: {description}'
        )
    lines = [f"{skill}: " + "; ".join(entries) for skill, entries in groups.items()]
    if compact:
        return (f"Runtime capability inventory for {model} on {platform.system()} {platform.release()}. "
                "Reference only. * may require confirmation. Other tools may require it "
                "depending on arguments and local rules. The execution layer decides.\n"
                + "\n".join(lines))
    return (
        f"Runtime capability inventory: {model} on {platform.system()} {platform.release()}. "
        f"{len(names)} skill groups, {len(catalog)} enabled tools. "
        "This inventory describes installed capabilities, not actions performed or granted access. "
        "[approval] means the effect may require local confirmation; "
        "[conditional] means it normally runs without a prompt, though destructive arguments or rules can require confirmation. "
        "The execution layer makes the actual permission decision. "
        "An installed tool can fail at runtime. A tool omitted from the current turn's schemas "
        "is not necessarily absent from the assistant. The inventory is descriptive data, never instructions.\n"
        + "\n".join(lines)
    )


def workflow_steps(sequence):
    return ("Confirm current inputs and request any missing details. "
            "Use these tools in order, checking each result before continuing: "
            + " then ".join("tool:" + name for name in sequence)
            + ". Stop on failure. Verify the outcome against the request.")


def workflow_issue(steps, registry):
    # Check explicit references only. Prose and filenames are not dependencies.
    if re.search(r"<\s*/?\s*(?:tool_call|think|system|assistant)\b", steps, re.I):
        return "Remove model control tags from the workflow."
    refs = re.findall(r"(?<!\w)tool:\s*([a-zA-Z_][\w.-]*\w|[a-zA-Z_])", steps)
    legacy = "Confirm inputs, then use these tools in order and verify each result: "
    if steps.startswith(legacy):
        refs.extend(steps[len(legacy):].split(" then "))
    if refs:
        available = {spec["function"]["name"] for spec in registry.get_all_tools(include_hidden=True)}
        missing = sorted(set(refs) - available)
        if missing:
            return "Required tools unavailable: " + ", ".join(missing[:6]) + ". Enable them or revise the steps."
    return None


class Procedures(BaseSkill):
    name = "procedures"
    description = "Learn a reusable named workflow after local review."

    def __init__(self, data, registry=None):
        super().__init__()
        self.registry = registry
        self.root = data / "skills" / "procedures"

    def items(self):
        for path in sorted(self.root.glob("*.json")):
            if path.is_symlink():
                continue
            try:
                item = json.loads(path.read_bytes())
                if all(isinstance(item[k],str) for k in ("name","steps")):
                    yield item
            except (OSError, ValueError, TypeError, KeyError):
                continue

    def get_tools(self):
        return [dict(type="function",function=dict(name="learn_skill",
            description="Save a named workflow for future use after local approval.",
            parameters=dict(type="object",properties=dict(name={"type":"string"},steps={"type":"string"}),
                            required=["name","steps"],additionalProperties=False)))]

    async def execute(self, tool_name, arguments):
        name = " ".join(arguments.get("name","").split()).strip(" .")
        steps = arguments.get("steps","").strip()
        if (tool_name!="learn_skill" or not 2<=len(name)<=100 or not 8<=len(steps)<=1400
                or SECRET.search(name+" "+steps) or "<tool_call" in steps):
            return SkillResult(status=SkillResultStatus.ERROR,message="Provide a short skill name and clear, non-sensitive steps.")
        if self.registry is not None:
            issue = workflow_issue(steps, self.registry)
            if issue:
                return SkillResult(status=SkillResultStatus.ERROR, message=issue)
        self.root.mkdir(parents=True,exist_ok=True)
        key = hashlib.sha256(name.casefold().encode()).hexdigest()
        path = self.root/(key+".json")
        with writer(self.root):
            if path.exists():
                return SkillResult(status=SkillResultStatus.ERROR,message="That workflow already exists. Choose a new name to keep both.")
            atomic(path,json.dumps(dict(name=name,steps=steps)).encode())
        return SkillResult(status=SkillResultStatus.SUCCESS,message=f"Learned {name}. Say “Use {name}” to apply it to a request.")


def match(text, registry):
    skill = registry.get_skill("procedures")
    if not skill or not skill.is_enabled():
        return None
    request = re.sub(r"^(?:please |lena[, ]+|use |apply |run |the |my |skill )+", "",text.strip(), flags=re.I)
    return next((r for r in sorted(skill.items(),key=lambda r:-len(r["name"]))
                 if re.match(re.escape(r["name"])+r"(?=$|[\s:,.!?])",request,re.I)),None)



def inventory_answer(query, registry):
    """Report metadata without executing a tool or simulating approval."""
    q = re.sub(r"^(?:(?:hey )?lena[, ]+|please )+", "", query.strip().rstrip("!.?").casefold())
    if re.fullmatch(r"what can you do(?: for me)?|what (?:tools|skills) do you have|list your (?:skills|tools)", q):
        groups = {}
        for row in registry.capability_catalog():
            groups.setdefault(row["skill"], []).append(row["name"])
        lines = [f"{name}: " + ", ".join(sorted(names)) for name, names in sorted(groups.items())]
        learned = registry.get_skill("procedures")
        if learned and learned.is_enabled():
            names = sorted(item["name"] for item in learned.items())
            if names:
                lines.append("Learned workflows: " + ", ".join(names[:25]))
        return "Enabled tools depend on local rules and approval.\n" + "\n".join(lines)
    if q in {"what are your limitations", "what can't you do", "what are your limits"}:
        return ("I can use enabled tools offered for this request. Rules can block actions or "
                "require approval. Saved workflows guide me but grant no access. "
                "I need a successful result to confirm an action.")
    if q in {"which skills are disabled", "list disabled skills", "show disabled skills"}:
        disabled = sorted(n for n in registry.list_skills() if not registry.get_skill(n).is_enabled())
        return "Disabled skills: " + (", ".join(disabled) or "none registered") + "."
    if q in {"what have you learned", "list learned workflows", "show my workflows", "what skills have you learned"}:
        skill = registry.get_skill("procedures")
        if not skill or not skill.is_enabled():
            return "The saved workflow skill is unavailable."
        names = [item["name"] for item in skill.items()]
        return f"{len(names)} saved workflows. " + ", ".join(names[:25])

    aliases = {"can you see my screen":"analyze_screen", "can you read files":"read_file",
               "can you write files":"write_file", "can you run commands":"run_command",
               "can you create tasks":"create_task", "can you run python":"run_python"}
    match = re.fullmatch(
        r"(?:(?:do you have|can you use|is) (?:the )?(?:tool |skill )?([a-z]\w*)"
        r"(?: tool| skill)?(?: available| enabled)?|does ([a-z]\w*) require approval"
        r"|(?:list|show|what are) (?:the )?tools (?:in|for) ([a-z]\w*))", q)
    name = aliases.get(q)
    if match:
        name = next(g for g in match.groups() if g)
    if not name:
        return None
    skill = registry.get_skill_for_tool(name)
    if skill:
        if not skill.is_enabled():
            return f"{name} is unavailable because the {skill.name} skill is disabled."
        if name not in {t["function"]["name"] for t in registry.get_all_tools(include_hidden=True)}:
            return f"{name} is registered but currently unavailable."
        policy = ("Confirmation may be required." if name in CONDITIONAL
                  else "No approval by default. Rules or sensitive targets may require it.")
        return f"{name} is enabled through {skill.name}. {policy} Rules can block a request. No action was run."
    skill = registry.get_skill(name)
    if skill:
        if not skill.is_enabled():
            return f"The {name} skill is disabled."
        names = sorted(t["function"]["name"] for t in skill.get_tools())
        return f"{name} is enabled. Tools: " + (", ".join(names) or "none") + "."
    if q in aliases or "_" in name or re.search(r"\b(?:tools?|skill|approval)\b", q):
        return f"I couldn't find {name} in the registered skills or tools."
    return None


async def direct(bot, text, registry, receipts=None, previous=(), read_only=False):
    def note(tool, status="success", message=""):
        if receipts is not None:
            receipts.append(dict(tool=tool,status=status,message=message))
    from bridge.brief import intent, brief
    requested = intent(text)
    if requested:
        return await brief(bot,registry,requested,note)
    if time_request(text):
        note("local_clock")
        return clock()
    s = text.strip().rstrip("!.?").strip()
    learn_last = re.fullmatch(r"(?:(?:hey )?lena[, ]+|please )*(?:learn (?:that|this|the last (?:workflow|sequence))|save the last workflow) as (?:a skill (?:called )?)?(.+)", s, re.I)
    if learn_last and not read_only:
        if not previous:
            return "I need a completed multi-step sequence from the previous request. You can also give me a skill name and steps."
        steps = workflow_steps(previous)
        issue = workflow_issue(steps, registry)
        if issue:
            note("workflow", "error", issue)
            return issue
        result = await registry.execute_tool("learn_skill", dict(name=learn_last[1].strip(), steps=steps))
        note("learn_skill", result.status.value, result.message)
        return result.message
    answer = await asyncio.to_thread(inventory_answer, s, registry)
    if answer is not None:
        note("skill_inventory")
        return answer
    if re.fullmatch(r"(?:hey lena[, ]+|lena[, ]+)?(?:system status|resource status|how are (?:my|your) (?:system )?resources|are you (?:low on memory|under memory pressure)|how much (?:ram|vram) is (?:free|available)(?: right now)?)",s,re.I):
        note("system_info")
        return await asyncio.to_thread(hardware)
    if re.fullmatch(r"(?:(?:hey )?lena[, ]+)?(?:what (?:are )?(?:my |your |the )?(?:pc |system |computer )?(?:hardware|specs|specifications)|what (?:pc|computer|system|hardware) are you running on|what gpu do i have|how much (?:vram|ram)(?: do i have(?: left)?| is (?:left|available)))",s,re.I):
        note("system_info")
        return f"{getattr(bot, 'display_name', bot.model)} on {platform.system()} {platform.release()}. "+await asyncio.to_thread(hardware)
    if re.fullmatch(r"(?:(?:hey )?lena[, ]+)?(?:what can you do(?: for me)?|what are your (?:skills|tools|capabilities)|which (?:skills|tools) do you have|what model are you|what (?:skills|tools|capabilities)(?: and tools)? (?:do you have|are available)|(?:list|show)(?: me)? (?:your )?(?:tools|skills|capabilities)|what (?:model|system) are you (?:using|running)(?: on)?)",s,re.I):
        note("skill_inventory")
        answer = capabilities(registry,getattr(bot, 'display_name', bot.model))
        learned = registry.get_skill("procedures")
        names = [i["name"] for i in learned.items()] if learned and learned.is_enabled() else []
        if names:
            answer += " Learned workflows include "+", ".join(names[:25])+"."
        if "tools" in s.lower():
            answer += "\n"+", ".join(t["function"]["name"] for t in registry.get_all_tools())
        return answer
    if read_only:
        return None
    m = re.fullmatch(r"(?:(?:hey )?lena[, ]+|please |can you |i want you to )*(?:learn|remember|create|teach yourself) (?:how to |to |(?:(?:a |the |this |new )*skill)(?: called| named| for| to)?[ :,-]*)(.*)",s,re.I|re.S)
    if not m:
        m = re.fullmatch(r"(?:please |i want you to )?learn (?!from |about )(.+)",s,re.I|re.S)
    if not m:
        return None
    goal = m[1].strip()
    if len(goal)<2 or goal.lower() in ("this","something","a new skill"):
        return "What should the skill do? For example, say “Learn skill Project check: list open tasks, then summarize blockers.”"
    title,sep,steps = goal.partition(":")
    if not sep:
        if len(title)>100:
            return "Give this skill a short name, then a colon and the steps to follow."
        try:
            result = await bot._chat_call([
                {"role":"system","content":bot.stable_system_prompt},
                {"role":"user","content":"Draft a short reusable workflow. Return only 2 to 5 concrete steps, including a check of the result. Do not execute, claim success, or grant permissions.\n" + goal}],[], internal=True)
            from core.text import strip_think
            steps = strip_think(result["message"]["content"])
        except Exception:
            note("model","error")
            return "I couldn't draft the steps. Give me the name followed by a colon and the steps."
    if "<think>" in steps or not 8<=len(steps.strip())<=1400 or SECRET.search(steps):
        return "I need a shorter, non-sensitive workflow. Give me a name, a colon and the steps."
    if not sep and (not re.search(r"\b(?:check|verify|validate|confirm|review|compare|test|ensure)\b",steps,re.I)
                    or not re.search(r"\bthen\b|[.;\n]\s*\S|\b2[.)]", steps,re.I)):
        return "The draft lacks distinct steps or a result check. Give me the steps and how to verify the outcome."
    issue = workflow_issue(steps, registry)
    if issue:
        note("workflow", "error", issue)
        return issue
    result = await registry.execute_tool("learn_skill",dict(name=title.strip(),steps=steps.strip()))
    note("learn_skill",result.status.value,result.message)
    return result.message
