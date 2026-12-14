"""Compile one plan and keep its evidence separate from the actionable scope."""
import csv
import re

from . import common as c, protocol
from .models import ROLES


def cohort(path, card):
    """Keep raw scene IDs and optional input-pair hashes out of model prompts."""
    if not card:
        raise ValueError("--cohort 须与 --scope 同用")
    ids = []
    header = ["sample_id", "split"]
    extra = ["control_input_sha256", "candidate_input_sha256"]
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        if rows.fieldnames not in (header, header + extra):
            raise ValueError("场景清单列名不正确")
        paired = rows.fieldnames == header + extra
        for row in rows:
            sid = row["sample_id"] or ""
            if None in row or row["split"] != "dev" or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}", sid):
                raise ValueError("仅接受 dev 场景")
            if paired:
                a, b = (row[k] or "" for k in extra)
                if not all(re.fullmatch("[0-9a-f]{64}", x) for x in (a, b)) or a == b:
                    raise ValueError("干预输入摘要缺失或相同，不能将同一输入视作不同条件")
            ids.append(sid)
    if not len(set(ids)) == len(ids) == card["scenes"]:
        raise ValueError("场景编号重复或数量不符")
    return {"ids": c.digest(sorted(ids)), "manifest": c.sha(path), "checked_intervention": paired}


def preview(key, choice):
    spec = c.verified(key)
    if spec["kind"] != "council" or choice not in ROLES:
        raise ValueError("请选择有效的评议和候选")
    result = c.read(c.folder(key) / "council.json")
    checksum = c.anchor(key, "council", result)
    if choice in result["hold"]:
        raise ValueError("该候选仍有未解决阻断，不得冻结。请修订后新建任务")
    card = spec.get("scope")
    extras = result.get("integration", {}).get(choice, {"must_do": [], "corrections": []})
    chosen = result["proposals"][choice]
    plan = {"question": spec["task"], "scope": card, "proposal": chosen,
            "metric": "delta_db", "split": "dev", "must_do": extras["must_do"],
            "competing_explanations": [], "stop": chosen["stop"]}
    if card:
        plan["arms"] = protocol.arms(card)
        plan["rule"] = ("以受损容差和受损景数为保护条件，主比较的逐景平均增益区间与最小有效增益比较。"
                        "无论判定如何，本轮结束，辅助组不能改变判定。")
        # A critique carries no permission to add arms, training runs or extra tests.
        plan["competing_explanations"] = [
            {"rival": result["proposals"][r]["rival"], "falsifier": result["proposals"][r]["falsifier"]}
            for r in ROLES if r != choice]
    return {"plan": key, "cohort": spec.get("cohort"), "choice": choice, "council_hash": checksum, "protocol": plan,
            "reason_required": choice != result["priority"] or bool(result["order_conflicts"]),
            "corrections": extras["corrections"]}


def freeze_locked(key, choice, reason):
    if c.get(key)["status"] not in ("awaiting_approval", "frozen"):
        raise ValueError("仅能冻结已完成的评议")
    record = preview(key, choice)
    if not isinstance(reason, str) or len(reason) > 800 or (record["reason_required"] and not reason.strip()):
        raise ValueError("无明确胜者、顺序不稳或选择非优先项，请记录核验依据")
    record["reason"] = reason.strip()
    d = c.folder(key)
    if (d / "preregistration.json").exists():
        if c.read(d / "preregistration.json") != record:
            raise ValueError("审批已冻结，修改方案需新建任务")
    checksum = c.anchor(key, "preregistration", record, create=True)
    c.save(d / "preregistration.json", record)
    c.save(d / "approval.json", {"choice": choice, "reason": reason, "digest": checksum})
    parked = list(dict.fromkeys(x["item"] for x in record["corrections"] if x["disposition"] == "defer"))
    c.put(d / "parking_lot.md", "# 暂缓建议 · 不纳入本轮\n\n" +
          "".join("- " + " ".join(x.split()) + "\n" for x in parked))
    if c.get(key)["status"] != "frozen":
        c.event(key, "frozen", "已冻结预注册 · " + checksum[:12])
    return record


def freeze(key, choice, reason=""):
    with c.lock(key):
        return freeze_locked(key, choice, reason)


def read(key):
    c.verified(key)
    d = c.folder(key)
    if not (d / "preregistration.json").is_file():
        raise ValueError("缺少已冻结的预注册")
    record = c.read(d / "preregistration.json")
    checksum = c.anchor(key, "preregistration", record)
    if c.read(d / "approval.json")["digest"] != checksum:
        raise ValueError("预注册摘要已变化")
    c.anchor(key, "council", c.read(d / "council.json"))
    return record


def bind(key, names, count, check_note=""):
    record = read(key)
    if c.get(key)["status"] not in ("frozen", "ready", "analyzed", "disputed"):
        raise ValueError("当前评议不可交接评价")
    card = record["protocol"]["scope"]
    if card and (count != card["scenes"] or names != protocol.arms(card)):
        raise ValueError("场景数、组名或顺序与预注册不符")
    if not isinstance(check_note, str) or len(check_note) > 800:
        raise ValueError("核查记录不得超过800字")
    if record["protocol"]["must_do"] and not protocol.normalized(check_note):
        raise ValueError("请先完成必查项，再用 --check-note 记录核验依据。未通过时请停止")
    return {"plan": key, "approval": c.digest(record), "scope": card, "cohort": record["cohort"],
            "prediction": record["protocol"]["proposal"].get("prediction"), "check_note": check_note.strip()}
