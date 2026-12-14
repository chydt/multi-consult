"""A tiny real numerical smoke test, with no external files or learned weights."""
import numpy as np


def generate(seed, k):
    rng = np.random.default_rng(seed)
    n = 64
    y, x = np.mgrid[0:n, 0:n]
    radius2 = np.fft.fftfreq(n)[:, None]**2 + np.fft.fftfreq(n)[None, :]**2
    transfer = np.exp(-2*np.pi**2*1.45**2*radius2)
    for image_id in range(12):
        target = np.full((n, n, 3), .07)
        for _ in range(7):
            cx, cy = rng.uniform(8, 56, 2)
            mask = (x-cx)**2+(y-cy)**2 <= rng.uniform(3, 13)**2
            target[mask] = rng.uniform(.12, .94, 3)
        blurred = np.fft.ifft2(np.fft.fft2(target, axes=(0, 1))*transfer[..., None], axes=(0, 1)).real
        noisy = np.clip(blurred+rng.normal(0, .008+.006*image_id, blurred.shape), 0, 1)
        yield f"demo-{image_id+1:02d}", noisy, restore(noisy, transfer, k), target


def restore(input_image, transfer, regularizer):
    filt = transfer/(np.abs(transfer)**2+regularizer)
    restored = np.fft.ifft2(np.fft.fft2(input_image, axes=(0, 1))*filt[..., None], axes=(0, 1)).real
    return np.clip(restored, 0, 1)


def prepare(d, seed, k):
    import csv
    from . import common as c
    d.mkdir(parents=True, exist_ok=True)
    for j, (sid, a, b, y) in enumerate(generate(seed, k)):
        for name, arr in zip(("base", "candidate", "reference"), (a, b, y)):
            fn = f"{sid}-{name}.npy"
            np.save(d/fn, arr, allow_pickle=False)
            with (d/(name+".csv")).open("w" if j == 0 else "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if j == 0:
                    writer.writerow(["sample_id", "path", "sha256", "split"])
                writer.writerow([sid, fn, c.sha(d/fn), "dev"])
