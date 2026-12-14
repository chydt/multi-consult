"""Manual bridge for users with chat access but no programmatic credentials."""
import json
from . import common as c, council, models


def pending(key):
    d = c.folder(key)
    return [c.read(p) for p in sorted((d/"prompts").glob("*.json"))
            if not (d/"calls"/p.name).exists()]


def start(task, scope=None):
    if not isinstance(task, str):
        raise ValueError("任务卡必须为文本")
    key = council.create(task, mode="manual", scope=scope)
    return council.run(key)


def submit(key, token, body):
    with c.lock(key):
        spec = c.verified(key)
        if spec["mode"] != "manual" or c.get(key)["status"] != "waiting":
            raise ValueError("当前任务不接受手动答复")
        req = next((r for r in pending(key) if r["hash"] == token), None)
        if req is None or not isinstance(body, str):
            raise ValueError("请求不存在或已处理，请刷新")
        answer = models.parse(body)
        payload = json.loads(req["prompt"].split("\n", 1)[1])
        council.validate(req["tag"], answer, payload, bool(spec["scope"]))
        filename = req["tag"]+"-"+req["role"]+".json"
        c.save(c.folder(key)/"calls"/filename,
               {"request_hash": token, "answer": answer, "answer_hash": c.digest(answer),
                "reported": None, "usage": None, "seconds": None})
    return council.run(key)
