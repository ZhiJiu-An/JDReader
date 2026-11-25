"""浏览器路径探测的单元测试。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import chrome  # noqa: E402


class FindChromeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get(chrome.CHROME_ENV)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop(chrome.CHROME_ENV, None)
        else:
            os.environ[chrome.CHROME_ENV] = self._old

    def test_override_is_used(self) -> None:
        handle = tempfile.NamedTemporaryFile(delete=False)
        handle.close()
        try:
            os.environ[chrome.CHROME_ENV] = handle.name
            self.assertEqual(chrome.find_chrome(), str(Path(handle.name)))
        finally:
            os.unlink(handle.name)

    def test_missing_override_raises_readable_error(self) -> None:
        os.environ[chrome.CHROME_ENV] = "/definitely/not/here/chrome"
        with self.assertRaises(RuntimeError) as ctx:
            chrome.find_chrome()
        self.assertIn(chrome.CHROME_ENV, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
