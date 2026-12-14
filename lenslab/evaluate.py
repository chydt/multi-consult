"""Paired, scene-weighted RGB evaluation; all label access is in this process."""
import csv
import io
import math
import re
from pathlib import Path

import numpy as np

from . import common as c


def array(path, clip):
    x = np.load(path, allow_pickle=False)
    if not isinstance(x, np.ndarray) or x.dtype.kind != "f" or x.ndim != 3 or x.shape[-1] != 3:
        raise ValueError("需要浮点 H×W×3 RGB 数组")
    if min(x.shape[:2]) < 2 or not np.isfinite(x).all():
        raise ValueError("图像过小或存在非有限值")
    if not clip and (x.min() < 0 or x.max() > 1):
        raise ValueError("参考图范围必须为 [0,1]")
    return np.clip(x.astype(np.float64), 0, 1)


def affine(x, y):
    xm, ym = x.mean((0, 1)), y.mean((0, 1))
    u = x - xm
    den = (u*u).sum((0, 1))
    gain = np.divide((u*(y-ym)).sum((0, 1)), den, out=np.zeros_like(den), where=den > 1e-20)
    return np.clip(u*gain + ym, 0, 1)


def psnr(x, y):
    mse = float(np.square(x-y).mean())
    return -10*math.log10(mse) if mse else None


def bands(x, y):
    err = x-y
    h, w = err.shape[:2]
    r = np.hypot(np.fft.fftfreq(h)[:, None], np.fft.fftfreq(w)[None, :])
    power = np.abs(np.fft.fft2(err, axes=(0, 1), norm="ortho"))**2
    masks = (r == 0, (r > 0) & (r <= 1/32), (r > 1/32) & (r <= 1/8), r > 1/8)
    values = [float(power[m].sum()/err.size) for m in masks]
    if not math.isclose(sum(values), float(np.square(err).mean()), abs_tol=1e-12, rel_tol=1e-10):
        raise ValueError("频域能量检查失败")
    return dict(zip(("dc", "smooth", "structure", "fine"), values))


def load_lists(base, candidate, reference, count):
    """Each manifest is a separate frozen UTF-8 CSV with sample_id,path,sha256,split."""
    groups = {}
    for name, csv_path in zip(("base", "candidate", "reference"), (base, candidate, reference)):
        p = Path(csv_path)
        entries = {}
        seen = set()
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ["sample_id", "path", "sha256", "split"]:
                raise ValueError("清单表头必须为 sample_id,path,sha256,split")
            for line in reader:
                sid = line["sample_id"]
                if line["split"] != "dev" or not re.fullmatch("[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}", sid):
                    raise ValueError("只允许有效开发集编号与 dev 划分")
                image = (p.parent / line["path"]).resolve(strict=True)
                if sid in entries or image in seen or image.suffix.lower() != ".npy":
                    raise ValueError("编号、文件重复或格式不符")
                if not re.fullmatch("[0-9a-f]{64}", line["sha256"]):
                    raise ValueError("缺少 SHA-256 校验值")
                entries[sid] = (image, line["sha256"])
                seen.add(image)
        if len(entries) != count or (groups and set(entries) != set(groups["base"])):
            raise ValueError("场景数量或编号集合不一致")
        groups[name] = entries
    return groups


def compare(a, b, y, sid):
    if a.shape != y.shape or b.shape != y.shape:
        raise ValueError("图像形状不一致")
    row = {"sample_id": sid}
    for name, x in (("base", a), ("candidate", b)):
        row[name] = psnr(x, y)
        row[name+"_matched"] = psnr(affine(x, y), y)
        spec = bands(x, y)
        row.update({name+"_"+k: v for k, v in spec.items()})
        row[name+"_detail"] = spec["structure"] + spec["fine"]
    for suffix in ("", "_matched"):
        u, v = row["base"+suffix], row["candidate"+suffix]
        row["delta"+suffix] = None if None in (u, v) else v-u
    return row


def summarize(rows):
    n = len(rows)
    if not n:
        raise ValueError("空结果")
    def mean(k):
        values = [r[k] for r in rows]
        return math.fsum(values)/n if None not in values else None
    d, dm = mean("delta"), mean("delta_matched")
    retention = dm/d if d is not None and d > 1e-8 and dm is not None else None
    a, b = mean("base_detail"), mean("candidate_detail")
    ratio = b/a if a > 1e-20 else None
    better = sum(r["candidate_detail"] < r["base_detail"] for r in rows)
    signal = "undecided"
    if retention is not None and ratio is not None:
        if retention <= 0.25 and ratio >= 1:
            signal = "photometry"
        elif retention >= 0.75 and ratio <= 0.95 and better >= math.ceil(n*0.60):
            signal = "frequency"
    valid = [r["delta"] for r in rows if r["delta"] is not None]
    return {"scenes": n, "base_db": mean("base"), "candidate_db": mean("candidate"), "delta_db": d,
            "improved": sum(x > 0 for x in valid), "damaged": sum(x < 0 for x in valid),
            "tied": valid.count(0.0), "undefined": n-len(valid), "matched_delta_db": dm,
            "retention": retention, "detail_ratio": ratio, "detail_improved": better, "route": signal}


def evaluate(groups, out):
    rows = []
    for sid in sorted(groups["base"]):
        images = []
        for name in ("base", "candidate", "reference"):
            p, expected = groups[name][sid]
            if c.sha(p) != expected:
                raise ValueError("输入文件指纹已变化")
            images.append(array(p, clip=name != "reference"))
        rows.append(compare(*images, sid))
    summary = summarize(rows)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    c.put(out / "scenes.csv", buf.getvalue())
    c.save(out / "metrics.json", summary)
    return summary
