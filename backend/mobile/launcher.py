"""Exact, foreground-only launch requests. No arbitrary packages or deep links."""
import re

ALIASES = {
    "xapp": "X", "x-app": "X", "x": "X", "twitter": "X", "x twitter": "X", "تويتر": "X", "إكس": "X", "اكس": "X",
    "instagram": "Instagram", "facebook": "Facebook", "youtube": "YouTube",
    "you tube": "YouTube", "tik tok": "TikTok", "tiktok": "TikTok",
    "whatsapp": "WhatsApp", "whats app": "WhatsApp", "telegram": "Telegram",
    "gmail": "Gmail",
}


def app_request(text):
    """Only allow exact user-provided app names and search text."""
    words = " ".join(text.strip().rstrip(".,!?،؟").split())
    prefix = r"(?:(?:hey |hi )?lena[,،]? )?(?:(?:can|could|would) you )?(?:please )?"
    settings = re.fullmatch(prefix + r"(?:open|show) (?:the )?(?:app )?(?:settings|permissions) for (.+)", words, re.I)
    search = re.fullmatch(prefix + r"search (?:in )?(.{1,80}?) for (.{1,200})", words, re.I)
    if not (settings or search):
        return launch_request(text)
    name = (settings or search)[1]
    candidate = launch_request("Open " + name + " app")
    if not candidate:
        return None
    if search:
        return dict(candidate, mode="search", query=search[2])
    return dict(candidate, mode="settings")


def launch_request(text):
    words = " ".join(text.strip().rstrip(".,!?،؟").split())
    match = re.fullmatch(
        r"(?:(?:hey |hi )?lena[,،]? |(?:يا )?لينا[,،]? )?"
        r"(?:(?:can|could|would) you )?(?:please )?"
        r"(?:open|launch|start|افتح|افتحي) (?:up )?(?:تطبيق |(?:the )?app named )?"
        r"(.+?)(?: for me)?(?: on my phone)?(?:,? please)?",
        words, re.I,
    )
    if not match:
        return None
    raw = match[1]
    explicit = bool(re.search(r" (?:app|application)$", raw, re.I))
    app = re.sub(r" (?:app|application)$", "", raw, flags=re.I).strip()
    if (not 1 <= len(app) <= 100 or re.search(
        r"[/\\:;\n]|(?:\w+\.){2,}\w+|\b(?:and then|then|and (?:post|publish|pay|send|buy|share|open|call|delete|transfer)|on (?:my |the )?(?:pc|desktop|computer))\b",
        app, re.I
    )):
        return None
    # Leave existing task, device, and timer commands to their specialized handlers.
    label = re.sub(r"^the ", "", app, flags=re.I)
    if not explicit and re.fullmatch(
        r"(?:(?:my|a) )?(?:(?:timer|alarm|countdown|recording|navigation|call|chat|"
        r"conversation|file|folder|document)(?: .+)?|(?:.* )?(?:timer|alarm)|tasks|memory|"
        r"projects|drafts|privacy|inbox|bluetooth settings|wi-?fi settings|photo studio|neural core)",
        label, re.I,
    ):
        return None
    alias = re.sub(r"^my ", "", label, flags=re.I)
    return {"kind": "launchApp", "app": ALIASES.get(alias.casefold(), label)}
