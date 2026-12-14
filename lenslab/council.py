"""Independent planning, anonymous pair reviews, bounded code drafting and verification."""
import random
from . import common as c
from .models import WaitingForReply, ROLES, aggregate, model_ids, parallel, prompt_text, query, require, review_result

FIELDS = ("title", "hypothesis", "baseline", "probe", "stop")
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


def council(key, task):
    def propose(role):
        focus = {"claude": "提出主实验和可实现的对照", "codex": "独立设计严谨方法与反例",
                 "gemini": "提出竞争机制和最便宜的区分试验"}[role]
        prompt = prompt_text({"task": task, "instruction": focus + "。不要署名，勿提模型名。各项中文，不超过200字。",
                              "output": dict.fromkeys(FIELDS, "string")})
        return query(key, role, "proposal", prompt, lambda x: require(x, FIELDS), dict(zip(FIELDS, EXAMPLE[role])))
    proposals = parallel(propose)

    def judge(role):
        peers = [r for r in ROLES if r != role]
        random.Random(key + role).shuffle(peers)
        aliases = dict(zip(["A", "B"], peers))
        items = {k: proposals[r] for k, r in aliases.items()}
        shape = {"scores": [0, 0, 0, 0, 0], "hold": False, "reason": "理由", "test": "核查方法"}
        prompt = prompt_text({"task": task, "candidates": items, "output": {"A": shape, "B": shape},
                              "instruction": "分别评审，不猜作者。依次评分区分解释、对照公平、防泄漏复现、验证成本、研究增量。"
                                             "每项取整数0缺失、1部分、2完整。出现需先核查的关键问题则hold为true，给出可查证据。"})
        fixture = {k: {"scores": SCORES[r], "hold": False, "reason": "预置分数，仅验证匿名分发和排序。",
                       "test": EXAMPLE[r][3]} for k, r in aliases.items()}
        ballot = query(key, role, "review", prompt, lambda obj: review_result(obj, aliases), fixture)
        return {aliases[k]: value for k, value in ballot.items()}
    reviews = parallel(judge)
    result = {"proposals": proposals, "reviews": reviews, **aggregate(reviews)}
    c.save(c.folder(key) / "council.json", result)
    return result


def create(task, mode="api", limit=16, parent=None):
    if not task.strip() or not 6 <= limit <= 30 or len(task) > 10000:
        raise ValueError("任务长度应为 1–10000 字，调用上限应为 6–30 次")
    if parent:
        c.get(parent)
    key = c.register({"kind": "council", "task": task, "mode": mode, "call_limit": limit,
                      "models": model_ids(mode), "parent": parent})
    return key


def run(key):
    spec = c.verified(key)
    if spec["kind"] != "council" or spec["mode"] == "offline":
        raise ValueError("需要在线评议任务")
    if model_ids(spec["mode"]) != spec["models"]:
        raise ValueError("模型配置变化，请重新登记")
    with c.lock(key):
        if c.get(key)["status"] in {"awaiting_approval", "ready", "blocked", "analyzed"}:
            return key
        c.event(key, "reviewing", "三份独立方案与六份评审")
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
        if spec["kind"] != "council" or spec["mode"] == "manual" or c.get(key)["status"] not in ("awaiting_approval", "drafting"):
            raise ValueError("需要已评议、尚未完成实现的任务")
        if model_ids(spec["mode"]) != spec["models"]:
            raise ValueError("模型配置已变化")
        result = c.read(d / "council.json")
        if choice in result["hold"] or choice != result["priority"]:
            if not explanation.strip():
                raise ValueError("存在异议或选择非优先候选，需用 --reason 记录核验原因")
        approval = {"choice": choice, "reason": explanation, "digest": c.digest(result)}
        if (d / "approval.json").exists() and c.read(d / "approval.json") != approval:
            raise ValueError("审批已冻结，修改方案需新建任务")
        c.save(d / "approval.json", approval)
        c.event(key, "drafting", "仅保存候选代码，不执行")
        packet = {"task": spec["task"], "proposal": result["proposals"][choice]}
        for i in range(3):
            prompt = prompt_text({**packet, "instruction": "写出最小可测 Python 候选实现。仅纯计算函数，不读写磁盘、"
                                  "不联网、不启动其他程序。无法实现时解释局限，不伪造实验结果。",
                                  "output": {"code": "Python source", "limits": "限制"}})
            ans = query(key, "claude", f"code{i}", prompt, lambda x: require(x, ["code", "limits"]))
            c.put(d / f"candidate-{i}.py.txt", ans["code"])
            review = query(key, "codex", f"audit{i}", prompt_text({"task": spec["task"], "draft": ans,
                           "instruction": "审查计算、基线、防泄漏和边界条件。缺少实现或含危险副作用必须拒绝。",
                           "output": {"passed": False, "evidence": "依据", "test": "独立测试方法"}}), vet)
            c.save(d / f"audit-{i}.json", review)
            if review["passed"]:
                c.event(key, "ready", f"第 {i+1} 版通过模型审查，待本地验收")
                return
            packet["revision"] = {"previous": ans, "review": review}
        c.event(key, "blocked", "两轮修复后仍未通过，请人工核对")


def analyze(key, measurement_id):
    with c.lock(key):
        spec = c.verified(key)
        measurement = c.verified(measurement_id)
        if spec["kind"] != "council" or spec["mode"] == "manual" or measurement["kind"] != "paired":
            raise ValueError("使用评议编号和配对评价编号")
        if model_ids(spec["mode"]) != spec["models"] or c.get(measurement_id)["status"] != "done":
            raise ValueError("请核对模型配置及评价状态")
        from .jobs import checked_summary
        summary = checked_summary(measurement_id)
        packet = {"question": spec["task"], "metrics": summary,
                  "instruction": "只依据这些配对统计，区分相关性与因果。证据不足时标未定。只建议一个下一步。",
                  "output": {"conclusion": "结论与边界", "alternative": "竞争解释", "next": "最低成本验证"}}
        ans = query(key, "gemini", measurement_id+"-analysis", prompt_text(packet),
                    lambda x: require(x, ["conclusion", "alternative", "next"]))
        audit = query(key, "codex", measurement_id+"-check", prompt_text({"analysis": ans, "context": packet,
                      "instruction": "验证数字和推断范围，找出与分析冲突的指标。",
                      "output": {"passed": False, "evidence": "核验依据", "test": "建议反例"}}), vet)
        c.save(c.folder(key) / ("analysis-" + measurement_id + ".json"),
               {"measurement": measurement_id, "analysis": ans, "audit": audit})
        c.event(key, "analyzed" if audit["passed"] else "disputed", "已记录分析与证据复核 " + measurement_id)
