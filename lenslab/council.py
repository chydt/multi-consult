"""Independent planning, anonymous pair reviews, bounded code drafting and verification."""
import random
from . import common as c, protocol as rules, registration
from .models import WaitingForReply, ROLES, aggregate, model_ids, parallel, prompt_text, query, require

FIELDS = rules.FIELDS
GOAL = "对固定合成 RGB 图像比较模糊输入与线性反卷积，检查细节误差和逐景负收益。"
EXAMPLE = {
    "claude": ["受控反卷积", "已知模糊核时，正则化逆滤波可能恢复边缘。", "模糊输入",
               "比较相同输入的逐景峰值信噪比和细节误差。", "细节误差上升时先检查噪声放大。"],
    "codex": ["检查配对与误差", "次序错误会改变统计结果。", "按编号匹配的输入",
              "打乱行序、删除编号，分别验证恢复与拒绝。", "样本重复或缺失时停止。"],
    "gemini": ["排查光度贡献", "整体颜色差异可能掩盖结构损失。", "原始未匹配输出",
               "仅评价时单独拟合三通道光度，核对匹配后的收益。", "匹配后收益消失则保留光度解释。"],
}
SCORES = {"claude": [2, 2, 2, 2, 1], "codex": [2, 1, 2, 2, 0], "gemini": [2, 1, 2, 1, 0]}


def validate(tag, obj, data, scoped):
    if tag == "proposal":
        return rules.proposal(obj, data.get("scope"))
    if tag in ("review", "reverse"):
        return rules.review(obj, data["candidates"], scoped)
    if tag == "reply":
        return rules.text(obj, ["clarification"])
    if tag == "confirm":
        return rules.confirmation(obj, data["cases"])
    raise ValueError("未知评议环节")


def call(key, role, tag, data, scoped, fixture=None):
    return query(key, role, tag, prompt_text(data),
                 lambda obj: validate(tag, obj, data, scoped), fixture)


def packet(task, role, spec):
    card = spec.get("scope")
    assignment = spec.get("roles", rules.ROUTING)
    seat = next(k for k in rules.FOCUS if assignment[k] == role)
    prompt = {"task": task, "instruction": rules.FOCUS[seat] + "不要署名，勿提模型名。各项中文，不超过400字。",
              "output": dict.fromkeys(FIELDS, "string")}
    if card:
        prompt.update(scope=card, output={**dict.fromkeys(rules.TEXT, "string"),
                      "anchor": card["anchor"], "prediction": 0.0, "cost": 0.0, "arms": rules.arms(card)})
        prompt["instruction"] += (
            "主指标是每景候选减对照的峰值信噪比差之均值，单位 dB。prediction 填独立预期的有符号数值，"
            "不修改任务阈值。cost 填整个方案预计 GPU 小时。照抄 anchor 和 arms。只用已声明开发集和实验组。"
            "写出依赖的假设、不同的竞争解释、能推翻主张的具体观察和最便宜的区分方法。不可追加实验。")
    return prompt


def review_packet(task, card, items):
    shape = {"scores": [0, 0, 0, 0, 0], "hold": False, "hold_type": None,
             "field": "", "quote": "", "reason": "理由", "test": "核查方法"}
    instruction = ("分别评审，不猜作者，勿因篇幅加分。依次评分区分解释、对照公平、防泄漏复现、验证成本、研究增量。"
                   "每项取整数0缺失、1部分、2完整。仅对直接破坏主判断的问题阻断。hold=true 时 hold_type 限 "
                   + "/".join(rules.HOLD) + "，field 指向文字字段，quote 逐字引用该字段，说明证据和最低成本检查。"
                   "不阻断时 hold_type 必须为 null。")
    if card:
        shape.update(deletions=[], suggestions=[])
        instruction += (
            "各条不超过400字。先核查共同隐含假设和反例。deletions 写一条可删内容，已最小时留空数组。"
            "每个候选最多两条建议，允许空数组。建议各字段限160字，格式 "
            '{"item":"内容","triage":"must/defer/drop 三选一","decision_if":"若X则改变Y决定","check":"类别"}。'
            "must 必须给出决策条件，只能复核现有输入，不能增加组、训练或指标。检查类别为 "
            + "/".join(rules.CHECKS) + "，其他填 other。")
    return {"task": task, "candidates": items, "output": {"A": shape, "B": shape},
            "instruction": instruction, **({"scope": card} if card else {})}


def rebuttal(key, task, card, proposals, rounds):
    """One clarification per author and one batched follow-up per original judge."""
    issues = {}
    for reviews in rounds:
        for judge, ballot in reviews.items():
            for target, vote in ballot.items():
                if vote["hold"]:
                    issues.setdefault(target, {}).setdefault(judge, []).append(
                        {k: vote[k] for k in ("field", "quote", "hold_type", "test", "reason")})
    if not issues or not card or not card["rebuttal"]:
        return set(), {"state": "disabled" if issues else "unneeded"}
    judges = {j for cases in issues.values() for j in cases}
    d = c.folder(key)
    pending = [("reply", a) for a in issues] + [("confirm", j) for j in judges]
    needed = sum(not (d / "calls" / f"{tag}-{role}.json").is_file() for tag, role in pending)
    state = c.get(key)
    if state["spec"]["mode"] != "manual" and state["calls"] + needed > state["spec"]["call_limit"]:
        return set(), {"state": "insufficient_budget"}

    def respond(author):
        if author not in issues:
            return None
        data = {"task": task, "scope": card, "proposal": proposals[author],
                "objections": [x for case in issues[author].values() for x in case],
                "instruction": "只可依据原案澄清一次，不能改方案或承诺追加实验。回应限400字，若无法消除则承认。",
                "output": {"clarification": "依据"}}
        return call(key, author, "reply", data, True)
    replies = parallel(respond)

    def recheck(judge):
        if judge not in judges:
            return {}
        aliases = {k: a for k, a in zip("AB", (a for a in issues if judge in issues[a]))}
        data = {"task": task, "scope": card, "cases": {
            k: {"proposal": proposals[a], "objections": issues[a][judge], "response": replies[a]}
            for k, a in aliases.items()},
            "instruction": "复核原有证据。不增新问题。不改分。所有异议均可由原案排除才 resolved，否则 upheld。每项不超过400字。",
            "output": {k: {"verdict": "resolved 或 upheld", "evidence": "核实依据"} for k in aliases}}
        out = call(key, judge, "confirm", data, True)
        return {aliases[k]: v for k, v in out.items()}
    confirmations = parallel(recheck)
    resolved = {(j, a) for j, votes in confirmations.items()
                for a, v in votes.items() if v["verdict"] == "resolved"}
    return resolved, {"state": "complete", "replies": replies, "confirmations": confirmations}


def council(key, task):
    spec = c.get(key)["spec"]
    card = spec.get("scope")

    def propose(role):
        return call(key, role, "proposal", packet(task, role, spec), bool(card),
                    dict(zip(FIELDS, EXAMPLE[role])))
    proposals = parallel(propose)

    def judge(role):
        peers = [r for r in ROLES if r != role]
        random.Random(key + role).shuffle(peers)
        if tag == "reverse":
            peers.reverse()
        aliases = dict(zip("AB", peers))
        items = {k: proposals[r] for k, r in aliases.items()}
        fixture = {k: {"scores": SCORES[r], "hold": False, "reason": "预置分数，仅验证匿名分发和排序。",
                       "test": EXAMPLE[r][3]} for k, r in aliases.items()}
        ballot = call(key, role, tag, review_packet(task, card, items), bool(card), fixture)
        return {aliases[k]: value for k, value in ballot.items()}

    rounds = []
    for tag in (("review", "reverse") if card else ("review",)):
        rounds.append(parallel(judge))
    resolved, response = rebuttal(key, task, card, proposals, rounds)
    votes, conflicts = rules.combine(rounds, resolved)
    result = {"proposals": proposals, "reviews": rounds[0], "order_conflicts": conflicts,
              "rebuttal": response, **aggregate(votes)}
    if card:
        result["reverse"] = rounds[1]
        result["integration"] = {k: rules.triage(rounds, k, card["max_checks"]) for k in ROLES}
        repeated = [field for field in ("hypothesis", "assumption", "probe")
                    if len({rules.normalized(p[field]) for p in proposals.values()}) == 1]
        result["shared_fields"] = repeated
        if repeated:
            result["priority"] = None
    c.anchor(key, "council", result, create=True)
    c.save(c.folder(key) / "council.json", result)
    return result


def create(task, mode="api", limit=16, parent=None, scope=None, roles=None, cohort=None):
    if not isinstance(task, str) or not task.strip() or len(task) > 10000:
        raise ValueError("任务长度应为 1–10000 字")
    rules.integer(limit, "调用上限", 9 if scope is not None else 6, 30)
    if parent:
        c.get(parent)
    card = rules.scope(scope) if scope is not None else None
    locked = registration.cohort(cohort, card) if cohort is not None else None
    return c.register({"kind": "council", "task": task, "mode": mode, "call_limit": limit,
                       "models": model_ids(mode), "roles": rules.roles(roles), "parent": parent,
                       "scope": card, "cohort": locked})


def run(key):
    spec = c.verified(key)
    if spec["kind"] != "council" or spec["mode"] == "offline":
        raise ValueError("需要在线评议任务")
    if model_ids(spec["mode"]) != spec["models"]:
        raise ValueError("模型配置变化，请重新登记")
    with c.lock(key):
        if c.get(key)["status"] not in {"created", "waiting", "reviewing", "failed"}:
            return key
        c.event(key, "reviewing", "三份独立方案与" + ("双序评审" if spec.get("scope") else "六份评审"))
        try:
            out = council(key, spec["task"])
            c.event(key, "awaiting_approval", "优先小试 " + (out["priority"] or "待裁决"))
        except WaitingForReply:
            c.event(key, "waiting", "待导入其他会话的回答")
        except Exception as e:
            c.event(key, "failed", type(e).__name__)
            raise
    return key


def vet(obj):
    if type(obj.get("passed")) is not bool:
        raise ValueError("review must include boolean passed")
    return {**require(obj, ["evidence", "test"]), "passed": obj["passed"]}


def draft(key, choice, explanation):
    with c.lock(key):
        spec = c.verified(key)
        d = c.folder(key)
        state = c.get(key)["status"]
        if (spec["kind"] != "council" or spec["mode"] == "manual"
                or state not in ("awaiting_approval", "frozen", "drafting")):
            raise ValueError("需要已评议、尚未完成实现的任务")
        if model_ids(spec["mode"]) != spec["models"]:
            raise ValueError("模型配置已变化")
        if state == "awaiting_approval":
            if spec.get("scope"):
                raise ValueError("先审阅并 freeze 冻结预注册")
            registration.freeze_locked(key, choice, explanation)
        plan = registration.read(key)
        if choice != plan["choice"] or (explanation and explanation.strip() != plan["reason"]):
            raise ValueError("审批已冻结，修改方案需新建任务")
        c.event(key, "drafting", "仅保存候选代码，不执行")
        packet = {"preregistration": plan["protocol"]}
        roles = spec["roles"]
        for i in range(3):
            prompt = prompt_text({**packet, "instruction": "按预注册写出最小可测 Python 候选实现。仅纯计算函数，不读写磁盘、"
                                  "不联网、不启动其他程序。无法实现时解释局限，不伪造实验结果。",
                                  "output": {"code": "Python source", "limits": "限制"}})
            ans = query(key, roles["writer"], f"code{i}", prompt, lambda x: require(x, ["code", "limits"]))
            c.put(d / f"candidate-{i}.py.txt", ans["code"])
            review = query(key, roles["auditor"], f"audit{i}", prompt_text({
                           "preregistration": plan["protocol"], "draft": ans,
                           "instruction": "逐项核对假设、预期、停止条件、对照、必查项与数据边界。缺少实现或含危险副作用必须拒绝。",
                           "output": {"passed": False, "evidence": "依据", "test": "独立测试方法"}}), vet)
            c.save(d / f"audit-{i}.json", review)
            if review["passed"]:
                c.event(key, "ready", f"第 {i+1} 版通过模型审查，待本地验收")
                return
            packet["revision"] = {"previous": ans, "review": review}
        c.event(key, "blocked", "两轮修复后仍未通过，请人工核对")


def analyze(key, measurement_id):
    from .jobs import checked_summary
    with c.lock(key):
        spec = c.verified(key)
        measurement = c.verified(measurement_id)
        plan = registration.read(key)
        if (spec["mode"] == "manual" or measurement["kind"] != "paired"
                or measurement.get("plan") != key or measurement.get("approval") != c.digest(plan)
                or c.get(measurement_id)["status"] != "done"):
            raise ValueError("使用已冻结的联网评议及匹配的 --plan 评价编号")
        if model_ids(spec["mode"]) != spec["models"] or c.get(key)["status"] not in (
                "ready", "frozen", "analyzed", "disputed"):
            raise ValueError("请核对模型配置及任务状态")
        summary = checked_summary(measurement_id)
        decision = summary.get("decision", {"verdict": "未定", "reason": "未预设数值判据"})
        packet = {"preregistration": plan["protocol"], "metrics": summary, "decision": decision,
                  "instruction": "复述预定判定，说明停止条件和边界。仅解释开发集主比较，禁止替换指标或宣称机制成立。"
                                 "给出一个最强反例和至多一个下一步，可以直接停止。",
                  "output": {"verdict": decision["verdict"], "conclusion": "结论与边界",
                             "alternative": "竞争解释", "next": "一项或停止"}}

        def validate_analysis(x):
            ans = rules.text(x, packet["output"])
            if ans["verdict"] != decision["verdict"]:
                raise ValueError("模型判定与预注册规则冲突")
            return ans

        roles = spec["roles"]
        ans = query(key, roles["analyst"], measurement_id+"-analysis", prompt_text(packet), validate_analysis)
        audit = query(key, roles["checker"], measurement_id+"-check", prompt_text({"analysis": ans, "context": packet,
                      "instruction": "复核原预期、数字、停止条件和推断边界，发现矛盾或擅加实验时拒绝。",
                      "output": {"passed": False, "evidence": "核验依据", "test": "建议反例"}}), vet)
        c.save(c.folder(key) / ("analysis-" + measurement_id + ".json"),
               {"measurement": measurement_id, "decision": decision, "analysis": ans, "audit": audit})
        c.event(key, "analyzed" if audit["passed"] else "disputed", "已记录分析与证据复核 " + measurement_id)
