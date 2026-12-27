import asyncio
import io
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

try:
    from scripts import apple_tv
except ModuleNotFoundError as error:
    if error.name != "pyatv":
        raise
    raise unittest.SkipTest("Apple TV support is optional")


class AppleMusicTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.song = SimpleNamespace(device_state=SimpleNamespace(name="Paused"),
                                    title="Track", artist="Artist", album="Album",
                                    content_identifier=None, position=15, total_time=120)
        self.app = SimpleNamespace(name="Music", identifier="com.apple.TVMusic")

    def test_detection(self):
        self.assertEqual(apple_tv.music_info(self.song, self.app),
                         dict(artist="Artist", album="Album", position=15, duration=120))
        self.song.position = None
        self.assertNotIn("duration", apple_tv.music_info(self.song, self.app))
        video = SimpleNamespace(name="TV", identifier="com.apple.tv")
        self.assertIsNone(apple_tv.music_info(self.song, video))
        self.assertIsNone(apple_tv.music_info(self.song, None))
        self.song.device_state.name = "Idle"
        self.assertIsNone(apple_tv.music_info(self.song, self.app))

    def test_heic_cover(self):
        try:
            import pillow_heif
        except ImportError:
            self.skipTest("HEIC artwork requires pillow-heif")
        data = Path(__file__).with_name("red.heic").read_bytes()
        pixels = bytes.fromhex(apple_tv.cover_pixels(data))
        self.assertEqual(len(pixels), 32 * 32 * 3)
        self.assertGreater(pixels[0], 200)

    async def test_artwork(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Artwork requires Pillow")
        data = io.BytesIO()
        Image.new("RGB", (64, 96), "#123456").save(data, "PNG")
        art = SimpleNamespace(bytes=data.getvalue())
        metadata = SimpleNamespace(artwork=AsyncMock(side_effect=[art, None, art]))
        cache = apple_tv.AlbumCover()
        self.song.content_identifier = "track"
        self.assertEqual(cache.current(metadata, self.song), "")
        await asyncio.wait_for(cache.task, timeout=5)
        for _ in range(2):
            self.assertEqual(cache.current(metadata, self.song), "123456" * 1024)
        self.assertEqual(metadata.artwork.await_count, 1)
        self.song.title = "Another track"
        self.assertEqual(cache.current(metadata, self.song), "")
        await asyncio.wait_for(cache.task, timeout=10)
        self.assertEqual(cache.current(metadata, self.song), "123456" * 1024)
        self.assertEqual(metadata.artwork.await_count, 3)
