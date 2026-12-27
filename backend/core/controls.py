"""Cooperative foreground turn controls shared by HUD and local voice input."""
import asyncio
import re


def command(text):
    words = " ".join(re.findall(r"[\w']+", text.casefold()))
    words = re.sub(r"^(?:hey )?lena ", "", words)
    words = words.removeprefix("please ").removesuffix(" please")
    return {"stop": "stop", "stop lena": "stop", "cancel that": "stop",
            "be quiet": "quiet", "be quieter": "quiet", "stop speaking": "quiet", "wait": "pause",
            "pause": "pause", "continue": "resume", "resume": "resume"}.get(words)


class Control(asyncio.Event):
    def __init__(self):
        super().__init__()
        self.silent = asyncio.Event()
        self.paused = asyncio.Event()
        self.running = asyncio.Event()
        self.running.set()

    def set(self):
        super().set()
        self.silent.set()
        self.paused.clear()
        self.running.set()

    def apply(self, action):
        if self.is_set():
            return False
        if action == "stop":
            self.set()
        elif action == "quiet":
            self.silent.set()
            self.paused.clear()
            self.running.set()
        elif action == "pause":
            self.running.clear()
            self.paused.set()
        elif action == "resume" and self.paused.is_set():
            self.paused.clear()
            self.running.set()
        else:
            return False
        return True
