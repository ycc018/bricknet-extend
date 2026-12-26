"""Do not discard generation failures or alter a replay silently."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


def fake_draw(net, tok, items, seed, *, cap):
    from generators.bricknet import PARAMS

    return [
        dict(
            **item,
            seed=seed,
            slot=slot,
            cap=cap,
            params=PARAMS,
            paid=0,
            tokens=cap,
            truncated=True,
            continuation="incomplete",
        )
        for slot, item in enumerate(items)
    ]


class Fresh(unittest.TestCase):
    def test_keeps_all_failed_generations_and_refuses_changes(self):
        from experiments import fresh_vehicles as study

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "samples.jsonl.gz"
            with patch.object(study, "_draw", fake_draw):
                study.save(data, study.generate(None, None))
            rows = study.read_draws(data)
            self.assertEqual(len(rows), 40)
            self.assertEqual(len(study.PROMPTS), 5)
            self.assertEqual(len({(r["seed"], r["slot"]) for r in rows}), 40)
            out = root / "runs"
            res = study.run(out, data=data)
            self.assertEqual(len(res["skipped"]), 40)
            self.assertEqual(res["summary"]["n"], 0)
            self.assertEqual(res["manifest"]["generated"], 40)
            self.assertEqual(res["summary"]["total_attempts"], 40)
            self.assertEqual(res["summary"]["decode_errors"], {"NO_EOS": 40})
            self.assertEqual(res["summary"]["final_pass"], 0)
            self.assertEqual(res["skipped"][0]["error"], "NO_EOS")
            self.assertEqual(res, study.run(out, data=data, resume=True))
            self.assertIn("修复后通过 0/40", (out / "index.html").read_text(encoding="utf-8"))
            self.assertEqual(len((out / "results.csv").read_text(encoding="utf-8-sig").splitlines()), 41)
            with self.assertRaises(ValueError):
                study.save(data, rows)
            with self.assertRaises(ValueError):
                study.save(root / "partial.gz", rows[:-1])
            with self.assertRaises(ValueError):
                study.save(root / "dup.gz", rows[1:] + rows[-1:])
            with self.assertRaises(ValueError):
                study.save(root / "wrong.gz", [rows[0] | {"base": "bad"}] + rows[1:])

    def test_archive_decodes_without_loading_cuda(self):
        from experiments import fresh_vehicles as study
        from decision.generation import decode

        rows = study.read_draws(study.ARCHIVE)
        self.assertEqual(len(rows), 40)
        self.assertEqual(sum(r["tokens"] for r in rows), 35294)
        self.assertEqual(sum(r["truncated"] for r in rows), 0)
        for raw in rows:
            result = decode(raw, cap=raw["cap"])
            self.assertTrue("ldr" in result or "error" in result)
