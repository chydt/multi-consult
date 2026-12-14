"""An allowlisted evaluation process. No model output is ever passed to a shell."""
import sys
from . import common as c
from .evaluate import evaluate, load_lists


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
    groups = load_lists(*files, spec["count"])
    evaluate(groups, out)
    c.save(out/"seal.json", {name: c.sha(out/name) for name in ("scenes.csv", "metrics.json")})


if __name__ == "__main__":
    try:
        execute(sys.argv[1])
    except (ValueError, OSError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else type(exc).__name__, file=sys.stderr)
        sys.exit(2)
