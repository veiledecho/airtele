import unittest

from airtele_core.network_sync import AirTeleServer, Peer, request_drop


class NetworkSyncTests(unittest.TestCase):
    def test_authenticated_handoff_saves_file_and_rejects_bad_pin(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "photo.png"
            source.write_text("AirTele payload", encoding="utf-8")
            server = AirTeleServer("correct-horse-42", port=0, discovery_port=0)
            server.stage(source)
            server.start()
            peer = Peer("peer", "source", "Linux", "127.0.0.1", server.port, True, 0)
            try:
                with self.assertRaises(PermissionError):
                    request_drop(peer, "incorrect-pin", root / "rejected")
                saved = request_drop(peer, "correct-horse-42", root / "downloads")
                self.assertEqual(saved.read_text(encoding="utf-8"), "AirTele payload")
                self.assertEqual(saved.name, "photo.png")
            finally:
                server.close()


if __name__ == "__main__":
    unittest.main()
