import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
import numpy as np
import sounddevice as sd
from voice.speech_motion import mouth_frames, play_synced


class MouthTests(unittest.IsolatedAsyncioTestCase):
    def test_closures_and_shapes(self):
        timings = [SimpleNamespace(phoneme=p, start=i*.1, end=(i+1)*.1)
                   for i,p in enumerate("ambpiuf")]
        frames = mouth_frames(np.full(16800, .1), 24000, timings)
        for frame in (7, 12, 17):
            self.assertEqual(frames[frame], [0]*4)
        for i, k in [(2,0),(22,1),(27,2),(32,3)]:
            self.assertEqual(int(np.argmax(frames[i])), k)
            self.assertGreater(frames[i][k], 100)

    def test_level_fallback(self):
        frames = mouth_frames(np.repeat([0., .03, .12, 0.], 2205), 22050, [])
        self.assertEqual(len(frames), 20)
        self.assertEqual(frames[1], [0]*4)
        self.assertLess(frames[7][0], frames[12][0])
        self.assertEqual(frames[18], [0]*4)

    async def test_finished_callback_returns_none(self):
        notify = AsyncMock()
        with patch.object(sd, "OutputStream") as ctor:
            def start():
                callbacks = ctor.call_args.kwargs
                clock = SimpleNamespace(currentTime=1, outputBufferDacTime=1.05)
                with self.assertRaises(sd.CallbackStop):
                    callbacks["callback"](np.zeros((32, 1)), 32, clock, None)
                self.assertIsNone(callbacks["finished_callback"]())

            ctor.return_value.start.side_effect = start
            await play_synced(np.ones(32), 24000, [[1, 0, 0, 0]], notify)
            await asyncio.sleep(0)
            ctor.return_value.abort.assert_not_called()
            ctor.return_value.close.assert_called_once()
        self.assertEqual([c.args[0]["type"] for c in notify.await_args_list],
                         ["speech_motion", "speech_end"])

    async def test_cancel_during_playback(self):
        sent = asyncio.Event()
        async def send(data):
            sent.set()
        notify = AsyncMock(side_effect=send)
        with patch.object(sd, "OutputStream") as ctor:
            def start():
                clock = SimpleNamespace(currentTime=1, outputBufferDacTime=1.05)
                ctor.call_args.kwargs["callback"](np.zeros((32,1)), 32, clock, None)
            ctor.return_value.start.side_effect = start
            task = asyncio.create_task(play_synced(np.ones(512), 24000, [[1,0,0,0]], notify))
            await asyncio.wait_for(sent.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            ctor.return_value.abort.assert_called_once()
            ctor.return_value.close.assert_called_once()
        a,idle,b = [call.args[0] for call in notify.await_args_list]
        self.assertEqual((a["type"],b["type"]), ("speech_motion","speech_end"))
        self.assertEqual(idle["frames"], [[0]*4])
        self.assertEqual(a["id"], b["id"])
