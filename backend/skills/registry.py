import asyncio
from . import engine
from copy import deepcopy
from pathlib import Path
from core.config import settings
from rules.store import Store
from .protection import sensitive, credential
from .approval import approve, receipt
from . import policy
from typing import Dict, List, Any, Optional
from .base import BaseSkill, SkillResult, SkillResultStatus
from loguru import logger



def _wire_schema(tool, custom=False):
    def compact(schema):
        result = {}
        for key, value in schema.items():
            if key in ("default", "description") or (key == "required" and not value):
                continue
            if key == "properties":
                value = {k: compact(v) for k, v in value.items()}
            elif isinstance(value, dict):
                value = compact(value)
            result[key] = value
        return result

    spec = tool["function"]
    # Names carry the ordinary verb/object. Retain disambiguation for similar actions.
    hints = {
        "run_python": "Supply path or code.",
        "create_task": "Omit parent_id and depends_on unless using IDs from list_tasks.",
        "recall": "Search saved notes.",
        "search_knowledge": "Search documents.",
        "move_matching_files": "Move files matching a glob.",
    }
    result = {"name": spec["name"]}
    if settings.SCHEDULER_ENABLED:
        hints["schedule_task"] = "ISO when or every e.g. 30m."
    hint = hints.get(spec["name"])
    if spec["name"] in {"read_addon","list_addons","install_addon","open_addon","select_local_model","list_local_models","enable_addon","disable_addon"}:
        hint = spec.get("description","")
    if custom:
        hint = spec.get("description", "").replace("Use with caution.", "").strip()[:140]
    if hint:
        result["description"] = hint
    if "parameters" in spec:
        result["parameters"] = compact(spec["parameters"])
    # Keep the complete local validation contract. Qwen consumes properties
    # directly, so omit redundant object annotations only in opt-in sessions.
    if (settings.MCP_ENABLED or settings.SCHEDULER_ENABLED) and not custom:
        params = result.get("parameters", {})
        if "properties" in params:
            params.pop("type", None)
        params.pop("additionalProperties", None)
    return {"type": "function", "function": result}


def _matches(value, schema):
    """Validate the simple JSON types used by the built-in tool schemas."""
    kinds = {"string": (str,), "array": (list,), "object": (dict,),
             "boolean": (bool,), "integer": (int,), "number": (int, float)}
    kind = schema.get("type")
    if isinstance(kind, str) and kind in kinds and type(value) not in kinds[kind]:
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if kind == "object":
        props = schema.get("properties", {})
        if any(k not in value for k in schema.get("required", [])):
            return False
        if schema.get("additionalProperties") is False and value.keys() - props.keys():
            return False
        return all(_matches(v, props[k]) for k, v in value.items() if k in props)
    if kind == "array" and isinstance(schema.get("items"), dict):
        return all(_matches(item, schema["items"]) for item in value)
    return True


def _argument_error(skill, name, args):
    if name in {"run_shell", "run_command", "run_python"} and type(skill).__module__ in ("skills.system", "skills.coding"):
        return ""
    spec = next((item["function"] for item in skill.get_tools()
                 if item["function"]["name"] == name), {})
    schema = spec.get("parameters") or {}
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            return f"Missing required argument: {key}. Ask the user if unknown."
    for key, value in args.items():
        if key in props and not _matches(value, props[key]):
            return f"Invalid argument: {key}. Check the declared type or allowed values."
        if key not in props and schema.get("additionalProperties") is False:
            return "Unexpected argument. Use only declared fields."
    return ""


class SkillRegistry:
    """Central registry for all skills and their tools."""

    def __init__(self, rules=None):
        self.rules = rules if rules is not None else Store(settings.DATA_DIR, settings.BASE_DIR.name)
        self._skills: Dict[str, BaseSkill] = {}
        self._tool_to_skill: Dict[str, str] = {}  # tool_name -> skill_name

    def register(self, skill: BaseSkill) -> None:
        self._register(skill)

    def _register(self, skill, before_commit=None):
        former = self._skills.get(skill.name)
        cls = type(skill)
        if former is not None and type(former) is not cls:
            previous = type(former)
            if not (cls.__module__.startswith("skills.custom.") and
                    cls.__module__ == previous.__module__ and cls.__qualname__ == previous.__qualname__):
                logger.warning(f"Skipped conflicting skill name {skill.name}")
                return False
        names = [tool["function"]["name"] for tool in skill.get_tools()]
        if len(set(names)) != len(names):
            logger.warning("Duplicate tool in skill")
            return False
        for name in names:
            if self._tool_to_skill.get(name, skill.name) != skill.name:
                logger.warning(f"Skipped {skill.name} because tool {name} already has an owner")
                return False
        if before_commit:
            before_commit()
        self._skills[skill.name] = skill
        self._tool_to_skill = {name: owner for name, owner in self._tool_to_skill.items()
                               if owner != skill.name}
        self._tool_to_skill.update(dict.fromkeys(names, skill.name))
        logger.info(f"Skill registered: {skill.name} ({len(names)} tools)")
        return True

    def get_skill(self, name: str) -> Optional[BaseSkill]:
        return self._skills.get(name)

    def get_all_tools(self, include_hidden=False) -> List[Dict[str, Any]]:
        """Stable wire schemas. Keep the original schemas for validation and inventory."""
        tools = []
        for _, skill in sorted(self._skills.items()):
            if not skill.is_enabled():
                continue
            for tool in sorted(skill.get_tools(), key=lambda t: t["function"]["name"]):
                deferred = skill.name in {"addons","self_maintain", "rules", "experience"} or tool["function"]["name"] == "write_code_file"
                if (tool.get("x-hidden") or deferred) and not include_hidden:
                    continue
                tools.append(_wire_schema(tool, isinstance(skill, engine.ReviewedSkill)))
        return tools

    def capability_catalog(self) -> List[Dict[str, Any]]:
        """Read-only inventory of enabled tools, independent of turn routing.

        Approval is the default policy, not a grant: execution still checks
        arguments, sensitive paths, local rules and actual approval.
        """
        catalog = []
        enabled = (skill for skill in self._skills.values() if skill.is_enabled())
        for skill, tool in ((s, t) for s in enabled for t in s.get_tools()):
            spec = tool["function"]
            name = spec["name"]
            approval = name in policy.CONDITIONAL or (
                type(skill).__module__ == "skills.self_maintain" and name in engine.REVIEW
            )
            catalog.append({
                "name": name,
                "skill": skill.name,
                "description": " ".join(str(spec.get("description", "")).split()),
                "may_require_confirmation": bool(approval),
            })
        return sorted(catalog, key=lambda item: (item["skill"], item["name"]))

    def get_skill_for_tool(self, tool_name: str) -> Optional[BaseSkill]:
        skill_name = self._tool_to_skill.get(tool_name)
        if skill_name:
            return self._skills.get(skill_name)
        return None

    async def execute_tool(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        from agent.background import scheduled, reviewing, MAX_CALLS
        run = scheduled.get()
        if run:
            if run.calls >= MAX_CALLS:
                return SkillResult(status=SkillResultStatus.ERROR, message="Scheduled tool limit reached.")
            run.calls += 1
        skill = self.get_skill_for_tool(tool_name)
        if not skill:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Unknown tool: {tool_name}",
            )
        if not skill.is_enabled():
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Skill '{skill.name}' is disabled",
            )
        try:
            receipt.set(None)
            if not isinstance(arguments, dict):
                return SkillResult(status=SkillResultStatus.ERROR, message="Invalid tool arguments.")
            arguments = deepcopy(arguments)
            if run and tool_name in policy.SHELL - {"start_process"}:
                import time
                remaining = max(0.1, run.deadline - time.monotonic())
                arguments["timeout"] = min(remaining, float(arguments.get("timeout", 60)))
            sensitive_read = credential_read = False
            if type(skill).__module__ == "skills.files":
                from .files import resolve_user_path
                for key in ("root", "path", "source", "destination", "source_dir", "destination_dir"):
                    if key in arguments:
                        if not isinstance(arguments[key], str) or not arguments[key].strip():
                            return SkillResult(status=SkillResultStatus.ERROR, message="Empty path rejected.")
                        resolved = resolve_user_path(arguments[key])
                        if tool_name in ("read_file", "edit_file", "append_file", "get_file_info", "list_directory"):
                            credential_read |= credential(arguments[key]) or credential(resolved)
                            sensitive_read |= sensitive(arguments[key]) or sensitive(resolved)
                        arguments[key] = str(resolved)
                if "recursive" in arguments and type(arguments["recursive"]) is not bool:
                    return SkillResult(status=SkillResultStatus.ERROR, message="Invalid recursive flag.")
            if type(skill).__module__ == "skills.knowledge_skill" and tool_name == "import_knowledge":
                path = arguments.get("path")
                if not isinstance(path, str) or not path.strip():
                    return SkillResult(status=SkillResultStatus.ERROR, message="Empty path rejected.")
                arguments["path"] = str(Path(path).expanduser().absolute())
            review = arguments
            if type(skill).__module__ == "skills.addons" and "id" in arguments:
                review = await asyncio.to_thread(skill.details, tool_name, arguments)
            custom = type(skill).__module__ == "skills.self_maintain" and tool_name in engine.REVIEW
            if custom:
                path, source = skill.review_skill(tool_name, arguments)
                review, source = engine.prepare(tool_name, arguments, path, source)

            context = deepcopy(review)
            if type(skill).__module__ == "skills.coding" and context.get("path"):
                context["path"] = str(Path(context["path"]).expanduser().resolve())
            if type(skill).__module__ == "skills.self_maintain" and context.get("relative_path"):
                from .self_maintain import BACKEND_DIR
                relative = context["relative_path"].strip().replace("\\", "/")
                if relative.lower().startswith("backend/"):
                    relative = relative[8:]
                context["path"] = str((BACKEND_DIR / relative).resolve())

            pre = self.rules.check("pre", skill.name, tool_name, context)
            action = pre["action"] if pre else None
            notice = (pre["message"] or pre["name"]) if pre else ""
            if action == "block":
                self.rules.audit(tool_name, context, pre, "blocked")
                return SkillResult(status=SkillResultStatus.ERROR, message=f"Blocked by rule: {notice}")
            error = _argument_error(skill, tool_name, arguments)
            if error:
                self.rules.audit(tool_name, context, pre, "error")
                return SkillResult(status=SkillResultStatus.ERROR, message=error)
            paths = {k: v for k, v in context.items() if k in {"path","source","destination","source_dir","destination_dir"}}
            def classify():
                details = dict(paths, credential=credential_read)
                if tool_name == "kill_process":
                    from .processes import owned
                    details["owned"] = owned(arguments["pid"])
                if tool_name == "edit_file" and paths.get("path") and not credential_read:
                    p = Path(paths["path"])
                    if p.is_file():
                        old = arguments["old_text"].replace("\r\n", "\n")
                        text = p.read_text(encoding="utf-8")
                        if old and (text.count(old) == 1 or arguments.get("replace_all")):
                            new = arguments["new_text"].replace("\r\n", "\n")
                            details["new_size"] = len(text.replace(old, new).encode("utf-8"))
                        else:
                            details["new_size"] = p.stat().st_size
                if tool_name in policy.MOVES:
                    from .files import move_pairs
                    paths["targets"] = [str(dst) for _, dst in move_pairs(tool_name, arguments)]
                    details.update(paths)
                if tool_name in policy.SHELL:
                    details["patterns"] = policy.extensions()
                    if tool_name == "run_python" and paths.get("path") and Path(paths["path"]).is_file():
                        details["source"] = Path(paths["path"]).read_text(encoding="utf-8", errors="replace")
                if skill.name == "mcp" and tool_name == "use_mcp":
                    return skill.decision(arguments)
                return policy.decide(skill, tool_name, arguments, details)
            try:
                decision = await asyncio.to_thread(classify)
            except ValueError as exc:
                self.rules.audit(tool_name, context, pre, "error")
                return SkillResult(status=SkillResultStatus.ERROR, message=str(exc))
            if tool_name in policy.MOVES and decision.action == "allow":
                arguments["overwrite"] = False
            owner_reason = policy.owner_reason(tool_name, arguments)
            if owner_reason:
                decision = policy.Decision("confirm", owner_reason)
            if action == "require_approval":
                decision = policy.Decision("confirm", notice or "Required by rule")
            if reviewing.get() is not None:
                decision = policy.Decision("confirm", "Scheduled request. " + decision.reason)
            dialog = custom or decision.action == "confirm"
            if dialog and run:
                self.rules.audit(tool_name, context, pre, "pending", default="require_approval")
                run.defer(self, tool_name, arguments)
                return SkillResult(status=SkillResultStatus.NEEDS_CONFIRMATION,
                                   message="Pending HUD approval. Not executed. Continue independent work.")
            warning = notice if action == "warn" else ""
            if sensitive_read:
                note = "Sensitive path accessed"
                warning = f"{warning} | {note}" if warning else note
            if custom and review["warnings"]:
                warning = " | ".join(review["warnings"] + ([warning] if warning else []))
            if dialog:
                options = dict(warning=warning, decision=decision, paths=paths)
                if not await approve(skill, tool_name, review, **options):
                    self.rules.audit(tool_name, context, pre, "denied", default="require_approval")
                    return SkillResult(status=SkillResultStatus.ERROR,
                                       message="Local approval was not granted. Action cancelled.")
            if run or reviewing.get() is not None:
                from agent.missions import paused
                if await asyncio.to_thread(paused):
                    return SkillResult(status=SkillResultStatus.ERROR, message="Paused by owner.")
            try:
                if custom:
                    result = await engine.activate(tool_name, path, source, review, self)
                else:
                    result = await skill.execute(tool_name, arguments)
            except Exception:
                await asyncio.to_thread(engine.track, self.rules.root.parent, skill.name, False)
                self.rules.audit(tool_name, context, pre, "error", default="require_approval" if dialog else "allow")
                raise
            await asyncio.to_thread(engine.track, self.rules.root.parent, skill.name, result.status == SkillResultStatus.SUCCESS)
            self.rules.audit(tool_name, context, pre, result.status.value,
                             default="require_approval" if dialog else "allow")
            post = self.rules.check("post", skill.name, tool_name, context, result)
            if warning and not dialog:
                result.message += f"\nWarning: {warning}"
            if post:
                if post["action"] != "allow":
                    note = post["message"] or post["name"]
                    result.message += f"\nRule flag: {note}"
                self.rules.audit(tool_name, context, post, result.status.value, "post")
            return result
        except Exception as e:
            if type(skill).__module__ == "skills.experience_skill":
                logger.error("Experience operation failed")
                return SkillResult(status=SkillResultStatus.ERROR, message="Experience operation failed.")
            if type(skill).__module__ == "skills.tasks_skill":
                logger.error("Task bookkeeping failed")
                return SkillResult(status=SkillResultStatus.ERROR, message="Task bookkeeping failed.")
            logger.exception(f"Error executing tool {tool_name}")
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Execution error: {str(e)}",
            )

    def list_skills(self) -> List[str]:
        return list(self._skills.keys())


# Global registry instance
skill_registry = SkillRegistry()
