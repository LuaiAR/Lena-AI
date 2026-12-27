import unittest
from types import SimpleNamespace
import numpy as np
from voice.speech_motion import mouth_frames


class NativeMouthTests(unittest.TestCase):
    def test_phones(self):
        phones = "aeouxi kfmpbv"
        spans = [SimpleNamespace(phoneme=p, start=i/10, end=(i+1)/10)
                 for i, p in enumerate(phones)]
        frames = mouth_frames(np.full(len(phones)*2400, .1), 24000, spans, cantarella=True)
        for i, channel in enumerate([0,1,2,3,6,5,None,6,7,None,None,None,7]):
            frame = frames[i*5+2]
            self.assertEqual(len(frame), 8)
            if channel is None:
                self.assertEqual(frame, [0]*8)
            else:
                self.assertEqual(np.argmax(frame), channel)
                self.assertLessEqual(sum(frame), 255)

    def test_fallback(self):
        frames = mouth_frames(np.repeat([0., .12, 0.], 2400), 24000, [], cantarella=True)
        self.assertEqual(frames[2], [0]*8)
        self.assertGreater(frames[7][4], 0)
        self.assertGreater(frames[7][6], 0)
        self.assertEqual(frames[12], [0]*8)
