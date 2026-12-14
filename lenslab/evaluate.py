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
    return load_groups({"base": base, "candidate": candidate, "reference": reference}, count)


def load_groups(files, count):
    groups = {}
    outputs = set()
    for name, csv_path in files.items():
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
                stat = image.stat()
                ident = (stat.st_dev, stat.st_ino) if stat.st_ino else image
                if sid in entries or ident in seen or image.suffix.lower() != ".npy":
                    raise ValueError("编号、文件重复或格式不符")
                if not re.fullmatch("[0-9a-f]{64}", line["sha256"]):
                    raise ValueError("缺少 SHA-256 校验值")
                entries[sid] = (image, line["sha256"])
                seen.add(ident)
        if len(entries) != count or (groups and set(entries) != set(next(iter(groups.values())))):
            raise ValueError("场景数量或编号集合不一致")
        groups[name] = entries
        if name == "reference" and seen.intersection(outputs):
            raise ValueError("参考文件不得同时用作预测输出")
        outputs.update(seen)
    return groups


def ssim(x, y):
    """RGB mean of 11x11 valid-window SSIM, Gaussian sigma 1.5, population moments."""
    if min(x.shape[:2]) < 11:
        return None
    k = np.exp(-.5 * (np.arange(-5, 6) / 1.5)**2)
    k /= k.sum()

    def blur(z):
        for axis in (1, 0):
            z = np.einsum("ijk,k->ij", np.lib.stride_tricks.sliding_window_view(z, 11, axis=axis), k)
        return z

    values = []
    for i in range(3):
        a, b = x[..., i], y[..., i]
        u, v = blur(a), blur(b)
        cov = blur(a*b) - u*v
        variance = (blur(a*a) - u*u) + (blur(b*b) - v*v)
        luminance = (2*u*v + .01**2) / (u*u + v*v + .01**2)
        values.append(float(np.mean(luminance * ((2*cov + .03**2) / (variance + .03**2)))))
    return math.fsum(values) / 3


def measure(x, y):
    if x.shape != y.shape:
        raise ValueError("图像形状不一致")
    spec = bands(x, y)
    return {"": psnr(x, y), "_matched": psnr(affine(x, y), y), "_ssim": ssim(x, y),
            "_detail": spec["structure"] + spec["fine"], **{"_"+k: v for k, v in spec.items()}}


def row_for(a, b, sid):
    row = {"sample_id": sid}
    for name, values in (("base", a), ("candidate", b)):
        row.update({name+k: v for k, v in values.items()})
    for suffix in ("", "_matched", "_ssim"):
        u, v = a[suffix], b[suffix]
        row["delta"+suffix] = None if None in (u, v) else v-u
    return row


def compare(a, b, y, sid):
    return row_for(measure(a, y), measure(b, y), sid)


DRAWS = 10000
SEED = 42


def interval(deltas):
    """Percentile interval over paired scene differences. Bounded working memory."""
    n = len(deltas)
    if n < 2 or None in deltas:
        return None
    rng = np.random.default_rng(SEED)
    values = np.asarray(deltas, dtype=np.float64)
    means = np.empty(DRAWS)
    for start in range(0, DRAWS, 128):
        chunk = means[start:start+128]
        idx = rng.integers(0, n, size=(len(chunk), n))
        chunk[:] = values[idx].mean(axis=1)
    return np.quantile(means, [.025, .975]).tolist()


def summarize(rows, margin=0):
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
    return {"ci95_db": interval([r["delta"] for r in rows]), "damage_db": margin,
            "damaged_over_margin": sum(x < -margin for x in valid),
            "base_ssim": mean("base_ssim"), "candidate_ssim": mean("candidate_ssim"),
            "delta_ssim": mean("delta_ssim"), "scenes": n, "base_db": mean("base"), "candidate_db": mean("candidate"), "delta_db": d,
            "improved": sum(x > 0 for x in valid), "damaged": sum(x < 0 for x in valid),
            "tied": valid.count(0.0), "undefined": n-len(valid), "matched_delta_db": dm,
            "retention": retention, "detail_ratio": ratio, "detail_improved": better, "route": signal}


def evaluate(groups, out, card=None, prediction=None):
    """Read each array once for scoring, compare every arm to the same control."""
    from . import protocol
    control, primary, *others = [k for k in groups if k != "reference"]
    rows = {name: [] for name in [primary, *others]}

    def load(name, sid):
        p, expected = groups[name][sid]
        if c.sha(p) != expected:
            raise ValueError("输入文件指纹已变化")
        return array(p, clip=name != "reference")

    for sid in sorted(groups[control]):
        y = load("reference", sid)
        baseline = measure(load(control, sid), y)
        for name in rows:
            row = row_for(baseline, measure(load(name, sid), y), sid)
            rows[name].append({**row, "control": control, "arm": name})
    margin = card["damage_db"] if card else 0
    stats = {k: summarize(v, margin) for k, v in rows.items()}
    # Keep top-level metrics compatible with the original two-arm API.
    summary = {**stats[primary], "control": control, "primary": primary, "arms": stats,
               "bootstrap": {"seed": SEED, "draws": DRAWS, "unit": "scene", "method": "percentile"}}
    if card:
        summary["decision"] = protocol.verdict(summary, card)
        if prediction is not None:
            observed = summary["delta_db"]
            summary["forecast"] = {"expected_db": prediction, "observed_db": observed,
                                   "error_db": None if observed is None else observed - prediction}
    # Compare directly to each auxiliary group, not by subtracting interval endpoints.
    summary["primary_vs_other"] = {}
    for name in others:
        differences = [x["candidate"] - y["candidate"]
                       if None not in (x["candidate"], y["candidate"]) else None
                       for x, y in zip(rows[primary], rows[name])]
        summary["primary_vs_other"][name] = {
            "delta_db": None if None in differences else math.fsum(differences) / len(differences),
            "ci95_db": interval(differences)}
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[primary][0].keys(), lineterminator="\n")
    writer.writeheader()
    for values in rows.values():
        writer.writerows(values)
    c.put(out / "scenes.csv", buf.getvalue())
    c.save(out / "metrics.json", summary)
    return summary
