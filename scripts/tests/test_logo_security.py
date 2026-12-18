import io
import unittest
from unittest.mock import patch

try:
    from scripts import get_team_logos2 as logos
except ModuleNotFoundError as error:
    if error.name != "PIL":
        raise
    raise unittest.SkipTest("Logo tests require Pillow") from error


class LogoTests(unittest.TestCase):
    url = "https://a.espncdn.com/i/logo.png"

    @patch.object(logos.requests, "get")
    def test_origin_and_redirect(self, get):
        for url in ("http://a.espncdn.com/logo", "https://a.espncdn.com.example.org/logo"):
            with self.assertRaises(OSError):
                logos.fetch_image(url)
        get.assert_not_called()
        get.return_value.__enter__.return_value.status_code = 302
        with self.assertRaises(OSError):
            logos.fetch_image(self.url)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch.object(logos.requests, "get")
    def test_size_limits_and_valid_png(self, get):
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [b"x" * 65536] * 129
        with self.assertRaisesRegex(OSError, "8 MiB"):
            logos.fetch_image(self.url)
        for width in (4097, 32):
            buf = io.BytesIO()
            logos.Image.new("RGB", (width, 16)).save(buf, "PNG")
            response.iter_content.return_value = [buf.getvalue()]
            if width > 4096:
                with self.assertRaisesRegex(OSError, "4096"):
                    logos.fetch_image(self.url)
            else:
                self.assertEqual(logos.fetch_image(self.url).size, (32, 16))
