"""Small immutable artifacts and a resumable, local run registry."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("LENSLAB_HOME", ROOT / ".local")).resolve()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def put(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + uuid.uuid4().hex)
    tmp.write_text(data, encoding="utf-8", newline="\n")
    tmp.replace(path)


def save(path, obj):
    put(path, encode(obj) + "\n")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def fingerprint():
    paths = [ROOT / "lab.py", *sorted((ROOT / "lenslab").glob("*.py"))]
    return digest({p.name: sha(p) for p in paths if p.is_file()})


def version():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                       stderr=subprocess.DEVNULL, timeout=5, text=True).strip()
    except (OSError, subprocess.SubprocessError):
        return "unversioned"


@contextmanager
def db():
    HOME.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(HOME / "runs.sqlite3", timeout=12)) as con, con:
        con.row_factory = sqlite3.Row
        con.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, spec TEXT, status TEXT, created INTEGER,
            updated INTEGER, detail TEXT, calls INTEGER DEFAULT 0)""")
        con.execute("""CREATE TABLE IF NOT EXISTS events (
            id TEXT, at INTEGER, stage TEXT, detail TEXT)""")
        yield con


def folder(key):
    if not re.fullmatch("[a-f0-9]{20}", key):
        raise ValueError("Invalid run id")
    return HOME / "runs" / key


def register(spec):
    spec = {**spec, "source_hash": fingerprint(), "python": sys.version.split()[0]}
    key = digest(spec)[:20]
    now = int(time.time())
    if spec.get("plan") and spec["kind"] == "paired":
        anchor(spec["plan"], "measurement", key, create=True)
    with db() as con:
        con.execute("INSERT OR IGNORE INTO runs VALUES(?,?,?,?,?,?,0)",
                    (key, encode(spec), "created", now, now, ""))
    d = folder(key)
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "spec.json").exists():
        save(d / "spec.json", {"spec": spec, "commit": version(), "id": key})
    return key


def get(key):
    with db() as con:
        item = con.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
    if not item:
        raise ValueError("Run not found")
    x = dict(item)
    x["spec"] = json.loads(x["spec"])
    return x


def history():
    with db() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,created,updated,status,detail,calls FROM runs ORDER BY updated DESC,rowid DESC LIMIT 100")]


def event(key, status, detail=""):
    now = int(time.time())
    with db() as con:
        con.execute("UPDATE runs SET status=?,updated=?,detail=? WHERE id=?", (status, now, detail, key))
        con.execute("INSERT INTO events VALUES(?,?,?,?)", (key, now, status, detail))


def reserve(key, limit):
    with db() as con:
        if not con.execute("UPDATE runs SET calls=calls+1 WHERE id=? AND calls<?",
                           (key, limit)).rowcount:
            raise ValueError("模型调用次数达到上限，已停止")


@contextmanager
def lock(key):
    # OS lock is released even after an abrupt process exit.
    path = folder(key) / "job.lock"
    with path.open("a+b") as fp:
        fp.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError("该作业正在运行，请勿重复提交") from e
        yield


def verified(key):
    d = folder(key)
    item = get(key)
    spec = item["spec"]
    if digest(spec)[:20] != key or spec != read(d / "spec.json")["spec"]:
        raise ValueError("运行参数或登记指纹已改变")
    if fingerprint() != spec["source_hash"]:
        raise ValueError("代码已变更，请创建新任务")
    return spec


def anchor(key, name, value, *, create=False):
    """Pin a single immutable artifact in the local registry, including across retries."""
    checksum = digest(value)
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS anchors (
            id TEXT, name TEXT, digest TEXT, PRIMARY KEY(id,name))""")
        if create:
            con.execute("INSERT OR IGNORE INTO anchors VALUES(?,?,?)", (key, name, checksum))
        row = con.execute("SELECT digest FROM anchors WHERE id=? AND name=?", (key, name)).fetchone()
        if not row or row[0] != checksum:
            raise ValueError(f"{name} 与首次登记不一致，变更需要新建任务")
    return checksum
