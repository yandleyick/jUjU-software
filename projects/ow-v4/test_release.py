"""Release checks. Run python -m unittest -v test_release from this directory."""
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest

import numpy as np
import torch

from restore import windows, load_model, restore
from weights import assemble, ONNX
import video


def audio_hash(path):
    return sp.check_output(video.FFMPEG + [
        "-i", str(path), "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-"
    ])


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(4)

    def test_command_help(self):
        root = Path(__file__).resolve().parent
        scripts = [root / "restore.py", root / "weights.py", root / "research/v4_student_model.py"]
        try:
            import cv2  # Training dependency
        except ImportError:
            pass
        else:
            scripts += [root / "research" / f"v4_{name}.py"
                        for name in ("distill_train", "aux_gt_gpu", "twitch_codec_degrader")]
        for script in scripts:
            with self.subTest(script=script.name):
                text = sp.check_output([sys.executable, str(script), "--help"], text=True)
                self.assertIn("--help", text)

    def test_window_edges_and_resume(self):
        for count in range(1, 12):
            for start in range(count):
                source = iter(range(max(0, start - 2), count))
                actual = list(windows(source, start, count))
                expected = [tuple(min(max(i, 0), count-1) for i in range(c-2, c+3))
                            for c in range(start, count)]
                self.assertEqual(actual, expected)

    def test_release_weights(self):
        with tempfile.TemporaryDirectory() as folder:
            path = assemble(directory=folder)
            self.assertEqual(load_model(path, "cpu").count_parameters(), 25_567_136)
            path.write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                assemble(directory=folder)
            assemble(ONNX, folder)

    @torch.inference_mode()
    def test_onnx(self):
        try:
            import onnxruntime as ort
        except ImportError:
            self.skipTest("Optional onnxruntime package missing")
        x = torch.rand(1, 15, 64, 128, generator=torch.Generator().manual_seed(42))
        model = load_model(assemble(), "cpu")
        reference = model(x).numpy()
        session = ort.InferenceSession(str(assemble(ONNX)), providers=["CPUExecutionProvider"])
        actual = session.run(["output"], {"input": x.numpy()})[0]
        self.assertEqual(actual.shape, (1, 3, 128, 256))
        self.assertTrue(np.isfinite(actual).all())
        self.assertLess(np.abs(actual - reference).mean(), .002)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_fractional_video_and_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, output = root / "test clip.mp4", root / "result.mp4"
            sp.run(video.FFMPEG + [
                "-f", "lavfi", "-i", "testsrc2=size=96x72:rate=60000/1001:duration=0.11",
                "-f", "lavfi", "-i", "sine=frequency=650:sample_rate=48000:duration=0.11",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(source)
            ], check=True)
            spec = video.inspect(source)
            self.assertEqual(spec.frames, 7)
            options = dict(device="cpu", encoder="x265", segment=3)
            restore(source, output, **options)
            self.assertEqual(audio_hash(source), audio_hash(output))
            with self.assertRaises(ValueError):
                restore(source, output, **options)
            segments = root / "result.mp4.owv4"
            first = segments / "part_000000000.mp4"
            original = first.stat().st_mtime_ns
            second = segments / "part_000000003.mp4"
            second.write_bytes(b"incomplete")
            output.rename(root / "before.mp4")
            restore(source, output, **options)
            self.assertEqual(first.stat().st_mtime_ns, original)
            self.assertEqual(audio_hash(source), audio_hash(output))
            def decoded(path):
                return sp.check_output(video.FFMPEG + [
                    "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"
                ])
            self.assertEqual(decoded(output), decoded(root / "before.mp4"))


if __name__ == "__main__":
    unittest.main()
