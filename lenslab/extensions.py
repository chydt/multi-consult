"""Opt-in integrations. All tracking remains on the local machine."""
from . import common as c


def graph_run(plan, evaluate, finalize):
    from langgraph.graph import StateGraph, START, END
    from typing import TypedDict

    class Progress(TypedDict):
        stage: str

    def step(name, job):
        def execute(state):
            job()
            return {"stage": name}
        return execute
    g = StateGraph(Progress)
    before = START
    for name, job in [("review", plan), ("score", evaluate), ("finish", finalize)]:
        g.add_node(name, step(name, job))
        g.add_edge(before, name)
        before = name
    g.add_edge(before, END)
    return g.compile().invoke({"stage": "start"})


def track(key):
    import mlflow
    from .jobs import checked_summary
    spec = c.verified(key)
    if c.get(key)["status"] != "done":
        raise ValueError("仅追踪已验收任务")
    stats = checked_summary(key)
    mlflow.set_tracking_uri("sqlite:///" + (c.HOME / "tracking.db").as_posix())
    name = "multi-consult"
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(c.HOME / "artifacts").as_uri())
    mlflow.set_experiment(name)
    with mlflow.start_run(run_name=key):
        mlflow.log_params({"id": key, "source_hash": spec["source_hash"], "kind": spec["kind"]})
        mlflow.log_metrics({k: v for k, v in stats.items() if type(v) in (int, float)})
        mlflow.log_artifact(str(c.folder(key)/"metrics.json"))


def sweep(count):
    import optuna
    from . import jobs
    if not 1 <= count <= 20:
        raise ValueError("合成搜索限制为 1–20 次")
    def objective(trial):
        k = trial.suggest_float("regularizer", .004, .3, log=True)
        return jobs.run(jobs.demo(42, k))["delta_db"]
    st = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=42))
    st.optimize(objective, n_trials=count)
    return {"synthetic_only": True, "best": st.best_params, "delta_db": st.best_value}
