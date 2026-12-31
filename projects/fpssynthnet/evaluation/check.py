"""Check the published V5 evaluation tables. Requires Python 3.10+."""
import csv
from math import isfinite
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    indexed = {int(row["sample"]): row for row in rows}
    require(len(rows) == len(indexed), f"Duplicate sample in {name}")
    return indexed


def number(row, field):
    value = float(row[field])
    require(isfinite(value), f"Non-finite {field} at sample {row['sample']}")
    return value


def show(title, pairs, lower=False):
    a, b = zip(*pairs)
    delta = [(y - x if lower else x - y) for x, y in pairs]
    print(f"{title:10} n={len(pairs):4} real={mean(a):.6f} repeated={mean(b):.6f} "
          f"gain={mean(delta):+.6f} median={median(delta):+.6f} "
          f"wins={sum(d > 0 for d in delta)} ties={delta.count(0)}")
    if lower:
        print(f"Mean error reduction = {100 * (1 - mean(a) / mean(b)):.3f}%")
    elif title == "All":
        print(f"Within 0.10 dB = {sum(abs(d) <= 0.10 for d in delta)}")


def context(ref):
    frames = read("frame-context.csv")
    motion = read("motion-context.csv")
    field = "V5_240000_warp_error_255"
    expected = {i for i, row in ref.items() if row["game"] == "ow" and row[field]}
    require(frames.keys() == ref.keys() == set(range(1, 1025)), "Missing frame data")
    require(motion.keys() == expected and len(expected) == 256, "Motion mask mismatch")
    games = {}
    for i, row in frames.items():
        require(ref[i]["game"] == row["game"], f"Game mismatch at {i}")
        real = number(row, "five_psnr")
        require(real == number(row, "reference_psnr") == number(ref[i], "V5_240000_psnr_db"),
                f"PSNR mismatch at {i}")
        games.setdefault(row["game"], []).append((real, number(row, "repeated_psnr")))
    for name, pairs in sorted(games.items()):
        show(name, pairs)
    show("All", [pair for pairs in games.values() for pair in pairs])
    errors = []
    for i, row in motion.items():
        real = number(row, "real_error_255")
        repeated = number(row, "repeated_error_255")
        require(real == number(row, "previously_published") == number(ref[i], field),
                f"Motion error mismatch at {i}")
        require(abs(repeated - real - number(row, "error_reduction")) < 1e-10,
                f"Motion delta mismatch at {i}")
        errors.append((real, repeated))
    show("OW motion", errors, lower=True)


if __name__ == "__main__":
    validation = read("../validation.csv")
    context(validation)
