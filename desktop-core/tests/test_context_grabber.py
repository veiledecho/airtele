import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_smart_mode_stages_clipboard_image_bytes(self):
        class ImageClipboard(ContextGrabber):
            def _clipboard_text(self):
                return None

            def _run(self, command, *, binary=False):
                if "--type" in command and "image/png" in command:
                    return b"\x89PNG\r\n\x1a\nimage"
                return None

        with tempfile.TemporaryDirectory() as temporary:
            with patch("airtele_core.context_grabber.shutil.which", return_value="/usr/bin/wl-paste"):
                staged = ImageClipboard(staging_dir=Path(temporary)).capture()
            self.assertEqual(staged.name, "clipboard.png")
            self.assertTrue(staged.read_bytes().startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
