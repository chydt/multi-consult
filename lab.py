"""Multi-Consult entry point. Execution and external transmission are separate actions."""
import argparse
import importlib.util
import sys
from pathlib import Path

from lenslab import common as c
from lenslab import jobs, council, models, protocol, registration


def doctor():
    result = models.readiness()
    result["python"] = sys.version.split()[0]
    result["packages"] = {k: importlib.util.find_spec(k) is not None for k in
                          ("numpy", "langgraph", "mlflow", "optuna")}
    return result


def main():
    p = argparse.ArgumentParser(description="Multi-Consult · 多模型实验工作台")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("doctor", "list"):
        sub.add_parser(name)
    dm = sub.add_parser("demo", help="离线合成实验")
    dm.add_argument("--seed", type=int, default=42)
    dm.add_argument("--k", type=float, default=.04)
    dm.add_argument("--engine", choices=["native", "langgraph"], default="native")
    serv = sub.add_parser("serve", help="本地工作台")
    serv.add_argument("--port", type=int, default=8765)
    serv.add_argument("--open", action="store_true")
    ev = sub.add_parser("evaluate", help="开发集配对或多组独立评价")
    ev.add_argument("--base")
    ev.add_argument("--candidate")
    ev.add_argument("--reference", required=True)
    ev.add_argument("--arm", action="append", metavar="NAME=CSV")
    ev.add_argument("--control")
    ev.add_argument("--check-note", default="", help="已完成必查项的核验依据，仅保存于本地")
    ev.add_argument("--plan", help="冻结的评议编号")
    ev.add_argument("--count", required=True, type=int)
    ev.add_argument("--approve", action="store_true", required=True)
    for name in ("show", "track", "recover", "resume", "draft", "analyze"):
        cmd = sub.add_parser(name)
        cmd.add_argument("id")
        if name == "recover":
            cmd.add_argument("--stopped", required=True, action="store_true")
        if name == "draft":
            cmd.add_argument("--choice", choices=models.ROLES, required=True)
            cmd.add_argument("--reason", default="")
            cmd.add_argument("--approve", action="store_true", required=True)
        if name == "analyze":
            cmd.add_argument("--measurement", required=True)
        if name in ("draft", "resume", "analyze"):
            cmd.add_argument("--allow-network", action="store_true")
    for action in ("preview", "freeze"):
        cmd = sub.add_parser(action, help="预览或冻结预注册")
        cmd.add_argument("id")
        cmd.add_argument("--choice", choices=models.ROLES, required=True)
        if action == "freeze":
            cmd.add_argument("--reason", default="")
            cmd.add_argument("--approve", action="store_true", required=True)
    plan = sub.add_parser("plan", help="三方独立评议脱敏任务卡")
    plan.add_argument("--brief", type=Path, required=True)
    plan.add_argument("--mode", choices=["api", "peer", "manual"], required=True)
    plan.add_argument("--limit", type=int, default=16)
    plan.add_argument("--parent")
    plan.add_argument("--scope", type=Path, help="预先锁定主比较和预算，例如 docs/scope.json")
    plan.add_argument("--cohort", type=Path, help="可选的开发集场景清单，仅在本地核验")
    plan.add_argument("--roles", type=Path, help="角色分工，例如 docs/roles.json")
    plan.add_argument("--allow-network", action="store_true")
    study = sub.add_parser("sweep")
    study.add_argument("--trials", type=int, default=5)
    a = p.parse_args()
    op = a.command
    if op == "doctor":
        return doctor()
    if op == "serve":
        from lenslab.web import serve
        return serve(a.port, a.open, doctor)
    if op == "list":
        return c.history()
    if op == "show":
        return jobs.detail(a.id)
    if op == "track":
        from lenslab.extensions import track
        return track(a.id)
    if op == "sweep":
        from lenslab.extensions import sweep
        return sweep(a.trials)
    if op == "preview":
        return registration.preview(a.id, a.choice)
    if op == "freeze":
        return registration.freeze(a.id, a.choice, a.reason)
    if op == "plan":
        if a.mode != "manual" and not a.allow_network:
            raise ValueError("联网操作需 --allow-network")
        if a.brief.suffix.lower() not in (".md", ".txt") or a.brief.stat().st_size > 40000:
            raise ValueError("只发送经过审阅的简短 .md 或 .txt 文件")
        scope = protocol.scope(c.read(a.scope)) if a.scope else None
        roles = c.read(a.roles) if a.roles else None
        if a.roles and not isinstance(roles, dict):
            raise ValueError("--roles 需要一份角色分配表")
        key = council.create(a.brief.read_text(encoding="utf-8-sig"), a.mode, a.limit, a.parent,
                             scope=scope, roles=roles, cohort=a.cohort)
        print("id =", key, flush=True)
        council.run(key)
        return jobs.detail(key)
    if op == "recover":
        return jobs.recover(a.id)
    if op in ("resume", "draft", "analyze"):
        spec = c.verified(a.id)
        if spec["mode"] not in ("manual", "offline") and not a.allow_network:
            raise ValueError("联网操作需 --allow-network")
        if op == "draft":
            council.draft(a.id, a.choice, a.reason)
        elif op == "analyze":
            council.analyze(a.id, a.measurement)
        elif spec["kind"] == "council":
            council.run(a.id)
        else:
            jobs.run(a.id)
        return jobs.detail(a.id)
    if op == "evaluate":
        if a.arm and a.control and a.base is None and a.candidate is None:
            arms = {}
            for arg in a.arm:
                name, sep, path = arg.partition("=")
                if name in arms or not sep or not path:
                    raise ValueError("请使用互异的 --arm NAME=CSV")
                arms[name] = path
            key = jobs.multi(arms, a.reference, a.control, a.count, a.plan, a.check_note)
        elif a.base and a.candidate and not a.arm and not a.control:
            key = jobs.paired([a.base, a.candidate, a.reference], a.count, a.plan, a.check_note)
        else:
            raise ValueError("请选择 --base 与 --candidate，或 --control 与多条 --arm")
    else:
        key = jobs.demo(a.seed, a.k, a.engine)
    print("id =", key, flush=True)
    return {"metrics": jobs.run(key), "directory": str(c.folder(key))}


if __name__ == "__main__":
    try:
        result = main()
        if result is not None:
            print(c.encode(result))
    except (ValueError, RuntimeError, OSError, ImportError, LookupError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
