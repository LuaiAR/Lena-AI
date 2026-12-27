"""Time mouth poses to the output device. No audio is sent over the bridge."""
import asyncio
import time
from uuid import uuid4

import numpy as np
from loguru import logger

FPS = 50


def _cantarella_pose(p):
    # Aa, E, O, U, A, I, M_OpenSmall, M_Nutcracker. The last approximates F/V.
    if not p or p.isspace() or p in "mpb.,!?;:":
        return (0,) * 8
    if p in "fv":
        return (0,0,0,0,0,.09,0,.52)
    if p in "uwʊ":
        return (0,0,.09,.67,0,0,0,0)
    if p in "oɔɒ":
        return (0,0,.63,0,.11,0,0,0)
    if p in "ʃʒɹɜ":
        return (0,0,.10,.27,0,0,.08,0)
    if p in "iɪj":
        return (0,0,0,0,0,.55,0,0)
    if p in "eɛ":
        return (0,.53,0,0,.11,0,0,0)
    if p in "aɑæ":
        return (.57,0,0,0,.23,0,0,0)
    if p in "ʌɐə":
        return (0,0,0,0,.37,0,.10,0)
    if p in "sztdnlθð":
        return (0,0,0,0,0,.13,.13,0)
    return (0,0,0,0,0,0,.29,0)


def mouth_frames(samples, rate, timings, *, cantarella=False):
    """Return eight native weights for Cantarella or four legacy weights."""
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    count = int(np.ceil(len(samples) * FPS / rate))
    if not count:
        return []
    edges = np.arange(count) * rate // FPS
    energy = np.sqrt(np.add.reduceat(samples ** 2, edges) / np.diff(np.r_[edges, len(samples)]))
    loud = max(0.025, float(np.percentile(energy, 93)))
    power = np.sqrt(np.clip((energy - .002) / loud, 0, 1))
    timeline = (np.arange(count) + .5) / FPS
    shapes = np.zeros((count, 8 if cantarella else 4))
    if cantarella:
        shapes[:, 4] = .4
        shapes[:, 6] = .14
    else:
        shapes[:, 0] = .70
    closed = np.zeros(count, dtype=bool)
    last = None
    for i, item in enumerate(timings):
        p = item.phoneme
        mask = (timeline >= item.start) & (timeline < item.end)
        if p in ('ˈ', 'ˌ') and i + 1 < len(timings):
            p = timings[i + 1].phoneme
        if p in ('ː', 'ˑ') and last is not None:
            pose = last
        elif cantarella:
            pose = _cantarella_pose(p)
            if not any(pose):
                closed |= mask
        elif p in 'mpb':
            pose = (0, 0, 0, 0)
            closed |= mask
        elif p in 'fv':
            pose = (0, 0, 0, .95)
        elif p in 'uwʊoɔɒɜʃʒɹ':
            pose = (.18 if p in 'ɔɒ' else .02, 0, .80, 0)
        elif p in 'iɪeɛj':
            pose = (.19 if p in 'ɛe' else .05, .62, 0, 0)
        elif p in 'aɑæʌɐ':
            pose = (.96, 0, 0, 0)
        elif p in 'sztdnlθð':
            pose = (.07, .18, 0, 0)
        elif p.isspace() or p in '.,!?;:':
            pose = (0, 0, 0, 0)
        else:
            pose = (.42, 0, 0, 0)
        last = pose
        shapes[mask] = pose
    weights = shapes * np.where(power > 0, .36 + .64 * power, 0)[:, None]
    pad = np.pad(weights, ((1, 1), (0, 0)))
    weights = .22 * pad[:-2] + .56 * pad[1:-1] + .22 * pad[2:]
    weights[closed] = 0
    return np.rint(weights * 255).astype(np.uint8).tolist()


async def play_synced(audio, rate, frames, send, *, device=None):
    import sounddevice as sd

    signal = np.ascontiguousarray(audio, dtype=np.float32).reshape(-1)
    if not len(signal):
        return
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    started = asyncio.Event()
    start_ms = 0
    cursor = 0
    token = uuid4().hex

    def fill(out, size, clock, status):
        nonlocal cursor, start_ms
        if cursor == 0:
            start_ms = round((time.time() + max(0., clock.outputBufferDacTime - clock.currentTime)) * 1000)
            loop.call_soon_threadsafe(started.set)
        n = min(size, len(signal) - cursor)
        out[:n, 0] = signal[cursor:cursor+n]
        out[n:] = 0
        cursor += n
        if cursor >= len(signal):
            raise sd.CallbackStop

    async def notify(payload):
        try:
            await send(payload)
        except Exception as exc:
            logger.debug("Mouth animation bridge unavailable: {}", exc)

    def finished() -> None:
        # PortAudio expects a void callback. Keep the asyncio handle in Python.
        loop.call_soon_threadsafe(done.set)

    def open_output():
        output = sd.OutputStream(device=device, samplerate=rate, channels=1, dtype="float32",
                                 callback=fill, finished_callback=finished)
        try:
            output.start()
        except Exception:
            output.close()
            raise
        return output

    # Cancelling to_thread cannot stop a native open. Retain ownership until
    # the worker returns so even an interruption during startup is cleaned up.
    opening = asyncio.create_task(asyncio.to_thread(open_output))
    try:
        stream = await asyncio.shield(opening)
    except asyncio.CancelledError:
        stream = await opening
        await asyncio.to_thread(stream.abort)
        await asyncio.to_thread(stream.close)
        raise
    try:
        from core import trace
        trace.mark("first_audio")
        await asyncio.wait_for(started.wait(), 3)
        asyncio.create_task(notify({"type": "speech_motion", "id": token, "startMs": start_ms, "fps": FPS, "frames": frames}))
        await asyncio.wait_for(done.wait(), len(signal) / rate + 4)
    finally:
        try:
            if not done.is_set():
                await asyncio.to_thread(stream.abort)
                asyncio.create_task(notify({"type": "speech_motion", "id": token,
                                                "startMs": round(time.time()*1000),
                                                "fps": FPS, "frames": [[0, 0, 0, 0]]}))
            await asyncio.to_thread(stream.close)
        finally:
            asyncio.create_task(notify({"type": "speech_end", "id": token}))
