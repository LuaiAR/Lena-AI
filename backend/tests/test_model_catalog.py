import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from bridge import model_catalog as models


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.folder)
        self.body = struct.pack("<4sIQQ", b"GGUF", 3, 8, 200) + bytes(64)
        self.name = "New Model-Q4.gguf"
        (self.root / self.name).write_bytes(self.body)

    def test_filter_and_pair(self):
        for name in ("mmproj-" + self.name, "bad.gguf", "tiny-00001-of-00002.gguf",
                     "adapter-llama.gguf", "notes.txt", "other.gguf.part"):
            (self.root / name).write_bytes(b"bad" if name == "bad.gguf" else self.body)
        row, = models.describe(self.name, 1024, self.root)
        self.assertTrue(row["active"] and row["vision"])
        self.assertIn("exceed", row["detail"])

    def test_reject_bad_switch(self):
        key = models.catalog(self.root)[0]["id"]
        for bad in (key, "../evil.gguf", None):
            with self.assertRaises(ValueError):
                models.launch(bad, self.name, self.root)

    def test_change_invalidates_selection(self):
        row, = models.catalog(self.root)
        self.assertFalse(row["vision"])
        (self.root / self.name).write_bytes(self.body + bytes(1))
        self.assertNotEqual(row["id"], models.catalog(self.root)[0]["id"])

    def test_switch_passes_only_inventory_id(self):
        (self.root / "current.gguf").write_bytes(self.body)
        key = next(r["id"] for r in models.catalog(self.root) if r["title"] == self.name)
        from core.config import settings
        with patch.object(settings, "DATA_DIR", self.root), patch.dict(
            "os.environ", LENA_SUPERVISOR="123", LENA_MANAGED_MODEL="1"
        ):
            models.launch(key, "current.gguf", self.root)
            self.assertEqual(models.read_choice("pending.json"), key)
            self.assertEqual((self.root / "lena.restart").read_text(), "123")
            with self.assertRaises(ValueError):
                models.launch(key, "current.gguf", self.root)
