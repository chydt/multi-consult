"""Rules for scoped research decisions. No model or file access in this module."""
import math
import re
import unicodedata

from .models import HOLD, ROLES, require, review_result

ROUTING = {
    "main": "claude", "challenge": "codex", "alternative": "gemini",
    "writer": "claude", "auditor": "codex", "analyst": "gemini", "checker": "codex",
}
FOCUS = {
    "main": "提出最小充分的主实验，先给出最可能使它失败的假设。",
    "challenge": "独立寻找能推翻主张的反例，检查配对、泄漏和强基线。",
    "alternative": "提出竞争解释，利用已有实验组设计能区分两种解释的最低成本检验。",
}
FIELDS = ("title", "hypothesis", "baseline", "probe", "stop")
TEXT = (*FIELDS, "anchor", "assumption", "rival", "falsifier")
# Only a fixed local check can be promoted. Never execute a reviewer's free text.
CHECKS = {
    "split": "核验开发集来源，发现训练或测试场景重叠就停止。",
    "pairing": "核验配对编号，发现错配就停止。",
    "baseline": "核验基线使用相同输入与计算条件，发现不公平就停止。",
    "metric": "复算主要指标，发现尺度或方向错误就停止。",
    "intervention": "核验干预确实改变目标变量，发现输入等同或混入其他变化就停止。",
}
SCOPE_FIELDS = ("anchor", "control", "candidate", "other_arms", "scenes", "min_gain_db",
                "damage_db", "max_damaged", "gpu_hours", "max_checks", "rebuttal")


def roles(config=None):
    config = ROUTING if config is None else config
    if (not isinstance(config, dict) or set(config) != set(ROUTING)
            or any(x not in ROLES for x in config.values())
            or len({config[k] for k in FOCUS}) != 3
            or config["writer"] == config["auditor"] or config["analyst"] == config["checker"]):
        raise ValueError("提案须覆盖三方，作者和审查者、分析和复核者必须分开")
    return dict(config)


def number(v, name, low=0, high=100000):
    if type(v) not in (int, float) or not low <= v <= high or not math.isfinite(v):
        raise ValueError(f"{name} 应为 {low} 到 {high} 之间的有限数")
    return v


def integer(v, name, low, high):
    if type(v) is not int or not low <= v <= high:
        raise ValueError(f"{name} 应为 {low} 到 {high} 的整数")
    return v


def text(obj, keys, limit=400):
    fields = require(obj, keys)
    if any(len(x) > limit for x in fields.values()):
        raise ValueError(f"每项文字不得超过 {limit} 字")
    return fields


def arms(scope):
    return [scope["control"], scope["candidate"], *scope["other_arms"]]


def arm_names(names):
    if (not 2 <= len(names) <= 8
            or any(not isinstance(n, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", n)
                   or n == "reference" for n in names) or len(set(names)) != len(names)):
        raise ValueError("组名须互异，使用小写字母开头的英文标识，不可使用 reference")
    return names


def scope(card):
    if not isinstance(card, dict) or set(card) != set(SCOPE_FIELDS):
        raise ValueError("任务边界字段不完整或有未知项，请按 docs/scope.json 填写")
    card = {**card, **text(card, ["anchor"], 120)}
    if not isinstance(card["other_arms"], list) or len(card["other_arms"]) > 2:
        raise ValueError("仅允许一个主比较及至多两个辅助组")
    arm_names(arms(card))
    n = integer(card["scenes"], "场景数", 2, 5000)
    integer(card["max_damaged"], "最多受损景数", 0, n)
    integer(card["max_checks"], "额外检查数", 0, 1)
    number(card["min_gain_db"], "有意义的最小增益", 1e-9, 100)
    number(card["damage_db"], "受损容差", 0, 100)
    number(card["gpu_hours"], "GPU 小时")
    if type(card["rebuttal"]) is not bool:
        raise ValueError("rebuttal 必须为布尔值")
    return card


def proposal(obj, card):
    if card is None:
        return text(obj, FIELDS)
    clean = text(obj, TEXT)
    if set(obj) != {*TEXT, "cost", "prediction", "arms"}:
        raise ValueError("提案必须只包含指定字段")
    if clean["anchor"] != card["anchor"] or obj["arms"] != arms(card):
        raise ValueError("偏离主线或改变了预先声明的实验组")
    if normalized(clean["rival"]) == normalized(clean["hypothesis"]):
        raise ValueError("竞争解释与主假设重复")
    return dict(clean, cost=number(obj["cost"], "预估 GPU 小时", 0, card["gpu_hours"]),
                prediction=number(obj["prediction"], "预期增益 dB", -100, 100), arms=obj["arms"])


def normalized(value):
    return "".join(x for x in unicodedata.normalize("NFKC", value).casefold() if x.isalnum())


def suggestion(obj):
    out = text(obj, ["item", "triage", "check"], 160)
    if out["triage"] not in ("must", "defer", "drop"):
        raise ValueError("建议须分为 must、defer 或 drop")
    if out["check"] not in (*CHECKS, "other"):
        raise ValueError("未知检查类别，新增实验请填 other")
    decision = obj.get("decision_if", "")
    if not isinstance(decision, str) or len(decision) > 160:
        raise ValueError("decision_if 需要简短文本")
    if out["triage"] == "must" and not normalized(decision):
        raise ValueError("必须项缺少能改变决定的条件 decision_if")
    return dict(out, decision_if=decision.strip())


def review(obj, candidates, strict=True):
    result = review_result(obj, candidates)
    for label, entry in result.items():
        raw = obj[label]
        kind = raw.get("hold_type")
        if entry["hold"]:
            if kind not in HOLD:
                raise ValueError("阻断仅限泄漏、不公平基线、指标错误或偏离主线")
            evidence = text(raw, ["field", "quote"], 400)
            field = evidence["field"]
            if (field not in TEXT or evidence["quote"] not in candidates[label].get(field, "")
                    or not normalized(evidence["quote"])):
                raise ValueError("阻断必须逐字引用对应候选的具体字段")
            entry.update(evidence)
        elif kind is not None:
            raise ValueError("未阻断时 hold_type 应为 null")
        entry["hold_type"] = kind
        if not strict:
            continue
        text(raw, ["reason", "test"])
        deletions, suggestions = raw.get("deletions"), raw.get("suggestions")
        if (not isinstance(deletions, list) or len(deletions) > 1
                or any(not isinstance(x, str) or not x.strip() or len(x) > 160 for x in deletions)):
            raise ValueError("deletions 填一项可删内容，已最小化时填空数组")
        if not isinstance(suggestions, list) or len(suggestions) > 2:
            raise ValueError("每份评分最多两条建议，允许空数组")
        entry.update(deletions=deletions, suggestions=[suggestion(x) for x in suggestions])
    return result


def confirmation(obj, labels):
    if not isinstance(obj, dict) or set(obj) != set(labels):
        raise ValueError("复核对象不匹配")
    clean = {}
    for k in labels:
        v = text(obj[k], ["verdict", "evidence"])
        if v["verdict"] not in ("resolved", "upheld"):
            raise ValueError("复核只能填 resolved 或 upheld")
        clean[k] = v
    return clean


def combine(rounds, resolved):
    """One vote per judge. Neither averaging nor a second vote can mask a reversal."""
    votes, conflicts = {}, []
    for judge in ROLES:
        ballots = [r[judge] for r in rounds]
        a, b = ballots[0]
        directions = [v[a]["total"] - v[b]["total"] for v in ballots]
        stable = all(x > 0 for x in directions) or all(x < 0 for x in directions)
        if len({(d > 0) - (d < 0) for d in directions}) > 1:
            conflicts.append(judge)
        votes[judge] = {}
        for name in (a, b):
            held = any(v[name]["hold"] for v in ballots) and (judge, name) not in resolved
            votes[judge][name] = {"hold": held, "total": ballots[0][name]["total"] if stable else 0}
    return votes, conflicts


def triage(rounds, target, cap):
    """Only two distinct peers can nominate a pre-defined, zero-training check."""
    records, endorsers = [], {}
    for idx, reviews in enumerate(rounds):
        for judge in ROLES:
            if judge == target:
                continue
            for item in reviews[judge][target].get("suggestions", []):
                entry = dict(item, source=judge, order=idx+1, disposition="defer")
                records.append(entry)
                if item["triage"] == "drop":
                    entry["disposition"] = "drop"
                if item["triage"] == "must" and item["check"] in CHECKS:
                    endorsers.setdefault(item["check"], set()).add(judge)
    selected = [k for k in CHECKS if len(endorsers.get(k, ())) == 2][:cap]
    for entry in records:
        if entry["triage"] == "must" and entry["check"] in selected:
            entry["disposition"] = "must"
    return {"must_do": [{"id": k, "test": CHECKS[k]} for k in selected],
            "corrections": records}


def verdict(metrics, card):
    """Only the locked primary contrast can change the decision."""
    lo_hi = metrics["ci95_db"]
    if metrics["undefined"] or not lo_hi:
        result, reason = "未定", "存在未定义差值或独立场景不足"
    elif metrics["damaged_over_margin"] > card["max_damaged"]:
        result, reason = "未达标", "超出预设受损场景上限"
    elif lo_hi[0] >= card["min_gain_db"]:
        result, reason = "支持", "区间下界达到预设最小增益，且受损数未越界"
    elif lo_hi[1] < card["min_gain_db"]:
        result, reason = "未达标", "区间上界低于预设最小增益"
    else:
        result, reason = "未定", "区间跨越预设阈值"
    return {"verdict": result, "reason": reason, "stop": True, "scope": "仅开发集主比较，本轮结束"}
