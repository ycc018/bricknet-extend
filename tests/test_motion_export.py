"""Playback is sampled from the actual roll test, with a static model kept separately."""

import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation

from pipeline.controller import Engine, Limits
from pipeline.runtime import drive
from verifier import verify

TYRES = (Path(__file__).parent / "models/two-axles-tyres.ldr").read_text(encoding="utf8")


def unpack(data):
    size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + size])
    binary = data[28 + size :]

    def array(index):
        acc = doc["accessors"][index]
        offset = doc["bufferViews"][acc["bufferView"]]["byteOffset"]
        width = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc["type"]]
        return np.frombuffer(binary, dtype="<f4", offset=offset, count=width * acc["count"]).reshape(
            -1, width
        )

    return doc, array


class Motion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = verify(TYRES, roll=True)
        cls.stats, *cls.wheels = cls.report["checks"]["straight_roll"]["evidence"]

    def test_capture_preserves_measured_displacement_and_spin(self):
        m = self.stats["trajectory"]
        self.assertGreaterEqual(len(m["frames"]), 16)
        self.assertLessEqual(len(m["frames"]), 61)
        self.assertEqual(sorted(i for group in m["groups"] for i in group["parts"]), list(range(15)))
        self.assertEqual(len(m["groups"]), 3)
        times = [f["t"] for f in m["frames"]]
        self.assertTrue(np.all(np.diff(times) > 0))
        self.assertEqual(times[0], 0)
        self.assertAlmostEqual(times[-1], self.stats["elapsed_s"])
        frames = np.array([x["poses"] for x in m["frames"]])
        self.assertEqual(frames.shape, (len(times), 3, 7))
        delta = frames[-1, 0, :3] - frames[0, 0, :3]
        self.assertAlmostEqual(float(delta @ self.stats["forward"]), self.stats["distance_ldu"], places=4)
        for k, group in enumerate(m["groups"][1:], start=1):
            body = Rotation.from_quat(frames[:, 0, 3:])
            link = Rotation.from_quat(frames[:, k, 3:])
            relative = body.inv() * link
            spin = np.sum((relative[1:] * relative[:-1].inv()).magnitude())
            wheel = next(row for row in self.wheels if row["target_id"] == "axis_" + str(k - 1))
            self.assertAlmostEqual(np.degrees(spin), wheel["rotation_deg"], delta=0.05)

    def test_no_made_up_motion_when_skipped(self):
        broken = TYRES.replace("3700.dat", "32064b.dat", 1)
        roll = verify(broken, roll=True)["checks"]["straight_roll"]
        self.assertEqual(roll["status"], "SKIPPED")
        self.assertFalse(any("trajectory" in x for x in roll["evidence"]))

    def test_portable_animation_channels_match_raw_simulation(self):
        from pipeline.geometry import vehicle_geometry

        m = self.stats["trajectory"]
        model = vehicle_geometry(TYRES, motion=m)
        doc, read = unpack(model)
        base = doc["scenes"][0]["nodes"]
        self.assertEqual(len(base), 3)
        self.assertEqual(len(set(j for n in base for j in doc["nodes"][n]["children"])), 15)
        (animation,) = doc["animations"]
        self.assertEqual(len(animation["channels"]), 6)
        samples = {}
        for ch in animation["channels"]:
            track = animation["samplers"][ch["sampler"]]
            times = read(track["input"])[:, 0]
            self.assertAlmostEqual(times[-1], self.stats["elapsed_s"])
            samples[ch["target"]["node"], ch["target"]["path"]] = read(track["output"])
        offset = np.array(doc["extras"]["center"])
        for i, n in enumerate(base):
            rot = samples[n, "rotation"]
            pos = samples[n, "translation"]
            self.assertTrue((np.linalg.norm(rot, axis=1) > 0.9999).all())
            self.assertTrue(((rot[1:] * rot[:-1]).sum(axis=1) > 0).all())
            begin = np.array(m["groups"][i]["origin"]) * [0.0004, -0.0004, -0.0004] - offset
            raw = np.array([f["poses"][i][:3] for f in m["frames"]])
            composed = Rotation.from_quat(rot).apply(begin) + pos
            np.testing.assert_allclose(composed, raw * [0.0004, -0.0004, -0.0004] - offset, atol=1e-6)

    def test_corrupt_or_partial_track_cannot_break_static_output(self):
        from pipeline.geometry import vehicle_geometry
        from copy import deepcopy

        m = deepcopy(self.stats["trajectory"])
        m["groups"][1]["parts"].append(m["groups"][0]["parts"][0])
        with self.assertRaises(ValueError):
            vehicle_geometry(TYRES, motion=m)

    def test_dashboard_does_not_rerun_physics(self):
        from pipeline.dashboard import publish

        with TemporaryDirectory() as d:
            folder = Path(d)
            e = Engine("live", "A car", limits=Limits(external_first=True), preferences={})
            e.add("source", TYRES)
            drive(e, folder)
            with patch("verifier.gravity.p.stepSimulation", side_effect=AssertionError()):
                page = publish(folder).read_text(encoding="utf-8")
            self.assertTrue("accepted/C01-v1-roll.glb" in page)
            self.assertTrue("推行回放" in page)
            static, _ = unpack((folder / "accepted/C01-v1.glb").read_bytes())
            moving, _ = unpack((folder / "accepted/C01-v1-roll.glb").read_bytes())
            self.assertNotIn("animations", static)
            self.assertIn("animations", moving)
