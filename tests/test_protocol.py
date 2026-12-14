"""Safety and scope regression tests. Synthetic fixtures only, no paid services."""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lenslab import common as c, council, evaluate, jobs, models, protocol, registration, relay, synthetic


def card(**changes):
    return {**c.read(c.ROOT / "docs/scope.json"), **changes}


def proposal(role, scope):
    i = models.ROLES.index(role)
    data = {k: f"独立内容{i}{k}" for k in protocol.TEXT}
    return {**data, "title": f"方法{i}", "cost": 0, "prediction": 1.1-i,
            "anchor": scope["anchor"], "arms": protocol.arms(scope)}


def rating(rank, *, hold=False, check="metric"):
    return {"scores": [rank]*5, "reason": "逐景对比", "test": "核对范围", "hold": hold,
            "hold_type": "metric_error" if hold else None, "field": "baseline", "quote": "独立内容",
            "deletions": [], "suggestions": [
                {"item": "复核", "check": check, "triage": "must", "decision_if": "尺度不一致就停止"},
                {"item": "扩充训练", "check": "other", "triage": "must", "decision_if": "失败就重训"}]}


def respond(role, data, *, hold=False, flip=False):
    if "candidates" in data:
        result = {}
        for alias, candidate in data["candidates"].items():
            i = int(candidate["title"][-1])
            result[alias] = rating(i if flip else 2-i, hold=hold and i == 0)
        return result
    if "objections" in data:
        return {"clarification": "核对原有量纲"}
    if "cases" in data:
        return {k: {"verdict": "resolved", "evidence": "计量单位相同"} for k in data["cases"]}
    return proposal(role, data["scope"])


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(c, "HOME", self.root))

    def complete(self, scope, hold=False, flip=False, cohort=None):
        key = council.create("固定主比较", mode="manual", scope=scope, cohort=cohort)
        council.run(key)
        tags = []
        seen = {}
        while relay.pending(key):
            pending = relay.pending(key)
            self.assertLess(len(tags), 16)
            for req in pending:
                role, tag = req["role"], req["tag"]
                tags.append(tag)
                body = json.loads(req["prompt"].split("\n", 1)[1])
                if tag == "review":
                    seen[role] = body["candidates"]
                    self.assertNotIn(proposal(role, scope), seen[role].values())
                if tag == "reverse":
                    self.assertEqual(body["candidates"], {"A": seen[role]["B"], "B": seen[role]["A"]})
                reply = respond(role, body, hold=hold, flip=flip and tag == "reverse" and role == "codex")
                relay.submit(key, req["hash"], c.encode(reply))
        self.assertEqual(c.get(key)["status"], "awaiting_approval")
        return key, tags

    def test_reject_drift_and_empty_decisions(self):
        s = card()
        good = proposal("claude", s)
        for bad in ({"anchor": "不同主线"}, {"cost": 1}, {"cost": True}, {"cost": float("nan")},
                    {"prediction": "大概"}, {"arms": good["arms"]+["new"]}, {"extra": "new"},
                    {"rival": good["hypothesis"]}, {"probe": "a"*401}):
            with self.assertRaises(ValueError):
                protocol.proposal({**good, **bad}, s)
        for bad in ({"triage": "must", "item": "x", "check": "metric", "decision_if": " "},
                    {"triage": "free", "item": "x", "check": "other"}):
            self.assertRaises(ValueError, protocol.suggestion, bad)
        for change in ({"min_gain_db": 0}, {"max_checks": 2}, {"scenes": False}, {"private": "unknown"},
                       {"candidate": "base"}, {"other_arms": ["a", "b", "c"]}):
            self.assertRaises(ValueError, protocol.scope, card(**change))
        self.assertRaises(ValueError, council.create, "x", "manual", 8, scope=s)
        self.assertRaises(ValueError, protocol.roles, {**protocol.ROUTING, "writer": "codex"})

    def test_evidence_and_hold_category(self):
        candidates = {"A": proposal("claude", card())}
        good = rating(2, hold=True)
        for patch_ in ({"hold_type": "optional"}, {"quote": "原文未提及"}, {"field": "unknown"},
                       {"hold": False}, {"hold_type": None}, {"suggestions": [None]*3}):
            self.assertRaises(ValueError, protocol.review, {"A": {**good, **patch_}}, candidates)

    def test_one_vote_per_judge_not_per_order(self):
        key, tags = self.complete(card(), flip=True)
        result = jobs.detail(key)["council"]
        self.assertEqual(len(tags), 9)
        self.assertEqual(result["order_conflicts"], ["codex"])
        self.assertEqual(result["wins"]["claude"], 1)
        self.assertIsNone(result["priority"])
        self.assertRaises(ValueError, registration.freeze, key, "claude")
        registration.freeze(key, "claude", "逐项核对")

    def test_held_cannot_be_overridden(self):
        key, tags = self.complete(card(), hold=True)
        self.assertEqual(len(tags), 9)
        self.assertRaises(ValueError, registration.freeze, key, "claude", "忽略")
        self.assertEqual(jobs.detail(key)["council"]["hold"], ["claude"])

    def test_bounded_response_no_rescoring(self):
        key, tags = self.complete(card(rebuttal=True), hold=True)
        self.assertEqual(tags.count("reply"), 1)
        self.assertEqual(tags.count("confirm"), 2)
        self.assertEqual(jobs.detail(key)["council"]["priority"], "claude")

    def test_freeze_and_parking(self):
        key, tags = self.complete(card(rebuttal=True))
        self.assertEqual(len(tags), 9)
        reg = registration.freeze(key, "claude")
        self.assertEqual(reg, registration.read(key))
        self.assertEqual(reg, registration.freeze(key, "claude"))
        self.assertEqual([x["id"] for x in reg["protocol"]["must_do"]], ["metric"])
        self.assertNotIn("扩充训练", c.encode(reg["protocol"]))
        self.assertIn("扩充训练", (c.folder(key)/"parking_lot.md").read_text(encoding="utf8"))
        self.assertRaises(ValueError, registration.freeze, key, "codex", "另选")
        c.save(c.folder(key)/"preregistration.json", {**reg, "choice": "gemini"})
        self.assertRaises(ValueError, registration.read, key)
        self.assertEqual(c.get(key)["calls"], 0)

    def test_single_judge_cannot_add_a_check(self):
        ballots = {"codex": {"claude": rating(1)}, "gemini": {"claude": rating(1, check="split")}}
        self.assertFalse(protocol.triage([ballots, ballots], "claude", 1)["must_do"])
        ballots["gemini"]["claude"] = rating(2)
        self.assertFalse(protocol.triage([ballots, ballots], "claude", 0)["must_do"])

    def test_convergence_needs_human_reason(self):
        key = relay.start("共同假设", card())
        for _ in range(3):
            for req in relay.pending(key):
                data = json.loads(req["prompt"].split("\n", 1)[1])
                ans = respond(req["role"], data)
                if req["tag"] == "proposal":
                    ans["assumption"] = "同一假设"
                relay.submit(key, req["hash"], c.encode(ans))
        out = jobs.detail(key)["council"]
        self.assertEqual(out["shared_fields"], ["assumption"])
        self.assertIsNone(out["priority"])
        self.assertRaises(ValueError, registration.freeze, key, "claude")

    def test_existing_hold_preserved_if_budget_too_small(self):
        self.enterContext(patch.dict(os.environ, {k: "stub" for env in models.ENV.values() for k in env}))
        def fake(role, model, prompt):
            data = json.loads(prompt.split("\n", 1)[1])
            return respond(role, data, hold=True), model, None
        self.enterContext(patch.object(models, "api", side_effect=fake))
        key = council.create("预算", limit=10, scope=card(rebuttal=True))
        council.run(key)
        result = jobs.detail(key)["council"]
        self.assertEqual(result["rebuttal"]["state"], "insufficient_budget")
        self.assertEqual(result["hold"], ["claude"])
        self.assertEqual(c.get(key)["calls"], 9)

    def fixtures(self):
        synthetic.prepare(self.root, 3, .04)
        return [self.root/(name+".csv") for name in ("base", "candidate", "reference")]

    def test_sample_and_input_lock(self):
        path = self.root/"cohort.csv"
        path.write_text("sample_id,split,control_input_sha256,candidate_input_sha256\n" +
                        "".join(f"demo-{i+1:02d},dev,{'a'*64},{'a'*64}\n" for i in range(12)))
        self.assertRaises(ValueError, registration.cohort, path, card())
        path.write_text(path.read_text().replace("a"*64+",", "b"*64+","))
        key, _ = self.complete(card(), cohort=path)
        self.assertTrue(registration.freeze(key, "claude")["cohort"]["checked_intervention"])
        files = self.fixtures()
        original = files[0].read_text()
        files[0].write_text(original.replace("demo-01,", "new-001,"))
        self.assertRaisesRegex(ValueError, "场景编号", jobs.paired, files, 12, key, "复核量纲")
        files[0].write_text(original)
        self.assertRaises(ValueError, jobs.paired, files, 11, key)
        self.assertRaises(ValueError, jobs.multi, {"base": files[0], "alt": files[1]}, files[2], "base", 12, key)
        self.assertRaisesRegex(ValueError, "必查项", jobs.paired, files, 12, key)
        measurement = jobs.paired(files, 12, key, "复核量纲")
        out = jobs.run(measurement)
        self.assertIn("decision", out)
        self.assertEqual(out["forecast"]["expected_db"], 1.1)
        self.assertTrue((c.folder(measurement)/"next.md").is_file())
        self.assertRaises(ValueError, jobs.paired, [files[1], files[0], files[2]], 12, key, "复核量纲")

    def test_analysis_and_audit_use_frozen_plan(self):
        calls = []
        def fake(role, model, prompt):
            data = json.loads(prompt.split("\n", 1)[1])
            calls.append((role, data))
            if "draft" in data or "analysis" in data:
                return {"passed": True, "evidence": "有依据", "test": "ok"}, model, {}
            if "code" in data["output"]:
                return {"code": "pass", "limits": "mock"}, model, {}
            if "metrics" in data:
                return data["output"], model, {}
            return respond(role, data), model, {}

        self.enterContext(patch.dict(os.environ, {k: "stub" for env in models.ENV.values() for k in env}))
        self.enterContext(patch.object(models, "api", side_effect=fake))
        roles = {**protocol.ROUTING, "writer": "gemini", "auditor": "claude"}
        key = council.create("运行", scope=card(), roles=roles)
        council.run(key)
        self.assertRaises(ValueError, council.draft, key, "claude", "")
        plan = registration.freeze(key, "claude")
        council.draft(key, "claude", "")
        files = self.fixtures()
        self.assertRaises(ValueError, council.analyze, key, jobs.paired(files, 12))
        self.assertRaisesRegex(ValueError, "必查项", jobs.paired, files, 12, key)
        measurement = jobs.paired(files, 12, key, "复核量纲")
        metrics = jobs.run(measurement)
        council.analyze(key, measurement)
        self.assertEqual([k for k, _ in calls[-4:]], ["gemini", "claude", "gemini", "codex"])
        for _, data in calls[-4:]:
            self.assertEqual(data.get("context", data)["preregistration"], plan["protocol"])
            self.assertNotIn(str(self.root), c.encode(data))
            self.assertNotIn("复核量纲", c.encode(data))
        self.assertEqual(calls[-2][1]["decision"], metrics["decision"])
        self.assertEqual(c.get(key)["status"], "analyzed")

    def test_multi_arm_paired_diagnostics(self):
        base, main, ref = self.fixtures()
        aux = self.root/"noisy.csv"
        with aux.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["sample_id", "path", "sha256", "split"])
            for sid, _, _, y in synthetic.generate(3, .04):
                path = self.root/(sid+"-noisy.npy")
                np.save(path, 1-y)
                writer.writerow([sid, path.name, c.sha(path), "dev"])
        key = jobs.multi({"base": base, "candidate": main, "aux": aux}, ref, "base", 12)
        stats = jobs.run(key)
        original = jobs.run(jobs.paired([base, main, ref], 12))
        self.assertEqual(stats["arms"]["candidate"], original["arms"]["candidate"])
        self.assertGreater(stats["primary_vs_other"]["aux"]["ci95_db"][0], 0)
        self.assertLess(stats["arms"]["aux"]["ci95_db"][1], 0)
        self.assertEqual(len(jobs.detail(key)["rows"]), 24)
        self.assertEqual(jobs.run(key), stats)
        self.assertNotIn("decision", stats)

    def test_corrupted_council_and_tampered_seal(self):
        key, _ = self.complete(card())
        data = jobs.detail(key)["council"]
        c.save(c.folder(key)/"council.json", {**data, "priority": "gemini"})
        self.assertRaises(ValueError, registration.freeze, key, "claude")
        mid = jobs.paired(self.fixtures(), 12)
        jobs.run(mid)
        d = c.folder(mid)
        c.save(d/"metrics.json", {"delta_db": 100})
        c.save(d/"seal.json", {n: c.sha(d/n) for n in ("scenes.csv", "metrics.json")})
        self.assertRaises(ValueError, jobs.checked_summary, mid)

    def test_metrics_and_thresholds(self):
        self.assertEqual(evaluate.interval([1., 1.]), [1., 1.])
        self.assertIsNone(evaluate.interval([0., None]))
        self.assertIsNone(evaluate.interval([1.]))
        self.assertEqual(evaluate.interval([0, 1, 2, 3]), evaluate.interval([0, 1, 2, 3]))
        v = np.ones((15, 15, 3))
        self.assertAlmostEqual(evaluate.ssim(v, v), 1)
        self.assertAlmostEqual(evaluate.ssim(v, v*0), .0001 / 1.0001)
        self.assertIsNone(evaluate.ssim(v[:3], v[:3]))
        for bounds, damaged, expected in [([.2, .5], 2, "支持"), ([.05, .5], 1, "未定"),
                                         ([.2, .5], 3, "未达标"), ([0, .15], 0, "未达标"),
                                         (None, 1, "未定")]:
            m = {"ci95_db": bounds, "damaged_over_margin": damaged, "undefined": 0}
            self.assertEqual(protocol.verdict(m, card())["verdict"], expected)

    def test_consensus_cannot_rescue_failed_primary(self):
        key, _ = self.complete(card())
        self.assertEqual(jobs.detail(key)["council"]["priority"], "claude")
        registration.freeze(key, "claude")
        # Deliberately use degraded output as the candidate despite a positive prediction.
        base, better, ref = self.fixtures()
        mid = jobs.paired([better, base, ref], 12, key, "复核候选减对照")
        out = jobs.run(mid)
        self.assertLess(out["ci95_db"][1], 0)
        self.assertGreater(out["forecast"]["expected_db"], 0)
        self.assertEqual(out["decision"]["verdict"], "未达标")
        self.assertTrue(out["decision"]["stop"])

    def test_reference_cannot_double_as_prediction(self):
        files = self.fixtures()
        files[1].write_bytes(files[2].read_bytes())
        self.assertRaises(ValueError, evaluate.load_lists, *files, 12)


if __name__ == "__main__":
    unittest.main()
