#!/usr/bin/env python3
"""
Lena — Local Desktop AI Companion
Phase 0 + Phase 1 (Voice) + Bridge for Phase 2
"""

import os
import sys

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import asyncio
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from rich.panel import Panel
from contextlib import nullcontext
from rich.prompt import Prompt
from loguru import logger
from core import trace
from core.controls import Control
from core.config import settings
from agent.orchestrator import Orchestrator, TurnIO
from agent.ambient import ambient_monitor_loop

console = Console()


def redact_log(record):
    from experience.store import SECRET
    from skills.protection import credential
    message = record["message"]
    if SECRET.search(message) or "Login Data" in message or any(credential(word.strip("'\",()")) for word in message.split() if len(word)<300):
        record["message"] = "[redacted sensitive log entry]"
    # Exception rendering can include arbitrary arguments and frame locals.
    if record["exception"]:
        record["message"] += " (" + record["exception"].type.__name__ + ")"
        record["exception"] = None
    return True


async def wait_restart(event):
    owner = os.getenv("LENA_SUPERVISOR")
    marker = settings.DATA_DIR / "lena.restart"
    def requested():
        try:
            if marker.with_suffix(".stop").read_text(encoding="utf-8") == owner:
                return "stop"
        except FileNotFoundError:
            pass
        try:
            if marker.read_text(encoding="utf-8") == owner:
                marker.unlink()
                return True
        except FileNotFoundError:
            pass
        return False
    if owner:
        while not event.is_set():
            action = await asyncio.to_thread(requested)
            if action:
                return action
            await asyncio.sleep(.5)
    else:
        await event.wait()


def setup_logging():
    logger.remove()
    logger.add(
        # Loguru treats braces in Windows temp paths as format placeholders.
        str(settings.LOGS_DIR / "lena.log").replace("{", "{{").replace("}", "}}"),
        filter=redact_log, diagnose=False,
        rotation="10 MB",
        retention="7 days",
        level="DEBUG",
    )
    logger.add(sys.stderr, filter=redact_log, diagnose=False, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{message}</level>")


async def background_loop(ambient):
    """
    Background loop for ambient context monitoring.
    This runs continuously to collect system state and user activity.
    """
    await ambient_monitor_loop(ambient)


async def text_loop(orchestrator: Orchestrator):
    # Show proactive session briefing if available
    briefing = orchestrator.get_session_briefing()
    if briefing:
        console.print(Panel(briefing, title="[bold yellow]Lena[/bold yellow]", border_style="yellow"))
        console.print()

    console.print(Panel.fit(
        f"[bold cyan]{settings.APP_NAME}[/bold cyan] v{settings.VERSION}\n"
        f"Model: [yellow]{settings.LLM_DISPLAY_NAME}[/yellow]\n"
        "Text mode. Commands: /clear , /remember <text> , /exit",
        title="Text Mode",
        border_style="cyan"
    ))

    while True:
        try:
            user_input = await asyncio.to_thread(Prompt.ask, "\n[bold green]You[/bold green]")
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Goodbye.[/yellow]")
            break

        if not user_input.strip():
            continue

        cmd = user_input.strip().lower()
        if cmd in ("/exit", "/quit", "exit", "quit"):
            console.print("[yellow]Shutting down Lena[/yellow]")
            break
        if cmd == "/clear":
            orchestrator.clear_short_memory()
            console.print("[dim]Short-term memory cleared.[/dim]")
            continue
        if cmd.startswith("/remember "):
            content = user_input[10:].strip()
            if content:
                try:
                    from agent import intent
                    decision = await intent.assess(user_input)
                    if decision is None or decision == "spending":
                        console.print(intent.UNAVAILABLE if decision is None else intent.MANUAL)
                        continue
                    added = await asyncio.to_thread(orchestrator.remember, content, "user_explicit", 8)
                    console.print("Memory saved." if added else "That note was already saved.")
                except (OSError, ValueError, RuntimeError):
                    console.print("[red]Memory could not be saved. Check the memory file.[/red]")
            continue

        def write_delta(text):
            console.print(text, end="", markup=False, highlight=False, emoji=False)

        console.print("[bold cyan]Lena[/bold cyan]")
        await orchestrator.process_stream(user_input, TurnIO(on_text_delta=write_delta))
        console.print()


async def hud_chat(orchestrator, pipeline, bridge, text, speak, cancel):
    async with trace.turn(orchestrator) as turn:
        await bridge.set_state("thinking")
        reply = ""
        try:
            async with (pipeline.speech_stream(cancel=cancel) if speak else nullcontext()) as feed:
                async def send_delta(delta):
                    if feed:
                        feed(delta)
                    await bridge.broadcast({"type": "reply.delta", "id": turn.id, "text": delta})

                reply = await orchestrator.process_stream(text, TurnIO(send_delta, cancel, turn))
                await bridge.broadcast({"type": "reply.done", "id": turn.id, "text": reply})
                await bridge.broadcast({"type": "chat_reply", "id": turn.id, "reply": reply})
        finally:
            if cancel.is_set():
                turn.note = "interrupted"
                await bridge.set_state("interrupted", reply, turn_id=turn.id)
            await bridge.set_state("idle", reply)


async def voice_loop(orchestrator: Orchestrator, stt_model: str | None = None):
    console.print(Panel.fit(
        f"[bold cyan]{settings.APP_NAME}[/bold cyan] — Voice Mode\n"
        f"STT model: [yellow]{stt_model or settings.STT_MODEL or 'auto'}[/yellow]\n"
        "Bridge: [green]ws://127.0.0.1:8765[/green]\n"
        "Use the HUD mic toggle button to start or mute conversation.",
        title="Phase 1 + 2 — Voice + Visual",
        border_style="magenta"
    ))

    bridge = None
    try:
        from bridge.server import bridge as _bridge
        bridge = _bridge
        await bridge.start()
        console.print("[dim]Bridge server started on ws://127.0.0.1:8765[/dim]")
    except Exception as e:
        console.print(f"[yellow]Bridge could not start: {e}[/yellow]")
        console.print("[dim]Frontend will not receive live state updates.[/dim]")

    try:
        from voice.pipeline import VoicePipeline
        pipeline = await asyncio.to_thread(VoicePipeline, orchestrator, stt_model=stt_model)
    except Exception as e:
        if bridge:
            await bridge.stop()
        console.print(f"[red]Failed to start voice pipeline: {e}[/red]")
        console.print("Make sure you installed: pip install faster-whisper piper-tts sounddevice soundfile")
        raise

    if getattr(orchestrator, "scheduler", None):
        orchestrator.scheduler.speaker = pipeline.speak
    if getattr(orchestrator, "control", None):
        orchestrator.control.speaker = pipeline.speak
    if getattr(orchestrator, "checkin", None):
        orchestrator.checkin.speaker = pipeline.speak
        orchestrator.checkin.push = lambda message: bridge.broadcast(message)

    # Connect frontend HUD mic toggle clicks to the voice pipeline
    if bridge is not None:
        from bridge.snapshots import Snapshots
        from skills.registry import skill_registry
        core = Snapshots(orchestrator, skill_registry)
        orchestrator.hud = core
        sync_job = asyncio.create_task(core.watch.run())

        jobs = set()
        active = {}
        chat_lock = asyncio.Lock()

        async def run_chat(text, speak):
            try:
                async with chat_lock, trace.turn(orchestrator) as turn:
                    cancel = active[turn.id] = Control()
                    pipeline.hud_control = cancel
                    try:
                        await hud_chat(orchestrator, pipeline, bridge, text, speak, cancel)
                    finally:
                        pipeline.hud_control = None
                        active.pop(turn.id, None)
            except Exception:
                logger.exception("HUD chat failed")

        async def on_frontend_command(data: dict):
            msg_type = data.get("type")
            if msg_type == "toggle_mic":
                await pipeline.set_mic_enabled(not pipeline.mic_enabled.is_set())
            elif msg_type == "set_mic":
                await pipeline.set_mic_enabled(bool(data.get("enabled", False)))
            elif msg_type == "add_memory":
                content = str(data.get("content", "")).strip()
                category = str(data.get("category", "general")).strip() or "general"
                if content:
                    await asyncio.to_thread(orchestrator.remember, content, category, 8)
                    snap = await asyncio.to_thread(orchestrator.get_brain_snapshot)
                    await bridge.broadcast({"type": "brain_snapshot", "payload": snap})
            elif msg_type in ("chat_cancel", "reply.cancel", "turn.control"):
                ident = data.get("id")
                if not ident and msg_type == "chat_cancel":
                    ident = next(iter(active), None)
                voice = getattr(pipeline, "voice_turn", None)
                if isinstance(ident, str) and ident in active:
                    cancel = active[ident]
                elif isinstance(voice, tuple) and (ident == voice[0] or not ident):
                    ident, cancel = voice
                else:
                    return
                if msg_type == "turn.control":
                    action = data.get("action")
                    if isinstance(cancel, Control) and action in ("pause", "resume", "quiet") and cancel.apply(action):
                        await bridge.broadcast(dict(type="turn.control", id=ident, action=action))
                    return
                cancel.set()
                from skills.approval import broker
                broker.respond(broker.turns.get(ident), "deny", "cancel")
            elif msg_type == "activity.retry":
                if not await orchestrator.retry_read(data.get("id"), data.get("retry_id")):
                    await bridge.broadcast({"type":"activity.notice","message":"This retry is unavailable. Check the latest turn."})
            elif msg_type == "chat_message":
                text = str(data.get("text", "")).strip()
                speak_reply = bool(data.get("speak", False))
                if text:
                    job = asyncio.create_task(run_chat(text, speak_reply))
                    jobs.add(job)
                    job.add_done_callback(jobs.discard)

            else:
                await core.handle(data, bridge.broadcast)

        bridge.on_message = on_frontend_command

    try:
        await pipeline.run_loop()
    finally:
        if bridge is not None:
            bridge.on_message = None
            sync_job.cancel()
            for job in jobs:
                job.cancel()
            await asyncio.gather(sync_job, *jobs, return_exceptions=True)
            if hasattr(bridge, "stop"):
                await bridge.stop()


def main():
    parser = argparse.ArgumentParser(description="Lena Local AI Companion")
    parser.add_argument(
        "--mode",
        choices=["text", "voice"],
        default="text",
        help="Interaction mode (default: text)"
    )
    parser.add_argument(
        "--stt-model",
        default=None,
        help="Override STT_MODEL or automatic GPU/CPU selection"
    )
    args = parser.parse_args()

    from bridge.graph import local_display
    local_display.set(True)
    setup_logging()
    console.print(f"[dim]Starting Lena ({args.mode} mode)...[/dim]")

    try:
        orchestrator = Orchestrator()
    except Exception as e:
        console.print(f"[red]Failed to initialize brain: {e}[/red]")
        console.print("Make sure the local model server is running and the model is loaded.")
        sys.exit(1)

    async def run():
        startup = asyncio.create_task(orchestrator.mcp.start()) if orchestrator.mcp else None
        if orchestrator.scheduler:
            orchestrator.scheduler.task = asyncio.create_task(orchestrator.scheduler.loop())
        if settings.CHECKIN_ENABLED and getattr(orchestrator, "checkin", None):
            orchestrator.checkin.task = asyncio.create_task(orchestrator.checkin.loop())

        # Proactive behavior: start ambient context monitor
        orchestrator.ambient.start()
        ambient_task = asyncio.create_task(
            background_loop(orchestrator.ambient)
        )

        # Follow-through verification system
        follow_through_task = asyncio.create_task(
            orchestrator.follow_through.start_monitor_loop()
        )
        # P02: when the durable scheduler is active, its ControlPlane owns
        # the shared P01 JobEngine (start()/close() are engine-compatible).
        # Without it, run the engine on its own for goals/background jobs.
        from agent.goals import JobEngine
        job_engine = orchestrator.control or JobEngine()
        try:
            await job_engine.start()
        except Exception:
            # Schema guard tripped or disk problem: log loudly, run without
            # the goal/job engine (and, if it is the control plane, keep the
            # legacy scheduler file untouched) rather than refusing to boot.
            logger.exception("P01/P02 job engine unavailable; continuing without it")
            job_engine = None
        from skills import self_maintain
        self_maintain.restart_requested = asyncio.Event()
        from mobile.desktop import maintain
        mobile_stop = asyncio.Event()
        mobile = asyncio.create_task(maintain(mobile_stop, orchestrator))
        from agent.missions import maintain as goal_worker
        from agent.post_reviews import maintain as review_worker
        review_task = asyncio.create_task(review_worker(mobile_stop, orchestrator))
        goal_task = asyncio.create_task(goal_worker(mobile_stop,orchestrator))
        restart = asyncio.create_task(wait_restart(self_maintain.restart_requested))
        foreground = asyncio.create_task(voice_loop(orchestrator, stt_model=args.stt_model)
                                         if args.mode == "voice" else text_loop(orchestrator))
        try:
            await asyncio.wait((restart, foreground), return_when=asyncio.FIRST_COMPLETED)
            if foreground.done():
                await foreground
            else:
                if await restart == "stop":
                    return 0
                if os.getenv("LENA_SUPERVISOR"):
                    return 75
        finally:
            self_maintain.restart_requested = None
            restart.cancel()
            foreground.cancel()
            mobile_stop.set()
            from skills import addons
            await asyncio.to_thread(addons.close)
            ambient_task.cancel()
            follow_through_task.cancel()
            await asyncio.gather(restart, foreground, mobile, review_task, goal_task, ambient_task, follow_through_task, return_exceptions=True)
            if orchestrator.scheduler:
                await orchestrator.scheduler.close()
            # Stop proactive behavior services
            orchestrator.ambient.stop()
            await orchestrator.follow_through.stop()
            if getattr(orchestrator, "checkin", None):
                await orchestrator.checkin.close()
            if job_engine:
                await job_engine.close()
            if startup:
                await startup
                await orchestrator.mcp.close()
            await orchestrator.summarizer.close()
            await orchestrator.client.close()

    from core.write_behind import writes
    writes.start()
    try:
        return asyncio.run(run())
    finally:
        from core import turns_db
        turns_db.close()
        from skills.processes import shutdown
        try:
            shutdown()
        finally:
            writes.close()


if __name__ == "__main__":
    sys.exit(main())
