"""Pure matching. The caller retains all built-in policy checks."""
import json
import re
from datetime import datetime
from fnmatch import fnmatchcase

RANK = {"allow": 0, "warn": 1, "require_approval": 2, "block": 3}
FIELDS = set("id version name description scope priority phase match action message enabled status created_at source".split())
PATHS = ("path", "relative_path", "source", "destination", "source_dir", "destination_dir")


def validate(rule):
    if not isinstance(rule, dict) or set(rule) != FIELDS:
        raise ValueError("Invalid rule fields")
    for key in FIELDS - {"match", "priority", "version", "enabled"}:
        if not isinstance(rule[key], str) or (not rule[key].strip() and key not in ("description", "message")):
            raise ValueError(f"Invalid rule field {key}")
    if (type(rule["priority"]) is not int or type(rule["version"]) is not int or rule["version"] < 1
            or type(rule["enabled"]) is not bool or rule["phase"] not in ("pre", "post")
            or rule["status"] not in ("active", "pending") or rule["action"] not in RANK
            or not re.fullmatch(r"global|project:[^/\\:]+", rule["scope"])):
        raise ValueError("Invalid rule settings")
    created = datetime.fromisoformat(rule["created_at"])
    m = rule["match"]
    if not isinstance(m, dict) or set(m) - {"tools", "path", "skill", "regex"}:
        raise ValueError("Invalid match conditions")
    tools = m.get("tools")
    if not isinstance(tools, list) or not tools or not all(isinstance(x, str) and x for x in tools):
        raise ValueError("Provide match.tools as a nonempty array of tool names or globs")
    for key in ("path", "skill"):
        if key in m and (not isinstance(m[key], str) or not m[key]):
            raise ValueError(f"Invalid match.{key}")
    regex = m.get("regex", {})
    if not isinstance(regex, dict):
        raise ValueError("match.regex maps argument names to patterns")
    for key, pattern in regex.items():
        if not key or not isinstance(pattern, str):
            raise ValueError("Invalid regex")
        try:
            re.compile(pattern)
        except (re.error, OverflowError) as exc:
            raise ValueError("Invalid rule regex") from exc
    return created.timestamp()


def normalized(path):
    return path.replace("\\", "/").casefold()


def compile_rules(rows, on_conflict=None):
    seen, accepted, conflicts = {}, [], {}
    if not isinstance(rows, list):
        raise ValueError("Invalid rule list")
    for rule in sorted(rows, key=validate):
        if rule["id"] in seen:
            raise ValueError("Duplicate rule ID")
        seen[rule["id"]] = rule
        if not rule["enabled"] or rule["status"] != "active":
            continue
        match = dict(rule["match"])
        match["tools"] = sorted(set(match["tools"]))
        match["path"] = normalized(match.get("path", ""))
        match.setdefault("regex", {})
        key = (rule["phase"], rule["priority"], json.dumps(match, sort_keys=True))
        for old in conflicts.get(key, []):
            if old["action"] != rule["action"] and (old["scope"] == rule["scope"] or
                                                    "global" in (old["scope"], rule["scope"])):
                reason = f"Rule {rule['id']} conflicts with earlier rule {old['id']} at equal priority"
                if on_conflict is None:
                    raise ValueError(reason)
                on_conflict(rule, reason)
                break
        else:
            conflicts.setdefault(key, []).append(rule)
            accepted.append(rule)
    return sorted(accepted, key=lambda x: (x["priority"], RANK[x["action"]]), reverse=True)


def decide(active, phase, project, skill, tool, args, result=None):
    for rule in active:
        if rule["phase"] != phase or rule["scope"] not in ("global", f"project:{project}"):
            continue
        m = rule["match"]
        if m.get("skill", skill) != skill or not any(fnmatchcase(tool, g) for g in m["tools"]):
            continue
        if "path" in m and not any(isinstance(args.get(k), str) and
                                   fnmatchcase(normalized(args[k]), normalized(m["path"])) for k in PATHS):
            continue
        def value(key):
            if result is not None and key in ("result.status", "result.message"):
                return result.status.value if key == "result.status" else result.message
            return args.get(key)
        if all(value(k) is not None and re.search(pattern, str(value(k))) for k, pattern in m.get("regex", {}).items()):
            return rule
    return None
