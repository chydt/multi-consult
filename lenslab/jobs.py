"""Local job queue and fixed execution rules."""
import csv
import os
import subprocess
import sys
from pathlib import Path

from . import common as c
from . import council, models, protocol, registration


def demo(seed=42, regularizer=.04, engine="native"):
    if type(seed) is not int or not 0 <= seed <= 999999 or not .001 <= regularizer <= .5:
        raise ValueError("演示参数越界")
    if engine not in ("native", "langgraph"):
        raise ValueError("未知编排器")
    return c.register({"kind": "demo", "task": council.GOAL, "mode": "offline", "count": 12,
                       "models": models.model_ids("offline"), "engine": engine, "call_limit": 0,
                       "seed": seed, "regularizer": regularizer})


def paired(paths, count, plan=None, check_note=""):
    if len(paths) != 3:
        raise ValueError("要求三份清单")
    return multi({"base": paths[0], "candidate": paths[1]}, paths[2], "base", count, plan, check_note)


def multi(arms, reference, control, count, plan=None, check_note=""):
    """The first non-control arm is the primary candidate, also locked for unscoped runs."""
    protocol.integer(count, "场景数", 1, 5000)
    if control not in arms:
        raise ValueError("请选择清单内的对照组")
    names = protocol.arm_names([control] + [k for k in arms if k != control])
    if plan is None and check_note:
        raise ValueError("--check-note 须与 --plan 同用")
    link = registration.bind(plan, names, count, check_note) if plan is not None else {}
    paths = [Path(x).resolve(strict=True) for x in [*(arms[n] for n in names), reference]]
    if any(a.samefile(b) for i, a in enumerate(paths) for b in paths[:i]):
        raise ValueError("各组与参考清单必须独立")
    if link.get("cohort"):
        with paths[0].open(encoding="utf-8-sig", newline="") as f:
            ids = [row.get("sample_id") or "" for row in csv.DictReader(f)]
        if c.digest(sorted(ids)) != link["cohort"]["ids"]:
            raise ValueError("场景编号集合与预注册不符")
    key = c.register({"kind": "paired", "mode": "offline", "count": count,
                      "task": "已保存的开发集输出配对评价", "files": list(map(str, paths)),
                      "arm_names": names, "checksums": [c.sha(x) for x in paths], "engine": "native",
                      "call_limit": 0, "models": {}, **link})
    return key


def checked_summary(key):
    path = c.folder(key)
    seal = c.read(path / "seal.json")
    spec = c.get(key)["spec"]
    if "arm_names" in spec:
        c.anchor(key, "evaluation", seal)
    if spec.get("plan"):
        c.anchor(spec["plan"], "measurement", key)
        if c.digest(registration.read(spec["plan"])) != spec["approval"]:
            raise ValueError("预注册已改变")
    if set(seal) != {"scenes.csv", "metrics.json"} or any(
            c.sha(path/n) != expected for n, expected in seal.items()):
        raise ValueError("评价产物校验失败，请保留现场再核对")
    return c.read(path / "metrics.json")


def _evaluate(key):
    c.event(key, "evaluating", "独立进程检查输入并评分")
    names = ("PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "USERPROFILE", "HOME",
             "SYSTEMDRIVE", "LOCALAPPDATA", "APPDATA", "LANG", "LD_LIBRARY_PATH")
    env = {k: os.environ[k] for k in names if k in os.environ}
    env.update(LENSLAB_HOME=str(c.HOME), PYTHONIOENCODING="utf-8", OPENBLAS_NUM_THREADS="1",
               PYTHONNOUSERSITE="1")
    res = subprocess.run([sys.executable, "-m", "lenslab.worker", key], env=env, cwd=c.ROOT,
                         timeout=900, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode:
        c.put(c.folder(key)/"failure.log", res.stderr)
        raise ValueError("评价未通过。请检查编号、划分、数值与指纹。详见本地 failure.log")
    return checked_summary(key)


def run(key):
    with c.lock(key):
        spec = c.verified(key)
        d = c.folder(key)
        if spec["kind"] not in ("paired", "demo"):
            raise ValueError("不允许执行此类任务")
        if spec.get("plan"):
            c.anchor(spec["plan"], "measurement", key)
            if c.digest(registration.read(spec["plan"])) != spec["approval"]:
                raise ValueError("预注册已改变")
        if c.get(key)["status"] == "done":
            return checked_summary(key)
        if c.get(key)["status"] == "evaluating" and not (d / "seal.json").exists():
            raise ValueError("状态不明，请先核对原进程。确认已停止后用 recover --stopped")
        def plan():
            if spec["kind"] == "demo":
                c.event(key, "reviewing", "使用离线样例验证匿名评审，不调用外部模型")
                council.council(key, spec["task"])

        def evaluate():
            if not (d / "seal.json").exists():
                _evaluate(key)

        def finalize():
            metrics = checked_summary(key)
            c.event(key, "done", "已核验逐景表及汇总表 · " + metrics["route"])

        try:
            if spec["engine"] == "langgraph":
                from .extensions import graph_run
                graph_run(plan, evaluate, finalize)
            else:
                plan()
                evaluate()
                finalize()
            return checked_summary(key)
        except Exception as exc:
            c.event(key, "failed", str(exc)[:200])
            raise


def recover(key):
    with c.lock(key):
        c.verified(key)
        if c.get(key)["status"] != "evaluating":
            raise ValueError("仅恢复中断且确认原进程已停止的评价任务")
        c.event(key, "interrupted", "操作者确认原进程停止")
    return run(key)


def detail(key):
    state = c.get(key)
    d = c.folder(key)
    spec = state.pop("spec")
    state.update({k: spec[k] for k in ("kind", "mode", "seed", "regularizer", "count", "parent", "scope", "plan", "call_limit", "roles")
                  if k in spec})
    with c.db() as con:
        state["events"] = [dict(r) for r in con.execute(
            "SELECT * FROM events WHERE id=? ORDER BY rowid", (key,))]
    if spec["kind"] == "council":
        state["question"] = spec["task"]
    if spec["mode"] == "manual":
        from .relay import pending
        state["pending"] = pending(key)
    if (d/"council.json").exists():
        state["council"] = c.read(d/"council.json")
        if (d/"preregistration.json").is_file():
            state["registration"] = registration.read(key)
    if state["status"] == "done":
        state["metrics"] = checked_summary(key)
        with (d/"scenes.csv").open(encoding="utf-8") as f:
            state["rows"] = list(csv.DictReader(f))
    return state
