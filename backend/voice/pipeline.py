
"""
Bilingual Voice Pipeline:
Manual Mic Toggle -> Listening -> Arabic and English STT -> Orchestrator -> English TTS
"""

import asyncio
import random
import re
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager

from core import trace
from core.controls import Control, command
from core.config import settings
from core.text import strip_think
from loguru import logger

from .english import SentenceStreamer, WakeGate
from .english import chunks as speech_chunks
from .mic import MicStream
from .recorder import AudioRecorder, resolve_device
from .stt import SpeechToText
from .tts import TextToSpeech


class VoicePipeline:
    def __init__(
        self,
        orchestrator,
        stt_model: str | None = None,
        device: str = "auto",
        language: str | None = None,
    ):
        self.orchestrator = orchestrator

        self.stt = SpeechToText(
            model_size=stt_model,
            device=device,
            language=language,
        )

        self.tts = TextToSpeech()
        self._speech_lock = asyncio.Lock()
        self._output = asyncio.Lock()
        self._cancels = set()
        self.hud_control = None
        self._control_listeners = 0
        self.recorder = AudioRecorder(mic=MicStream())

        self.mic_enabled = asyncio.Event()
        self.gate = WakeGate(settings.VOICE_WAKE_WORD)
        self._generation = 0
        self._announce_input = False
        self.on_state_change: Callable[[str], None] | None = None

    async def _set_state(self, state: str, message: str = ""):
        if self.on_state_change:
            self.on_state_change(state)

        async def broadcast():
            try:
                from bridge.server import bridge
                await bridge.set_state(state, message)
            except (ImportError, OSError, RuntimeError) as exc:
                logger.debug("Bridge not available: {}", exc)

        asyncio.create_task(broadcast())

        logger.debug(f"Voice state -> {state}")

    async def set_mic_enabled(self, enabled: bool):
        for event in getattr(self, "_cancels", ()):
            event.set()
        if enabled != self.mic_enabled.is_set():
            self._announce_input = enabled
            self._generation += 1
            self.gate.reset()
        if enabled:
            self.mic_enabled.set()
            logger.info("Mic enabled — Arabic and English listening active.")
        else:
            self.mic_enabled.clear()
            await asyncio.to_thread(self.recorder.close)
            await self._set_state("idle")
            logger.info("Mic disabled — standby mode.")

        try:
            from bridge.server import bridge
            await bridge.broadcast({
                "type": "mic_state",
                "enabled": enabled,
            })
        except (ImportError, OSError, RuntimeError) as e:
            logger.debug(f"Could not broadcast mic_state: {e}")

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        """Strip markup and normalize punctuation for the selected voice."""
        text = strip_think(text)
        text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
        text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
        text = re.sub(r"[*#`_~>|]+", "", text)
        text = re.sub(r"https?://\S+", "that link", text)
        text = re.sub(r"[A-Za-z]:\\[^\s\"']+", "that file", text)

        # Normalize curly quotes / apostrophes to plain ASCII
        text = (
            text.replace("\u2019", "'")
            .replace("\u2018", "'")
            .replace("\u02bc", "'")
            .replace("\u201c", '"')
            .replace("\u201d", '"')
        )

        # Expand common contractions (Kokoro/Piper often misread apostrophes)
        contractions = {
            "don't": "do not",
            "doesn't": "does not",
            "didn't": "did not",
            "can't": "cannot",
            "couldn't": "could not",
            "shouldn't": "should not",
            "wouldn't": "would not",
            "won't": "will not",
            "isn't": "is not",
            "aren't": "are not",
            "wasn't": "was not",
            "weren't": "were not",
            "haven't": "have not",
            "hasn't": "has not",
            "hadn't": "had not",
            "I'm": "I am",
            "I've": "I have",
            "I'd": "I would",
            "I'll": "I will",
            "you're": "you are",
            "you've": "you have",
            "you'd": "you would",
            "you'll": "you will",
            "we're": "we are",
            "we've": "we have",
            "we'd": "we would",
            "we'll": "we will",
            "they're": "they are",
            "they've": "they have",
            "they'd": "they would",
            "they'll": "they will",
            "it's": "it is",
            "that's": "that is",
            "there's": "there is",
            "here's": "here is",
            "who's": "who is",
            "what's": "what is",
            "let's": "let us",
            "o'clock": "o clock",
        }
        if not settings.TTS_EXPAND_CONTRACTIONS:
            contractions = {"o'clock": "o clock"}
        for bad, good in contractions.items():
            text = re.sub(r"\b" + re.escape(bad) + r"\b", good, text, flags=re.IGNORECASE)

        # Keep only speech-friendly characters
        text = re.sub(r"[^'\w\s.,!?;:\"—–\-]", " ", text)
        return re.sub(r"\s+", " ", text).strip()


    @staticmethod
    def _contains_arabic(text: str) -> bool:
        return any(
            "\u0600" <= char <= "\u06FF"
            for char in text
        )

    @staticmethod
    async def voice_notice(message):
        from bridge.server import bridge
        await bridge.broadcast({"type":"voice_notice", "message":message})

    async def listen_once(self) -> str | None:
        if not self._speech_lock.locked():
            await self._set_state("idle")

        from skills.approval import broker
        await self.mic_enabled.wait()
        while broker.pending:
            await asyncio.sleep(.05)

        if not self.mic_enabled.is_set():
            return None

        while self._speech_lock.locked() or getattr(self, "_control_listeners", 0):
            await asyncio.sleep(.05)
        loop = asyncio.get_running_loop()
        generation = self._generation
        started = None

        def cancelled():
            return (bool(broker.pending) or not self.mic_enabled.is_set() or generation != self._generation
                    or self._speech_lock.locked() or getattr(self, "_control_listeners", 0))

        announce = getattr(self, "_announce_input", False)
        self._announce_input = False

        async def input_state(listening):
            if not cancelled() and (listening or started is None):
                await self._set_state("listening" if listening else "idle")

        def on_wait(listening):
            if not cancelled():
                asyncio.run_coroutine_threadsafe(input_state(listening), loop)

        def on_speech_start():
            nonlocal started
            if not cancelled():
                started = time.monotonic()
                on_wait(True)

        try:
            audio = await asyncio.to_thread(
                self.recorder.record_until_silence,
                on_speech_start, cancelled=cancelled, on_wait=on_wait if announce else None,
            )

        except Exception as e:
            logger.exception(f"Recording failed: {e}")
            await self.set_mic_enabled(False)
            await self.voice_notice("Check the default microphone, then turn the mic back on.")
            await self._set_state("idle")
            return None

        if cancelled():
            if not self._speech_lock.locked():
                await self._set_state("idle")
            return None

        if audio.size < 1600:
            await self._set_state("idle")
            return None

        await self._set_state("thinking")

        try:
            trace.mark("speech_end")
            trace.mark("stt_start")
            text, _ = await asyncio.to_thread(
                self.stt.transcribe,
                audio,
                16000,
            )
            trace.mark("stt_end")

        except Exception as e:
            logger.exception(f"STT failed: {e}")
            await self.voice_notice("Speech recognition failed. Please try again.")
            await self._set_state("idle")
            return None

        if cancelled():
            if not self._speech_lock.locked():
                await self._set_state("idle")
            return None

        if not (text or "").strip():
            logger.debug("No recognized words in detected audio")
            await self.voice_notice("No words recognized. Check the headset mute switch and mic position.")
        action = command(text or "")
        if action and getattr(self, "hud_control", None) and self.hud_control.apply(action):
            await self._announce_control(action)
            return None
        if action in ("stop", "quiet", "pause"):
            await self._set_state("idle")
            return None
        text = self.gate.accept(text or "", started)
        if not text or len(text.strip()) < 2:
            await self._set_state("idle")
            return None

        logger.info("Accepted voice request")

        return text

    async def speak(
        self,
        text: str,
        language: str = "en",
    ):
        async with self.speech_stream() as feed:
            feed(text)

    async def prepare_acknowledgements(self):
        self._acks = {}
        for text in ("I'll take a look.", "Give me a moment.", "Let me check.", "I'm on it."):
            self._acks[text] = await asyncio.to_thread(self.tts.synthesize_motion, text)

    async def _acknowledge(self, queue, started, ready):
        turn = trace.current_trace.get()
        if not turn or not getattr(self, "_acks", None):
            return
        while not started.is_set():
            from skills.approval import broker
            if "tool_start" in turn.marks and not broker.pending:
                delay = 1.2 - (time.perf_counter() - turn.started - turn.marks["tool_start"])
                if delay <= 0 and ready.empty():
                    choices = [x for x in self._acks if x != getattr(self, "_last_ack", None)]
                    self._last_ack = random.choice(choices)
                    # Bypass in-flight synthesis and wake the waiting consumer.
                    ready.put_nowait((self._last_ack, self._acks[self._last_ack]))
                    queue.put_nowait("")
                    return
            await asyncio.sleep(.025)

    @asynccontextmanager
    async def speech_stream(self, *, playback=True, cancel=None):
        queue = asyncio.Queue()
        cancel = cancel or Control()
        silence = cancel.silent if isinstance(cancel, Control) else cancel
        if not hasattr(self, "_cancels"):
            self._cancels = set()
        self._cancels.add(cancel)
        streamer = SentenceStreamer()
        started = asyncio.Event()

        def feed(delta):
            if not silence.is_set():
                for part in streamer.feed(delta):
                    queue.put_nowait(part)

        ready = asyncio.Queue(maxsize=2)
        worker = asyncio.create_task(self.speak_stream(queue, playback=playback, cancel=cancel, started=started, ready=ready))
        stop = threading.Event()
        listener = None
        if playback and isinstance(cancel, Control) and self.mic_enabled.is_set():
            self._control_listeners = getattr(self, "_control_listeners", 0) + 1
            listener = asyncio.create_task(self._commands(cancel, stop))
        ack = asyncio.create_task(self._acknowledge(queue, started, ready))
        try:
            yield feed
            if not silence.is_set():
                for part in streamer.flush():
                    queue.put_nowait(part)
                queue.put_nowait(None)
            await worker
        finally:
            stop.set()
            if listener:
                self._control_listeners -= 1
                listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)
            self._cancels.discard(cancel)
            ack.cancel()
            worker.cancel()
            await asyncio.gather(worker, ack, return_exceptions=True)

    async def _announce_control(self, action):
        from bridge.server import bridge
        if bridge.activity:
            await bridge.broadcast(dict(type="turn.control", id=bridge.activity["id"], action=action))

    async def _commands(self, control, stop):
        from skills.approval import broker
        try:
            while self.mic_enabled.is_set() and not stop.is_set() and not control.is_set():
                if broker.pending:
                    await asyncio.sleep(.08)
                    continue
                clip = await asyncio.to_thread(self.recorder.control_clip, stop)
                if clip is None or broker.pending or stop.is_set():
                    continue
                text, _ = await asyncio.to_thread(self.stt.transcribe, clip)
                if stop.is_set() or broker.pending or not self.mic_enabled.is_set():
                    continue
                action = command(text)
                if action and control.apply(action):
                    logger.info("Local voice control: {}", action)
                    await self._announce_control(action)
                    await self._set_state({"pause": "paused", "stop": "interrupted",
                                           "resume": "working", "quiet": "working"}[action])
        except Exception as exc:
            logger.warning("Voice control unavailable: {}", type(exc).__name__)

    @staticmethod
    def _barge_enabled(device):
        if settings.VOICE_BARGE_IN is not None:
            return settings.VOICE_BARGE_IN
        name = settings.AUDIO_OUTPUT_DEVICE
        if not name:
            return False
        import sounddevice as sd
        if device is not None:
            name += " " + sd.query_devices(device)["name"]
        return any(word in name.casefold() for word in ("headset", "headphones"))

    async def _monitor(self, cancel, stop):
        from skills.approval import broker
        if (await asyncio.to_thread(self.recorder.watch_barge, stop) and self.mic_enabled.is_set()
                and not broker.pending):
            cancel.set()
            await self._set_state("interrupted")

    async def speak_stream(self, queue, *, playback=True, cancel=None, started=None, ready=None):
        from bridge.server import bridge

        from .speech_motion import play_synced

        cancel = cancel or asyncio.Event()
        started = started or asyncio.Event()
        ready = ready or asyncio.Queue(maxsize=2)

        async def produce(first):
            raw = first
            while raw is not None and not cancel.is_set():
                cleaned = self._clean_for_speech(raw)
                if self._contains_arabic(cleaned):
                    if not getattr(self, "_arabic_notice", False):
                        self._arabic_notice = True
                        asyncio.create_task(self.voice_notice("Arabic text is not spoken; showing it in chat"))
                elif cleaned:
                    for chunk in speech_chunks(cleaned, limit=175):
                        audio = getattr(self, "_acks", {}).get(chunk)
                        if audio is None:
                            audio = await asyncio.to_thread(self.tts.synthesize_motion, chunk)
                        await ready.put((chunk, audio))
                raw = await queue.get()
            await ready.put(None)

        async def consume():
            device = await asyncio.to_thread(resolve_device, "output") if playback else None
            enabled = playback and await asyncio.to_thread(self._barge_enabled, device)
            monitor = None
            stop = threading.Event()
            try:
                while (item := await ready.get()) is not None and not cancel.is_set():
                    chunk, audio = item
                    started.set()
                    if playback:
                        await self._set_state("speaking", chunk)
                        if enabled and (settings.VOICE_BARGE_IN is True or not isinstance(cancel, Control)) and not monitor and self.mic_enabled.is_set():
                            monitor = asyncio.create_task(self._monitor(cancel, stop))
                        if not hasattr(self, "_output"):
                            self._output = asyncio.Lock()
                        async with self._output:
                            if not isinstance(cancel, Control):
                                await play_synced(*audio, bridge.broadcast, device=device)
                            else:
                                # Resume the interrupted speech chunk, never repeat a tool.
                                while not cancel.silent.is_set():
                                    await cancel.running.wait()
                                    if cancel.silent.is_set():
                                        break
                                    play = asyncio.create_task(play_synced(*audio, bridge.broadcast, device=device))
                                    pause = asyncio.create_task(cancel.paused.wait())
                                    try:
                                        await asyncio.wait((play, pause), return_when=asyncio.FIRST_COMPLETED)
                                        if play.done():
                                            play.result()
                                            break
                                    finally:
                                        play.cancel()
                                        pause.cancel()
                                        await asyncio.gather(play, pause, return_exceptions=True)
                    else:
                        trace.mark("first_audio")
            finally:
                stop.set()
                if monitor:
                    await monitor

        async def run():
            first = await queue.get()
            if first is None or cancel.is_set():
                return
            async with self._speech_lock:
                self._generation += 1
                self.gate.reset()
                try:
                    async with asyncio.TaskGroup() as group:
                        group.create_task(produce(first))
                        group.create_task(consume())
                finally:
                    if playback:
                        await self._set_state("idle")

        worker = asyncio.create_task(run())
        stopped = asyncio.create_task((cancel.silent if isinstance(cancel, Control) else cancel).wait())
        try:
            await asyncio.wait((worker, stopped), return_when=asyncio.FIRST_COMPLETED)
            if worker.done():
                worker.result()
        except Exception as exc:
            if not playback:
                raise
            logger.exception("TTS playback failed: {}", exc)
            await self.voice_notice("Voice playback failed. Check the default speakers.")
        finally:
            stopped.cancel()
            worker.cancel()
            await asyncio.gather(worker, stopped, return_exceptions=True)
            for pending in (queue, ready):
                while not pending.empty():
                    pending.get_nowait()

    async def conversation_turn(self) -> bool:
        async with trace.turn(self.orchestrator):
            return await self._conversation_turn()

    async def _conversation_turn(self):
        prompt = await self.listen_once()

        if prompt is None:
            return True

        lower = prompt.lower().strip().rstrip(".!?")

        if lower in ("goodbye lena", "shut down lena", "exit lena"):
            await self.speak("See you later.")
            return False

        await self._set_state("thinking")

        from agent.orchestrator import TurnIO
        cancel = Control()
        from bridge.server import bridge
        turn = trace.current_trace.get()
        self.voice_turn = (turn.id, cancel) if turn else None
        try:
            async with self.speech_stream(cancel=cancel) as feed:
                async def send_delta(text):
                    feed(text)
                    await bridge.broadcast({"type": "reply.delta", "id": turn.id, "text": text})

                visible = bool(turn and bridge.clients)
                reply = await self.orchestrator.process_stream(
                    prompt, TurnIO(spoken=True, on_text_delta=send_delta if visible else feed, cancel=cancel))
                if visible:
                    await bridge.broadcast({"type": "reply.done", "id": turn.id, "text": reply})
            if cancel.is_set():
                if turn:
                    turn.note = "interrupted"
                    await bridge.set_state("interrupted", turn_id=turn.id)
                await self._set_state("idle")
        finally:
            self.voice_turn = None

        return True

    async def confirm_voice(self, req):
        from skills.approval import broker
        from bridge.server import bridge
        from .speech_motion import play_synced
        if not settings.VOICE_CONFIRM or not self.mic_enabled.is_set():
            return
        self._generation += 1
        done = threading.Event()
        try:
            async with self._output:
                if len(broker.pending) != 1 or req.id not in broker.pending:
                    return
                from pathlib import Path
                action = req.tool.replace("_", " ")
                if req.tool == "delete_path":
                    action = "delete " + Path(req.args["path"]).name
                prompt = "I'm about to " + action + ". Say confirm or cancel."
                audio = await asyncio.to_thread(self.tts.synthesize_motion, self._clean_for_speech(prompt))
                device = await asyncio.to_thread(resolve_device, "output")
                await play_synced(*audio, bridge.broadcast, device=device)
                async with asyncio.timeout(15):
                    while self.mic_enabled.is_set() and len(broker.pending) == 1:
                        samples = await asyncio.to_thread(self.recorder.record_until_silence,
                            cancelled=lambda: done.is_set() or not self.mic_enabled.is_set())
                        if not samples.size:
                            return
                        text, _ = await asyncio.to_thread(self.stt.transcribe, samples)
                        if broker.heard(req.id, text.strip().rstrip(".!?")):
                            return
        except TimeoutError:
            return
        finally:
            done.set()

    async def run_loop(self):
        from skills.approval import broker
        broker.voice = self.confirm_voice
        try:
            await self.prepare_acknowledgements()
            await self._run_loop()
        finally:
            broker.voice = None
            self.mic_enabled.clear()
            await asyncio.to_thread(self.recorder.close)

    async def _run_loop(self):
        note_count = (
            self.orchestrator.get_memory_count()
            if hasattr(self.orchestrator, "get_memory_count")
            else 0
        )

        await self._set_state(
            "idle",
            "Ready when you are.",
        )

        logger.info(
            f"Voice loop started ({note_count} notes indexed). "
            "Arabic and English input, English voice. Mic starts disabled."
        )

        await self.speak("Hey, I'm here.")

        while True:
            try:
                should_continue = await self.conversation_turn()

                if not should_continue:
                    break

            except KeyboardInterrupt:
                logger.info("Interrupted by user.")
                break

            except Exception as e:
                logger.exception("Error in voice loop: {}", e)
                await asyncio.sleep(0.5)

        await self._set_state("idle")
        logger.info("Voice loop ended.")
