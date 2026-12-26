"""Keep the same mesh library when Windows Bullet cannot open a Unicode path."""

import os
import unittest
from pathlib import Path
from subprocess import run
import sys


class MeshPaths(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "specific to Windows Bullet")
    def test_unicode_absolute_library_in_shared_project_directory(self):
        root = Path(__file__).resolve().parents[1]
        library = Path(os.environ.get("BRICKNET_DATA", ".bricknet-data")).resolve()
        if library.drive != root.drive or library.as_posix().isascii() or not os.path.relpath(library, root).isascii():
            self.skipTest("Requires a common Unicode parent and ASCII relative mesh path")
        # Fresh process: Bullet caches shape ids, so calling verify twice can hide an open failure.
        r = run([sys.executable, "-B", "-c", """
import os
from pathlib import Path
from verifier import verify
before = os.environ['BRICKNET_DATA']
r = verify(Path('tests/models/two-axles-tyres.ldr').read_text(), required_wheels=4)
assert r['status'] == 'PASS', r['checks']
assert before == os.environ['BRICKNET_DATA']
"""], cwd=root, env=dict(os.environ, BRICKNET_DATA=str(library)), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-800:])
