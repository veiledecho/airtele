"""Stage a file, clipboard item, or screenshot using host-native tools."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse


class ContextGrabber:
    def __init__(self, mode: str = "smart", staging_dir: str | Path | None = None) -> None:
        if mode not in {"smart", "screenshot", "clipboard"}:
            raise ValueError("mode must be smart, screenshot, or clipboard")
        self.mode = mode
        self.staging_dir = Path(staging_dir or tempfile.mkdtemp(prefix="airtele-"))
        self.staging_dir.mkdir(parents=True, exist_ok=True)

    def capture(self) -> Path:
        if self.mode != "screenshot":
            selected = self._selected_file()
            if selected:
                return selected
            clipboard = self._clipboard_item()
            if clipboard:
                return clipboard
        if self.mode == "clipboard":
            raise RuntimeError("The clipboard does not contain a file or text")
        return self._screenshot()

    def _run(self, command: list[str], *, binary: bool = False) -> bytes | str | None:
        try:
            result = subprocess.run(
                command,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=12,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode:
            return None
        return result.stdout if binary else result.stdout.decode("utf-8", "replace")

    def _selected_file(self) -> Path | None:
        text = self._clipboard_text()
        if not text:
            return None
        candidates = text.strip().splitlines()
        if candidates and candidates[0].strip().lower() in {"copy", "cut"}:
            candidates = candidates[1:]
        for candidate in candidates:
            candidate = candidate.strip()
            parsed = urlparse(candidate)
            if parsed.scheme == "file":
                candidate = unquote(parsed.path)
            elif "://" in candidate:
                continue
            path = Path(candidate).expanduser()
            if path.is_file():
                return path.resolve()
        return None

    def _clipboard_text(self) -> str | None:
        if shutil.which("wl-paste"):
            result = self._run(["wl-paste", "--no-newline"])
            if isinstance(result, str) and result:
                return result
        try:
            import pyperclip  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            value = pyperclip.paste()
            return value if isinstance(value, str) and value else None
        except pyperclip.PyperclipException:
            return None

    def _clipboard_item(self) -> Path | None:
        if shutil.which("wl-paste"):
            image = self._run(["wl-paste", "--type", "image/png"], binary=True)
            if isinstance(image, bytes) and image:
                return self._write_bytes(image, "clipboard.png")
        text = self._clipboard_text()
        if text:
            return self._write_bytes(text.encode("utf-8"), "clipboard.txt")
        return None

    def _screenshot(self) -> Path:
        screenshot = shutil.which("gnome-screenshot")
        if screenshot:
            output = self.staging_dir / "screenshot.png"
            try:
                subprocess.run(
                    [screenshot, "--file", str(output)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=20,
                )
                if output.is_file() and output.stat().st_size:
                    return output
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError(f"GNOME screenshot failed: {error}") from error
        try:
            import mss  # type: ignore[import-not-found]
            from PIL import Image  # type: ignore[import-not-found]

            with mss.mss() as screen:
                shot = screen.grab(screen.monitors[0])
                output = self.staging_dir / "screenshot.png"
                Image.frombytes("RGB", shot.size, shot.rgb).save(output)
                return output
        except ImportError as error:
            raise RuntimeError(
                "Screenshot capture requires gnome-screenshot, or mss and Pillow"
            ) from error

    def _write_bytes(self, content: bytes, filename: str) -> Path:
        output = self.staging_dir / filename
        output.write_bytes(content)
        return output
