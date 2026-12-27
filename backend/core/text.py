"""Keep reasoning separate from visible text and executable tool requests."""

import json
import math
import re

_THINK = re.compile(r"<(/?)think\s*>", re.IGNORECASE)


def strip_think(text: str) -> str:
    if not text:
        return ""
    visible = []
    depth = start = 0
    for tag in _THINK.finditer(text):
        if tag[1]:
            if not depth:
                # Some templates supply the opening tag in the prompt.
                visible.clear()
            depth = max(0, depth - 1)
        else:
            if not depth:
                visible.append(text[start : tag.start()])
            depth += 1
        start = tag.end()
    if not depth:
        visible.append(text[start:])
    return "".join(visible).strip()


def fallback_function(body: str) -> dict:
    """Parse one complete JSON or Qwen function body, rejecting partial matches."""
    if body.startswith("{"):
        return json.loads(body)
    match = re.fullmatch(r"<function=([\w.-]+)>\s*(.*?)\s*</function>", body, re.DOTALL)
    if not match:
        raise ValueError("Invalid tool function")
    name, params = match.groups()
    args = {}
    pos = 0
    while pos < len(params):
        field = _PARAM.match(params, pos)
        if not field or field[1] in args or "<parameter=" in field[2]:
            raise ValueError("Invalid tool parameter")
        args[field[1]] = field[2].removeprefix("\n").removesuffix("\n")
        pos = field.end()
    return {"name": name, "arguments": args}


_PARAM = re.compile(r"<parameter=([\w.-]+)>(.*?)</parameter>\s*", re.DOTALL)


def _coerce(schema, value):
    kind = schema.get("type")
    if isinstance(value, str):
        raw = value.strip()
        try:
            if kind == "integer" and re.fullmatch(r"[+-]?[0-9]+", raw):
                return int(raw)
            if kind == "number":
                number = float(raw)
                if math.isfinite(number):
                    return number
            if kind == "boolean" and raw.lower() in ("true", "false"):
                return raw.lower() == "true"
            if kind in ("array", "object"):
                parsed = json.loads(raw)
                if isinstance(parsed, list if kind == "array" else dict):
                    value = parsed
        except (ValueError, RecursionError):
            return value
    if (
        kind == "array"
        and isinstance(value, list)
        and isinstance(schema.get("items"), dict)
    ):
        return [_coerce(schema["items"], item) for item in value]
    if kind == "object" and isinstance(value, dict):
        return coerce_arguments(schema, value)
    return value


def coerce_arguments(schema, args):
    props = schema.get("properties", {})
    return {key: _coerce(props.get(key, {}), value) for key, value in args.items()}


def validate_arguments(schema, args):
    """Return human-readable schema violations for coerced arguments.

    Catches calls that parse and coerce fine but would still run with wrong
    or missing values: absent required fields, enum violations, numeric
    bounds. Top level only; nested shapes stay with the coercion lane.
    """
    problems = []
    props = schema.get("properties") or {}
    for field in schema.get("required") or []:
        if field not in args or args[field] is None:
            problems.append(f"missing required field '{field}'")
    for key, value in args.items():
        spec = props.get(key)
        if not isinstance(spec, dict):
            continue
        allowed = spec.get("enum")
        if isinstance(allowed, list) and allowed and value not in allowed:
            problems.append(f"'{key}' must be one of: {', '.join(map(repr, allowed))}")
        for bound, word in (("minimum", "at least"), ("maximum", "at most")):
            limit = spec.get(bound)
            if (isinstance(limit, (int, float)) and not isinstance(limit, bool)
                    and isinstance(value, (int, float)) and not isinstance(value, bool)):
                if (bound == "minimum" and value < limit) or (bound == "maximum" and value > limit):
                    problems.append(f"'{key}' must be {word} {limit}")
    return problems
