"""Offline integration checks for the structured breakdown adapter."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "tests/fixtures/track_a"
CLI = ROOT / "app/integrations/track_a/viral_decode.py"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ViralDecodeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src = self.base / "evidence"
        shutil.copytree(DEMO, self.src)
        self.out = self.base / "trial"
        self.result = load(self.src / "viral_segments.json")
        self.index = self.src / "asset_index.csv"

    def cli(
        self, action, *, src=None, out=None, seconds=4, expected=0, inventory=False, fallback=None
    ):
        args = [
            sys.executable,
            "-B",
            str(CLI),
            action,
            "--src",
            str(src or self.src),
            "--out",
            str(out or self.out),
            "--category-map",
            str(self.src / "category_map.csv"),
        ]
        if src is None:
            args += ["--source-id", "demo", "--duration", str(seconds)]
        if action == "build" or inventory:
            args += ["--asset-index", str(self.index)]
        if action == "build":
            write(self.base / "raw.json", self.result)
            args += ["--input", str(self.base / "raw.json")]
        if fallback:
            write(self.base / "fallback.json", fallback)
            args += ["--fallback-map", str(self.base / "fallback.json")]
        run = subprocess.run(args, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        return run.stderr

    def test_request_lists_available_evidence_without_paths(self):
        (self.src / "sheet.jpg").touch()
        self.cli("request")
        req = load(self.out)
        self.assertEqual(req["sheets"], ["sheet.jpg"])
        self.assertEqual(req["sentences"], load(DEMO / "sentences.json"))
        self.assertEqual(set(req["categories"]), {"CTA", "SCN"})
        self.assertNotIn(str(self.base), self.out.read_text())
        self.cli("request", expected=2)
        self.assertEqual(req, load(self.out))

    def test_request_summarizes_inventory_without_exposing_paths(self):
        self.index.write_text(
            "category_code,duration_seconds,file_path\nSCN,2,private-a.mp4\nSCN,3,private-b.mp4\n"
        )
        self.cli("request", inventory=True)
        inv = load(self.out)["inventory"]
        self.assertEqual(inv["CTA"], {"count": 0, "max_seconds": 0})
        self.assertEqual(inv["SCN"], {"count": 2, "max_seconds": 3})
        self.assertNotIn("private-", self.out.read_text())

    def test_compact_and_native_produce_identical_files(self):
        self.cli("build")
        self.assertEqual(load(self.out / "decode_draft.json"), load(DEMO / "decode_draft.json"))
        self.result = load(DEMO / "decode_draft.json")
        self.cli("build", out=self.base / "native")
        for name in ("decode.csv", "subtitle.csv", "attribution.csv", "mix_check.csv", "decode.md"):
            self.assertEqual(
                (self.out / name).read_bytes(), (self.base / "native" / name).read_bytes()
            )

    def test_groups_sentences_and_includes_tail_and_lead(self):
        self.result["duration"] = 4.63
        self.result["segments"].pop()
        sentences = load(self.src / "sentences.json")
        sentences[0]["start"] = 0.15
        write(self.src / "sentences.json", sentences)
        self.index.write_text("category_code,duration_seconds\nSCN,4\n")
        self.cli("build", seconds=4.63)
        seg = load(self.out / "decode_draft.json")["segments"][0]
        self.assertEqual((seg["start"], seg["end"], seg["k_shots"]), (0, 4.63, 1))
        self.assertEqual(seg["vo_text"], "Where should this go? Pick a spot.")

    def test_rounded_legacy_duration(self):
        self.result = load(DEMO / "decode_draft.json")
        self.result["card"] = dict(card_id="demo-card", source_id="demo", duration_baseline=4)
        self.cli("build", seconds=4.003)
        draft = load(self.out / "decode_draft.json")
        self.assertEqual(draft["segments"][-1]["end"], 4.003)
        self.assertEqual(draft["card"]["duration_baseline"], 4.003)
        self.assertTrue((self.out / "card_row.csv").exists())
        self.assertEqual(load(self.base / "raw.json"), self.result)

    def test_source_or_metadata_mismatch_stops_build(self):
        for key, value in [
            ("source_id", "other"),
            ("duration", 5),
            ("segments", []),
            ("language", ""),
            ("data_status", "guessed"),
            ("card", {"card_id": "x", "source_id": "other"}),
        ]:
            with self.subTest(key=key):
                self.result = dict(load(DEMO / "viral_segments.json"), **{key: value})
                self.assertIn(key, self.cli("build", expected=2))
                self.assertFalse(self.out.exists())

    def test_malformed_segment_stops_build(self):
        for key, value in [
            ("start_sentence", 1),
            ("start_sentence", 3),
            ("start_sentence", True),
            ("k_shots", 1),
            ("role", "other"),
            ("category_code", "BAD"),
            ("evidence", "guess"),
            ("visual", ""),
        ]:
            with self.subTest(key=key, value=value):
                self.result = load(DEMO / "viral_segments.json")
                self.result["segments"][1][key] = value
                message = self.cli("build", expected=2)
                self.assertIn("slot 2", message)
                self.assertIn(key, message)
                self.assertFalse(self.out.exists())

    def test_invalid_native_timeline_or_text(self):
        for changes in [
            {"k_shots": 2},
            {"vo_text": "invented"},
            {"start": 1.9},
            {"end": 3.7},
            {"slot": 5},
            {"start_sentence": 2},
        ]:
            with self.subTest(changes=changes):
                self.result = load(DEMO / "decode_draft.json")
                self.result["segments"][1].update(changes)
                self.cli("build", expected=2)
                self.assertFalse(self.out.exists())
        self.result = load(DEMO / "decode_draft.json")
        a, b = self.result["segments"]
        a["end"] = b["start"] = 2.4
        self.assertIn("句边界", self.cli("build", expected=2))
        self.assertFalse(self.out.exists())

    def test_empty_sentences_never_fall_back_to_audio_chunks(self):
        write(self.src / "sentences.json", [])
        self.assertIn("句界", self.cli("build", expected=2))
        self.assertFalse(self.out.exists())

    def test_mismatched_pointer_rejected_before_probe(self):
        work = self.base / "demo"
        (work / "00_source").mkdir(parents=True)
        write(work / "00_source/source.json", {"source_id": "other"})
        self.assertIn("source_id", self.cli("request", src=work / "01_decode", expected=2))
        self.assertFalse(self.out.exists())

    def test_unusable_inventory_does_not_leave_partial_tables(self):
        self.index.write_text("category_code,duration_seconds\nSCN,na\n")
        self.assertIn("库存", self.cli("build", expected=2))
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.base.glob(".viral-*")))

    def test_short_inventory_retains_diagnostics_and_blocks(self):
        self.index.write_text("category_code,duration_seconds\nSCN,0.1\nCTA,3\n")
        self.assertIn("slot 1", self.cli("build", expected=3))
        self.assertTrue((self.out / "mix_check.csv").exists())

    def test_existing_cta_fallback_is_preserved(self):
        self.index.write_text("category_code,duration_seconds\nSCN,3\nCTA,0.1\n")
        self.cli("build", fallback={"CTA": ["SCN"]})
        self.assertIn("用 SCN 替代", (self.out / "mix_check.csv").read_text(encoding="utf-8-sig"))

    def test_inventory_never_rounds_short_footage_up(self):
        # A 2001 ms shot needs at least 1501 ms, even though both round to 1.5 s.
        self.result["duration"] = 4.001
        self.index.write_text("category_code,duration_seconds\nSCN,1.5\nCTA,1.5009\n")
        self.assertIn("slot 2", self.cli("build", seconds=4.001, expected=3))
        self.assertIn("1.501", (self.out / "mix_check.csv").read_text(encoding="utf-8-sig"))

    def test_invalid_category_dictionary(self):
        for category in ["", "SCN"]:
            (self.src / "category_map.csv").write_text(
                f"category_code,category_cn\nSCN,Scene\n{category},Other\n"
            )
            self.assertIn("category_map", self.cli("build", expected=2))
            self.assertFalse(self.out.exists())

    def test_never_overwrite_accepted_files(self):
        self.out.mkdir()
        marker = self.out / "decode.csv"
        marker.write_text("accepted")
        self.cli("build", expected=2)
        self.assertEqual(marker.read_text(), "accepted")
        self.assertEqual(list(self.out.iterdir()), [marker])


if __name__ == "__main__":
    unittest.main()
