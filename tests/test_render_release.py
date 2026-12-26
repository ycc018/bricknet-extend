"""Release the local networks only for a final GPU render."""

import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from generators import resolve
from pipeline.controller import Engine
from pipeline.renderers import Renderer, prepare_device
from pathlib import Path


class RenderRelease(unittest.TestCase):
    def test_cpu_and_unfinished_tasks_do_not_touch_networks(self):
        for rendering, state in [(None, "DELIVERED"), ("cpu", "DELIVERED"), ("gpu", "WAITING")]:
            e = Engine("active", "A red car", sampler=resolve("hybrid"))
            e.state["status"] = state
            e.sampler.network = sentinel = object()
            renderer = Renderer("renderer", Path("python"), device=rendering) if rendering else None
            prepare_device(e, renderer)
            self.assertIs(e.sampler.network, sentinel)

    def test_closed_task_drops_only_builtin_models_and_preserves_snapshot(self):
        for generator in ("bricknet", "hybrid", "builder"):
            e = Engine("release", "A red car", sampler=resolve(generator))
            e.state["status"] = "DELIVERED"
            e.sampler.network = original = object()
            before = e.snapshot()
            cuda = Mock()
            cuda.is_initialized.return_value = True
            siglip = Mock()
            with patch.dict(
                sys.modules,
                {"torch": SimpleNamespace(cuda=cuda), "verifier.visual": SimpleNamespace(load_siglip=siglip)},
            ):
                prepare_device(e, Renderer("renderer", Path("python"), device="gpu"))
            self.assertEqual(e.snapshot(), before)
            self.assertIs(e.sampler.network, original if generator == "builder" else None)
            siglip.cache_clear.assert_called_once_with()
            cuda.empty_cache.assert_called_once_with()

    def test_no_import_of_torch_or_visual_model_on_a_file_only_task(self):
        e = Engine("file", "A car")
        e.state["status"] = "STOPPED"
        with patch.dict(sys.modules, {"torch": None, "verifier.visual": None}):
            prepare_device(e, Renderer("renderer", Path("python"), device="gpu"))
