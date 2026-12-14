"""An allowlisted evaluation process. No model output is ever passed to a shell."""
import sys
from . import common as c
from .evaluate import evaluate, load_groups


def execute(key):
    spec = c.verified(key)
    out = c.folder(key)
    if c.get(key)["status"] != "evaluating":
        raise ValueError("缺少运行登记")
    if spec["kind"] == "demo":
        from .synthetic import prepare
        tmp = out / "synthetic"
        prepare(tmp, spec["seed"], spec["regularizer"])
        files = [tmp/(x+".csv") for x in ("base", "candidate", "reference")]
    elif spec["kind"] == "paired":
        files = spec["files"]
        if [c.sha(p) for p in files] != spec["checksums"]:
            raise ValueError("清单已改变")
    else:
        raise ValueError("只允许内置实验")
    names = [*spec.get("arm_names", ["base", "candidate"]), "reference"]
    groups = load_groups(dict(zip(names, files, strict=True)), spec["count"])
    if spec.get("cohort") and c.digest(sorted(groups[names[0]])) != spec["cohort"]["ids"]:
        raise ValueError("评分场景与预注册不符")
    if spec["kind"] == "paired" and [c.sha(p) for p in files] != spec["checksums"]:
        raise ValueError("读取期间清单已改变")
    summary = evaluate(groups, out, spec.get("scope"), spec.get("prediction"))
    seal = {name: c.sha(out/name) for name in ("scenes.csv", "metrics.json")}
    if spec["kind"] == "paired":
        c.anchor(key, "evaluation", seal, create=True)
    c.save(out/"seal.json", seal)
    if "decision" in summary:
        decision = summary["decision"]
        c.put(out/"next.md", "# 开发集筛查 · 本轮结束\n\n"
              f"预注册 {spec['plan']}，评价 {key}。\n\n"
              f"主比较 {summary['primary']} 减 {summary['control']}。"
              f"{decision['verdict']}。{decision['reason']}。\n\n"
              "只需人工确认本轮记录。改变假设、预算或设计须新开一轮。\n")


if __name__ == "__main__":
    try:
        execute(sys.argv[1])
    except (ValueError, OSError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else type(exc).__name__, file=sys.stderr)
        sys.exit(2)
