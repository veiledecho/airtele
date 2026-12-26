import tempfile
import unittest
from pathlib import Path

from airtele_core.context_grabber import ContextGrabber


class ClipboardStub(ContextGrabber):
    def __init__(self, value: str, staging_dir: Path):
        super().__init__(staging_dir=staging_dir)
        self.value = value

    def _clipboard_text(self) -> str:
        return self.value


class ContextGrabberTests(unittest.TestCase):
    def test_smart_mode_resolves_gnome_uri_clipboard_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "selected.txt"
            source.write_text("selected content", encoding="utf-8")
            grabber = ClipboardStub(f"copy\n{source.as_uri()}", root / "staging")
            self.assertEqual(grabber.capture(), source.resolve())

    def test_text_clipboard_is_staged_as_a_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            grabber = ClipboardStub("clipboard content", Path(temporary) / "staging")
            staged = grabber.capture()
            self.assertEqual(staged.read_text(encoding="utf-8"), "clipboard content")


if __name__ == "__main__":
    unittest.main()
