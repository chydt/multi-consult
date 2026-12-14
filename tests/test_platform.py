import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lenslab import common as c, models, council, jobs, evaluate, synthetic, relay


class PlatformTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        home = patch.object(c, "HOME", self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_demo_reuse_and_seal(self):
        key = jobs.demo()
        a = jobs.run(key)
        self.assertEqual(a["scenes"], 12)
        self.assertEqual(a["improved"] + a["damaged"] + a["tied"] + a["undefined"], 12)
        self.assertEqual(c.get(key)["calls"], 0)
        self.assertEqual(jobs.detail(key)["council"]["priority"], "claude")
        with patch.object(jobs, "_evaluate", side_effect=AssertionError("repeated")):
            self.assertEqual(a, jobs.run(jobs.demo()))
        c.put(c.folder(key)/"metrics.json", "{}")
        self.assertRaises(ValueError, jobs.run, key)

    def test_anonymous_review_and_manual_import(self):
        key = relay.start("比较两种公开的合成图像处理方法")
        pending = relay.pending(key)
        self.assertEqual(len(pending), 3)
        for req in pending:
            self.assertNotIn("candidates", req["prompt"])
            proposal = dict.fromkeys(council.FIELDS, "private-"+req["role"])
            relay.submit(key, req["hash"], c.encode(proposal))
        for req in relay.pending(key):
            self.assertNotIn("private-"+req["role"], req["prompt"])
            self.assertEqual(req["prompt"].count("private-"), 10)
            v = {k: {"hold": False, "scores": [1]*5, "reason": "test", "test": "check"} for k in "AB"}
            self.assertRaises(ValueError, relay.submit, key, req["hash"], "{}")
            relay.submit(key, req["hash"], c.encode(v))
        self.assertEqual(c.get(key)["status"], "awaiting_approval")
        self.assertIsNone(jobs.detail(key)["council"]["priority"])
        self.assertEqual(c.get(key)["calls"], 0)

    def test_cycle_and_veto(self):
        review = {}
        for i, r in enumerate(models.ROLES):
            review[r] = {models.ROLES[(i+j)%3]: {"total": 100-j, "hold": False} for j in [1, 2]}
        self.assertIsNone(models.aggregate(review)["priority"])
        review["codex"]["claude"].update(total=100, hold=True)
        self.assertIsNone(models.aggregate(review)["priority"])
        review["codex"]["codex"] = {"total": 0}
        self.assertRaises(ValueError, models.aggregate, review)

    def test_score_type(self):
        ans = {"A": {"scores": [True]*5, "hold": False, "test": "ok", "reason": "ok"}}
        self.assertRaises(ValueError, models.review_result, ans, ["A"])

    def test_unknown_state_stops(self):
        key = jobs.demo()
        c.event(key, "evaluating")
        with self.assertRaisesRegex(ValueError, "状态不明"):
            jobs.run(key)
        self.assertEqual(jobs.recover(key)["scenes"], 12)

    def test_lock(self):
        key = jobs.demo()
        with c.lock(key):
            self.assertRaises(RuntimeError, jobs.run, key)

    def test_call_limit(self):
        k = jobs.demo()
        c.reserve(k, 1)
        self.assertRaises(ValueError, c.reserve, k, 1)

    def test_version_lock(self):
        key = jobs.demo()
        c.save(c.folder(key)/"spec.json", {"spec": {"seed": 99}})
        self.assertRaises(ValueError, jobs.run, key)

    def test_fft_and_affine(self):
        rng = np.random.default_rng(17)
        a = rng.uniform(0, 1, size=(35, 37, 3))
        b = a*.75+.10
        self.assertAlmostEqual(sum(evaluate.bands(a, b).values()), ((a-b)**2).mean(), 12)
        self.assertTrue(np.allclose(evaluate.affine(b, a), a))
        self.assertIsNone(evaluate.psnr(a, a))
        row = evaluate.compare(a, b, a, "x")
        self.assertIsNone(evaluate.summarize([row])["delta_db"])

    def test_bad_image(self):
        p = self.home/"a.npy"
        for v in (np.full((3, 3, 3), np.nan), np.zeros((3,3)), np.ones((3,3,3))*2):
            np.save(p,v)
            self.assertRaises(ValueError, evaluate.array, p, False)

    def fixtures(self):
        synthetic.prepare(self.home, 11, .01)
        return [self.home/(n+".csv") for n in ("base", "candidate", "reference")]

    def test_pairing_and_modified_manifest(self):
        files = self.fixtures()
        p = files[0]
        head, *rows = p.read_text().splitlines()
        p.write_text("\n".join([head, *reversed(rows)]))
        key = jobs.paired(files, 12)
        result = jobs.run(key)
        self.assertEqual(result["scenes"], 12)
        self.assertLess(result["detail_improved"], 13)
        key = jobs.paired(files, 13)
        p.write_text("changed")
        self.assertRaises(ValueError, jobs.run, key)

    def test_reject_inputs(self):
        files = self.fixtures()
        p = files[1]
        head, *rows = p.read_text().splitlines()
        for data in (rows[:-1], rows[:-1]+[rows[0]], [r.replace(",dev",",test") for r in rows],
                     [r.replace("demo-01,", "new-id,") for r in rows]):
            p.write_text("\n".join([head, *data]))
            self.assertRaises(ValueError, evaluate.load_lists, *files, 12)

    def test_mocked_network_workflow(self):
        def fake(role, model, prompt):
            task = json.loads(prompt.split("\n", 1)[1])
            if "candidates" in task:
                return ({k: {"scores": [2]*5, "hold": False, "reason": "ok", "test": "x"}
                         for k in task["candidates"]}, model, {})
            if role == "claude" and "code" in task["output"]:
                return ({"code": "raise SystemExit()", "limits": "test only"}, model, {})
            if role == "codex" and "passed" in task["output"]:
                return ({"passed": False, "evidence": "reject", "test": "check"}, model, {})
            return dict.fromkeys(council.FIELDS,"plan"), model, {}
        with patch.dict(os.environ, {k: "stub" for env in models.ENV.values() for k in env}), \
                patch.object(models, "api", side_effect=fake):
            key = council.create("fixture")
            council.run(key)
            self.assertEqual(c.get(key)["calls"], 6)
            self.assertRaises(ValueError, council.draft, key, "claude", "")
            council.draft(key, "claude", "tie resolved")
            self.assertEqual(c.get(key)["calls"], 12)
            self.assertEqual(c.get(key)["status"], "blocked")
            self.assertTrue((c.folder(key)/"candidate-2.py.txt").is_file())

    def test_http_shapes(self):
        class MockResponse:
            def __init__(self, reply):
                self.reply = reply
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size):
                return json.dumps(self.reply).encode()
        block = {"text": '{"ok":true}'}
        cases = {"claude": {"content": [dict(block,type="text")]},
                 "codex": {"output": [{"content":[dict(block,type="output_text")]}]},
                 "gemini": {"candidates":[{"content":{"parts":[block]}}]}}
        for role, reply in cases.items():
            with patch.dict(os.environ,{models.ENV[role][0]: "stub"}), \
                    patch("urllib.request.urlopen", return_value=MockResponse(reply)):
                self.assertTrue(models.api(role, "test", "prompt")[0]["ok"])


if __name__ == "__main__":
    unittest.main()
