"""Decision-to-render handoff. Synthetic reports exercise selection, never certify a real car."""

import base64
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from test_decision_contract import MODELS, complete

from decision.contract import read
from pipeline.cli import main
from pipeline.controller import Engine, Limits
from pipeline.files import load, save
from pipeline.runtime import drive

GOOD = (MODELS / "two-axles-tyres.ldr").read_text(encoding="utf-8")
BLUE = GOOD.replace("\n1 4 ", "\n1 1 ")


def report(q, **states):
    r = complete(q, **states)
    if q["schema_version"] == "0.1":
        r["unsupported"] = []
    return r


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "双轴 车"
        self.out.mkdir()

    def batch(self, *models, target=1, legacy=False):
        e = Engine(
            "run",
            "red car",
            preferences=None if legacy else {"body_color": {"value": "red"}},
            limits=Limits(external_first=True, target=target, trials=0),
        )
        for text in models:
            e.add("sample", text)
        requests = e.run()["requests"]
        return e, requests

    def selected(self, **kwargs):
        e, (q,) = self.batch(GOOD, **kwargs)
        self.assertTrue(e.receive(report(q)))
        self.assertEqual(e.run()["status"], "DELIVERED")
        save(self.out, e)
        return e

    def cli(self, *args, success=True):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            code = main(list(map(str, args)))
        self.assertEqual(code, 0 if success else 2, stream.getvalue())
        return stream.getvalue()

    def rows(self):
        return read(self.out / "display.json")["items"]

    def test_unconfigured_delivery_links_the_exact_winner_but_no_image(self):
        e, (q1, q2) = self.batch(BLUE, GOOD)
        e.receive(report(q1, body_color="FAIL"))
        e.receive(report(q2))
        result = drive(e, self.out)
        self.assertEqual(result["accepted"][0]["candidate_id"], "C02")
        self.assertIn("display", result, "Final selection requires a separate presentation record")
        (item,) = result["display"]
        self.assertEqual(self.rows(), result["display"])
        self.assertEqual(read(self.out / "decision.json")["display"], self.rows())
        self.assertEqual(item["status"], "PENDING")
        self.assertEqual(item["quality"], "high")
        self.assertIsNone(item["image_path"])
        self.assertEqual(item["model_path"], "C02/v1/model.ldr")
        for field in ("version", "candidate_id", "request_id"):
            self.assertEqual(item[field], q2[field])
        self.assertEqual((self.out / item["model_path"]).read_text(encoding="utf-8"), GOOD)
        self.assertIn("待渲染", (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(read(self.out / "reports/run-R0002.json"), report(q2))
        self.assertFalse((self.out / "display").exists())

    def test_no_final_handoff_on_pending_evidence_failure_or_partial_target(self):
        for condition in ("FAIL", "UNKNOWN", "SKIPPED", "unsupported", "partial"):
            with self.subTest(condition=condition):
                task = self.out / condition
                e, (q,) = self.batch(GOOD, target=2 if condition == "partial" else 1)
                r = report(q, retention="PASS" if condition in ("partial", "unsupported") else condition)
                if condition == "unsupported":
                    r["results"] = [row for row in r["results"] if row["check"] != "retention"]
                    r["unsupported"] = ["retention"]
                self.assertTrue(e.receive(r))
                e.run()
                save(task, e)
                self.assertEqual(e.result()["status"], "STOPPED")
                self.assertFalse((task / "display.json").exists())

    def test_only_full_selection_after_a_recheck_gets_the_new_request(self):
        e, (old,) = self.batch(GOOD)
        e.receive(report(old, retention="UNKNOWN"))
        self.assertEqual(drive(e, self.out)["status"], "STOPPED")
        self.assertFalse((self.out / "display.json").exists())
        e.recheck("C01", "measurement")
        (q,) = e.run()["requests"]
        self.assertFalse(e.receive(report(old)))
        e.receive(report(q))
        result = drive(e, self.out)
        self.assertIn("display", result)
        (item,) = result["display"]
        self.assertEqual((item["request_id"], item["version"]), (q["request_id"], 1))

    def test_winner_only_is_rendered_once_and_ready_survives_resume(self):
        e, (first, second) = self.batch(BLUE, GOOD)
        e.receive(report(first, body_color="FAIL"))
        e.receive(report(second))
        renderer = Capture(self.out)
        before = dict(e.used)
        delivered = drive(e, self.out, renderer=renderer)
        self.assertEqual(delivered["status"], "DELIVERED")
        self.assertEqual(renderer.inputs, [(GOOD, "high")])
        (item,) = self.rows()
        self.assertEqual(item["candidate_id"], "C02")
        self.assertEqual(item["status"], "READY")
        self.assertEqual((self.out / item["image_path"]).read_bytes(), PNG)
        self.assertIn(item["image_path"], (self.out / "README.md").read_text(encoding="utf-8"))
        again = drive(load(self.out), self.out, renderer=renderer)
        self.assertEqual(again["display"], delivered["display"])
        self.assertEqual(len(renderer.inputs), 1)
        self.assertEqual(before["checks"], again["used"]["checks"])
        self.cli("resume", self.out, "--compare")
        self.assertEqual(self.rows(), delivered["display"])
        self.assertEqual(read(self.out / "decision.json")["display"], delivered["display"])

    def test_never_renders_if_target_incomplete_or_no_verified_winner(self):
        runner = Capture(self.out)
        for name in ("FAIL", "SKIPPED", "UNKNOWN", "partial"):
            e, (q,) = self.batch(GOOD, target=2 if name == "partial" else 1)
            e.receive(report(q, straight_roll="PASS" if name == "partial" else name))
            result = drive(e, self.out / name, renderer=runner)
            self.assertFalse(result.get("display"))
        self.assertEqual(runner.inputs, [])

    def test_failed_attempt_isolated_and_only_explicitly_retried(self):
        from pipeline.display import present

        engine = self.selected()
        runner = Capture(self.out)
        runner.mode = "empty"
        originals = {f: f.read_bytes() for f in self.out.rglob("*") if f.is_file()}
        status = present(self.out, engine, renderer=runner)
        self.assertEqual(status["status"], "DELIVERED")
        (failed,) = self.rows()
        self.assertEqual(failed["status"], "FAILED")
        self.assertIsNone(failed["image_path"])
        self.assertIn("error", failed)
        runner.mode = "ok"
        self.assertEqual(present(self.out, engine, renderer=runner)["display"], [failed])
        self.assertEqual(len(runner.inputs), 1)
        present(self.out, engine, renderer=runner, retry=True)
        (ready,) = self.rows()
        self.assertEqual(ready["status"], "READY")
        self.assertEqual(len(set(runner.dirs)), 2)
        runner.mode = "missing"
        present(self.out, engine, renderer=runner, retry=True, force=True)
        (missing,) = self.rows()
        self.assertEqual(missing["status"], "FAILED")
        self.assertIsNone(missing["image_path"])
        self.assertNotIn(ready["image_path"], (self.out / "README.md").read_text(encoding="utf-8"))
        for f, content in originals.items():
            if f.name not in ("decision.json", "README.md"):
                self.assertEqual(f.read_bytes(), content)

    def test_reject_bad_report_or_changed_input_before_dispatch(self):
        from pipeline.display import present

        e = self.selected()
        renderer = Capture(self.out)
        path = self.out / "reports/run-R0001.json"
        r = read(path)
        for altered in [
            dict(r, version=2),
            dict(r, candidate_id="C02"),
            dict(r, request_id="old"),
            dict(r, results=r["results"][:-1]),
            dict(r, results=r["results"] + [r["results"][0]]),
        ]:
            path.write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaises(ValueError):
                present(self.out, e, renderer=renderer)
        save(self.out, e)
        for file in ["accepted/C01-v1.ldr", "C01/v1/model.ldr", "requests/run-R0001.json"]:
            (self.out / file).write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                present(self.out, e, renderer=renderer)
            save(self.out, e)
        self.assertFalse(renderer.inputs)

    def test_only_changed_version_renders_and_legacy_paths_resolve(self):
        e, (old,) = self.batch(BLUE, legacy=True)
        e.receive(report(old, rotation="FAIL"))
        e.pool.revise("C01", 1, GOOD, None, "LOCAL_REPAIR")
        (q,) = e.run()["requests"]
        e.receive(report(q))
        runner = Capture(self.out)
        result = drive(e, self.out, renderer=runner)
        self.assertEqual(runner.inputs, [(GOOD, "high")])
        (row,) = result["display"]
        self.assertEqual((row["version"], row["request_id"]), (2, q["request_id"]))

    def test_multiple_final_versions_have_separate_independent_outputs(self):
        e, qs = self.batch(GOOD, BLUE, target=2)
        for q in qs:
            e.receive(report(q))
        renderer = Capture(self.out)
        drive(e, self.out, renderer=renderer)
        self.assertEqual(renderer.inputs, [(GOOD, "high"), (BLUE, "high")])
        self.assertEqual(len(set(renderer.dirs)), 2)
        self.assertEqual(len({x["image_path"] for x in self.rows()}), 2)

    def test_rendered_file_must_belong_to_this_job(self):
        from pipeline.display import present

        e = self.selected()
        renderer = Capture(self.out)
        for mode in ("outside", "invalid"):
            renderer.mode = mode
            (entry,) = present(self.out, e, renderer=renderer, retry=True)["display"]
            self.assertEqual(entry["status"], "FAILED")
            self.assertIsNone(entry["image_path"])

    def test_render_command_isolated_subprocess_and_retry_without_running_search(self):
        self.selected()
        original = (self.out / "state.json").read_bytes()
        package = self.root / "test_team.py"
        package.write_text(
            "import sys\nprint('灯光未初始化', file=sys.stderr)\nraise SystemExit(7)\n", encoding="utf-8"
        )
        import os
        from unittest.mock import patch

        directory = str(self.root)
        with patch.dict(os.environ, {"PYTHONPATH": directory}):
            args = ("render", self.out, "--renderer", "test_team", "--render-python", sys.executable)
            self.cli(*args, success=False)
            (failed,) = self.rows()
            self.assertEqual(failed["status"], "FAILED")
            self.assertIsNone(failed["image_path"])
            self.assertIn("灯光未初始化", failed["stderr"])
            self.assertEqual(failed["exit_code"], 7)
            self.assertEqual(read(self.out / "decision.json")["status"], "DELIVERED")
            package.write_text(
                "import sys\nfrom pathlib import Path\n"
                "model=sys.argv[1]\n"
                "options=dict(zip(sys.argv[2::2],sys.argv[3::2]))\n"
                "directory=options['--output']\n"
                "assert options['--quality'] in ('high','standard') and options['--views']=='perspective'\n"
                "assert Path(model).parent==Path(directory) and Path(model).is_file()\n"
                f"Path(directory,'perspective.png').write_bytes({PNG!r})\n",
                encoding="utf-8",
            )
            self.cli(*args)
            (ready,) = self.rows()
            self.assertEqual(ready["status"], "READY")
            self.assertNotEqual(ready["job"], failed["job"])
            self.cli(*args)
            self.assertEqual(self.rows(), [ready])
            self.assertEqual((self.out / "state.json").read_bytes(), original)
            self.assertEqual(len(list((self.out / "display/run-R0001").glob("high-*"))), 2)
            old = read(self.out / "decision.json")
            self.cli(
                "preview",
                self.out,
                "--candidate",
                "C01",
                "--renderer",
                "test_team",
                "--render-python",
                sys.executable,
            )
            (preview,) = list((self.out / "previews").rglob("preview.json"))
            data = read(preview)
            self.assertEqual(data["quality"], "standard")
            self.assertTrue((self.out / data["image_path"]).is_file())
            self.assertEqual(read(self.out / "decision.json"), old)

    def test_cli_render_requires_a_delivered_task_and_valid_source_reports(self):
        e, (q,) = self.batch(GOOD)
        e.receive(report(q, rotation="UNKNOWN"))
        e.run()
        save(self.out, e)
        self.cli("render", self.out, "--renderer", "unknown_backend", success=False)
        self.assertFalse((self.out / "display.json").exists())
        self.selected()
        (self.out / "reports/run-R0001.json").write_text("{}", encoding="utf-8")
        self.cli("render", self.out, "--renderer", "unknown_backend", success=False)
        self.assertFalse((self.out / "display.json").exists())

    def test_cli_missing_render_environment_does_not_change_eligibility(self):
        from pipeline.cli import parser

        self.assertIn("render", parser().format_help())
        out = self.root / "missing interpreter"
        text = self.cli(
            "run",
            MODELS / "two-axles-tyres.ldr",
            "--out",
            out,
            "--render",
            "--render-python",
            self.root / "missing",
            "--no-visual",
        )
        self.assertIn("DELIVERED", text)
        self.assertIn("渲染失败", text)
        self.assertEqual(read(out / "display.json")["items"][0]["status"], "FAILED")
        self.assertTrue((out / "accepted/C01-v1.ldr").is_file())
        self.assertEqual(read(out / "decision.json")["used"]["checks"], 1)

    def test_preview_does_not_promote_a_failed_car(self):
        from pipeline.display import preview

        e, (q,) = self.batch(GOOD)
        e.receive(report(q, stability="FAIL"))
        e.run()
        save(self.out, e)
        runner = Capture(self.out)
        item = preview(self.out, e, "C01", renderer=runner)
        self.assertEqual(item["quality"], "standard")
        self.assertEqual(item["status"], "READY")
        self.assertFalse((self.out / "display.json").exists())
        self.assertFalse((self.out / "accepted").exists())
        self.assertEqual(read(self.out / "decision.json")["status"], "STOPPED")
        with self.assertRaises(ValueError):
            preview(self.out, e, "../other", renderer=runner)
        self.assertEqual(len(runner.inputs), 1)

    def test_explicit_timeout_is_reported_without_changing_selection(self):
        import os
        from unittest.mock import patch

        self.selected()
        package = self.root / "slow_team.py"
        package.write_text("from time import sleep\nsleep(12)\n", encoding="utf-8")
        with patch.dict(os.environ, {"PYTHONPATH": str(self.root)}):
            self.cli("render", self.out, "--renderer", "slow_team", "--render-timeout", "1", success=False)
        (item,) = self.rows()
        self.assertEqual(item["status"], "FAILED")
        self.assertIn("TimeoutExpired", item["error"])
        self.assertEqual(load(self.out).result()["status"], "DELIVERED")

    def test_concurrent_render_cannot_race_the_same_final_request(self):
        from pipeline.display import present

        e = self.selected()
        inner = Capture(self.out)
        seen = []

        def outer(model, directory, quality):
            try:
                present(self.out, e, renderer=inner, retry=True)
            except ValueError as err:
                seen.append(str(err))
            image = directory / "outer.png"
            image.write_bytes(PNG)
            return image

        outer.name = "first"
        result = present(self.out, e, renderer=outer)
        self.assertFalse(inner.inputs)
        self.assertTrue(seen)
        self.assertEqual(result["display"][0]["renderer"], "first")
        self.assertEqual(result["display"][0]["status"], "READY")

    def test_resume_cannot_rewrite_a_tampered_report_or_accepted_model_before_render(self):
        self.selected()
        for name in ("reports/run-R0001.json", "accepted/C01-v1.ldr"):
            path = self.out / name
            content = path.read_bytes()
            path.write_bytes(b"{}")
            self.cli("resume", self.out, "--renderer", "test_missing", success=False)
            self.assertEqual(path.read_bytes(), b"{}")
            self.assertFalse((self.out / "display").exists())
            path.write_bytes(content)

    def test_rendered_image_integrity_and_recovery(self):
        from pipeline.display import present

        e = self.selected()
        renderer = Capture(self.out)
        (entry,) = present(self.out, e, renderer=renderer)["display"]
        image = self.out / entry["image_path"]
        image.write_bytes(b"replaced")
        (lost,) = present(self.out, e, renderer=renderer)["display"]
        self.assertIsNone(lost["image_path"])
        self.assertEqual(lost["status"], "FAILED")
        self.assertEqual(len(renderer.inputs), 1)
        (new,) = present(self.out, e, renderer=renderer, retry=True)["display"]
        self.assertEqual(new["status"], "READY")
        self.assertNotEqual(new["image_path"], entry["image_path"])

    def test_stale_scene_or_new_model_cannot_reuse_old_render(self):
        from pipeline.display import present

        e = self.selected()
        renderer = Capture(self.out)
        (old,) = present(self.out, e, renderer=renderer)["display"]
        different, (q,) = self.batch(BLUE)
        different.receive(report(q))
        different.run()
        save(self.out, different)
        (fresh,) = present(self.out, different)["display"]
        self.assertEqual(fresh["status"], "PENDING")
        self.assertIsNone(fresh["image_path"])
        self.assertNotEqual(fresh["model_sha256"], old["model_sha256"])

    def test_strict_final_consent_does_not_render_a_changed_version_after_selection(self):
        from pipeline.display import present

        e = self.selected()
        runner = Capture(self.out)
        e.state["accepted"][0]["version"] = 999
        with self.assertRaises(ValueError):
            present(self.out, e, renderer=runner)
        self.assertFalse(runner.inputs)

    def test_simple_function_adapter_and_single_validated_link(self):
        from pipeline.display import present

        e = self.selected()
        runner = Capture(self.out)

        def renderer(model, directory, quality):
            return runner(model, directory, quality)

        (done,) = present(self.out, e, renderer=renderer)["display"]
        self.assertEqual(done["status"], "READY")
        self.assertEqual(done["renderer"], "renderer")
        self.assertEqual(present(self.out, e)["display"], [done])
        (self.out / "display.json").write_text("{", encoding="utf-8")
        (bad,) = present(self.out, e, renderer=renderer)["display"]
        self.assertEqual(bad["status"], "FAILED")
        self.assertIsNone(bad["image_path"])
        self.assertEqual(len(runner.inputs), 1)
        self.assertEqual(present(self.out, e, renderer=renderer, retry=True)["display"][0]["status"], "READY")

    def test_incomplete_or_misbound_image_metadata_is_not_published(self):
        from pipeline.display import present

        e = self.selected()
        renderer = Capture(self.out)
        (ready,) = present(self.out, e, renderer=renderer)["display"]
        for bad in (dict(ready, job="display/wrong"), {k: v for k, v in ready.items() if k != "width"}):
            (self.out / "display.json").write_text(json.dumps({"items": [bad]}), encoding="utf-8")
            (entry,) = present(self.out, e, renderer=renderer)["display"]
            self.assertEqual(entry["status"], "FAILED")
            self.assertIsNone(entry["image_path"])
            self.assertNotIn(ready["image_path"], (self.out / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(len(renderer.inputs), 1)

    def test_changed_files_during_render_cannot_receive_a_ready_link(self):
        from pipeline.display import present

        e = self.selected()
        runner = Capture(self.out)
        for name in ("C01/v1/model.ldr", "accepted/C01-v1.ldr", "reports/run-R0001.json"):
            path = self.out / name
            original = path.read_bytes()

            def changed(model, directory, quality):
                image = runner(model, directory, quality)
                path.write_bytes(b"changed")
                return image

            try:
                result = present(self.out, e, renderer=changed, retry=True, force=True)
                self.assertEqual(result["status"], "DELIVERED")
                (item,) = result["display"]
                self.assertEqual(item["status"], "FAILED")
                self.assertIsNone(item["image_path"])
                self.assertNotIn("高清图](", (self.out / "README.md").read_text(encoding="utf-8"))
            finally:
                path.write_bytes(original)

    def test_success_exit_without_image_preserves_renderer_diagnostics(self):
        import os
        from unittest.mock import patch

        self.selected()
        package = self.root / "broken_export.py"
        package.write_text("import sys\nprint('未导出文件',file=sys.stderr)\n", encoding="utf-8")
        with patch.dict(os.environ, {"PYTHONPATH": str(self.root)}):
            stdout = self.cli("render", self.out, "--renderer", "broken_export", success=False)
        (item,) = self.rows()
        self.assertEqual(item["status"], "FAILED")
        self.assertIn("未导出文件", item["stderr"])
        self.assertIsNone(item["image_path"])
        self.assertIn("开始渲染", stdout)

    def test_comparison_export_keeps_newer_image_and_does_not_overwrite_evidence(self):
        from unittest.mock import patch

        from pipeline.display import present

        e = self.selected()
        present(self.out, e)
        runner = Capture(self.out)

        def export(engine, folder):
            present(folder, load(folder), renderer=runner, retry=True)
            return []

        with patch("pipeline.compare.emit", side_effect=export):
            self.cli("resume", self.out, "--compare")
        self.assertEqual(len(runner.inputs), 1)
        self.assertEqual(self.rows()[0]["status"], "READY")
        self.assertEqual(read(self.out / "decision.json")["display"], self.rows())
        self.assertIn(self.rows()[0]["image_path"], (self.out / "README.md").read_text(encoding="utf-8"))

    def test_v02_renderer_defaults_to_isolated_environment_and_user_selected_views(self):
        from pipeline.cli import parser
        from pipeline.renderers import ROOT, resolve

        for command in (
            ("render", self.out),
            ("preview", self.out, "--candidate", "C01"),
            ("run", "--render"),
            ("resume", self.out, "--render"),
        ):
            backend = resolve(parser().parse_args(list(map(str, command))))
            self.assertEqual(backend.name, "renderer")
            self.assertTrue(backend.python.is_relative_to(ROOT / ".bricknet-render-env"))
            self.assertEqual(
                (backend.device, backend.views, backend.background), ("cpu", "perspective", "studio")
            )
        self.assertIsNone(resolve(parser().parse_args(["run"])))

    def test_v02_full_view_set_and_editable_scene_must_be_current_and_complete(self):
        import os
        from unittest.mock import patch

        self.selected()
        package = self.root / "six_cameras.py"
        package.write_text(
            "import sys,os\nfrom pathlib import Path\n"
            "q=dict(zip(sys.argv[2::2],sys.argv[3::2]))\n"
            "out=Path(q['--output'])\n"
            "assert Path(sys.argv[1])==out/'model.ldr'\n"
            "assert q['--views']=='all' and q['--background']=='transparent' and q['--device']=='gpu'\n"
            "assert q['--quality'] in ['standard','high']\n"
            "for name in ['perspective','front','rear','left','right','top']:\n"
            f"    if name!=os.environ.get('SKIP_VIEW'): (out/(name+'.png')).write_bytes({PNG!r})\n"
            "(out/'model.blend').write_bytes(b'example')\n",
            encoding="utf-8",
        )
        opts = (
            "--renderer",
            "six_cameras",
            "--render-views",
            "all",
            "--render-background",
            "transparent",
            "--render-device",
            "GPU",
            "--render-python",
            sys.executable,
        )
        with patch.dict(os.environ, {"PYTHONPATH": str(self.root), "SKIP_VIEW": "rear"}):
            self.cli("render", self.out, *opts, success=False)
            (bad,) = self.rows()
            self.assertIn("rear", bad["error"])
            self.assertIsNone(bad["image_path"])
            self.assertNotIn("view_paths", bad)
            self.assertNotIn("scene_path", bad)
            os.environ["SKIP_VIEW"] = ""
            self.cli("render", self.out, *opts)
            (good,) = self.rows()
            self.assertEqual(good["quality"], "high")
            self.assertEqual(good["status"], "READY")
            self.assertEqual(good["view_paths"]["perspective"], good["image_path"])
            self.assertEqual(
                set(good["view_paths"]), {"perspective", "front", "rear", "left", "right", "top"}
            )
            self.assertEqual(good["scene_path"], good["job"] + "/model.blend")
            summary = (self.out / "README.md").read_text(encoding="utf-8")
            for p in [*good["view_paths"].values(), good["scene_path"]]:
                self.assertIn(p, summary)
            self.cli("resume", self.out)
            self.assertEqual(self.rows(), [good])
            self.cli("preview", self.out, "--candidate", "C01", *opts)
            view = read(next((self.out / "previews").rglob("preview.json")))
            self.assertEqual(view["quality"], "standard")
            self.assertEqual(len(view["view_paths"]), 6)
            self.assertIn("model.blend", view["scene_path"])
            for delete_scene in (False, True):
                name = good["scene_path"] if delete_scene else good["view_paths"]["top"]
                (self.out / name).write_bytes(b"another file")
                self.cli("resume", self.out)
                (lost,) = self.rows()
                self.assertEqual(lost["status"], "FAILED")
                self.assertIsNone(lost["image_path"])
                self.cli("render", self.out, *opts)
                (good,) = self.rows()
                self.assertEqual(good["status"], "READY")

    def test_v02_without_scene_and_wrong_dimensions_are_not_deliverable_images(self):
        from unittest.mock import patch

        from pipeline.display import present
        from pipeline.renderers import Renderer

        e = self.selected()
        backend = Renderer("renderer", Path(sys.executable))

        def export(args, directory, timeout, **kwargs):
            self.assertEqual(args[1:4], ["-B", "-m", "renderer"])
            self.assertEqual(args[args.index("--quality") + 1], "high")
            self.assertEqual(args[args.index("--views") + 1], "perspective")
            (directory / "perspective.png").write_bytes(PNG)
            if with_scene:
                (directory / "model.blend").write_bytes(b"example")

        with patch("pipeline.renderers.run_process", side_effect=export):
            for with_scene, fragment in ((False, "model.blend"), (True, "3840")):
                result = present(self.out, e, renderer=backend, retry=True)
                (entry,) = result["display"]
                self.assertEqual(entry["status"], "FAILED")
                self.assertIn(fragment, entry["error"])
                self.assertIsNone(entry["image_path"])
                self.assertEqual(result["status"], "DELIVERED")

    def test_final_images_and_diagnostics_are_bound_to_their_job(self):
        from pipeline.display import present
        from pipeline.renderers import Renderer

        e = self.selected()

        def fail(model, directory, quality):
            raise ValueError("sample failure")

        broken = present(self.out, e, renderer=fail)["display"][0]
        self.assertIsNone(broken["image_path"])
        self.assertEqual(read(self.out / broken["job"] / "render.json"), broken)
        self.assertEqual(read(self.out / broken["job"] / "render.json")["status"], "FAILED")
        backend = Renderer("missing_renderer", self.root / "missing.exe")
        second = present(self.out, e, renderer=backend, retry=True)["display"][0]
        self.assertNotEqual(second["job"], broken["job"])
        self.assertEqual(read(self.out / broken["job"] / "render.json"), broken)
        renderer = Capture(self.out)
        ready = present(self.out, e, renderer=renderer, retry=True)["display"][0]
        self.assertEqual(read(self.out / ready["job"] / "render.json"), ready)
        bad = dict(ready, job=broken["job"], image_path=broken["job"] + "/perspective.png")
        (self.out / bad["image_path"]).write_bytes(PNG)
        (self.out / "display.json").write_text(json.dumps({"items": [bad]}), encoding="utf-8")
        lost = present(self.out, e)["display"][0]
        self.assertIsNone(lost["image_path"])
        self.assertEqual(lost["status"], "FAILED")

    def test_corrupt_png_with_valid_dimensions_does_not_get_displayed(self):
        from pipeline.display import present

        e = self.selected()

        def cut(model, directory, quality):
            out = directory / "perspective.png"
            out.write_bytes(PNG[:-12])
            return out

        item = present(self.out, e, renderer=cut)["display"][0]
        self.assertEqual(item["status"], "FAILED")
        self.assertIsNone(item["image_path"])


# Small valid PNG used solely to exercise file handoff without requiring a Blender installation.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class Capture:
    name = "test"
    mode = "ok"

    def __init__(self, root):
        self.inputs = []
        self.dirs = []
        self.root = root

    def __call__(self, model, directory, quality):
        self.inputs.append((model.read_text(encoding="utf-8"), quality))
        self.dirs.append(directory)
        assert model.is_absolute() and directory.is_absolute()
        assert (self.root / "state.json").is_file()
        if quality == "high":
            assert (self.root / "accepted").is_dir()
        assert not list(directory.glob("*.png"))
        image = (self.root if self.mode == "outside" else directory) / "perspective.png"
        if self.mode == "missing":
            return image
        image.write_bytes({"empty": b"", "invalid": b"not PNG"}.get(self.mode, PNG))
        return image
