"""Check the published V5 evaluation tables. Requires Python 3.10+."""
import csv
from collections import Counter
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


METHODS = ("V5_240000", "V4", "GameUpV2", "Bicubic", "RealESRGAN_x2plus")
METRICS = ("psnr_db", "ssim_y", "lpips", "warp_error_255")


def methods(ref):
    """Check row identity and published baselines before recomputing the comparisons."""
    data = read("methods.csv")
    require(data.keys() == ref.keys() == set(range(1, 1025)), "Missing method samples")
    groups = {}
    errors = []
    for i, row in data.items():
        original = ref[i]
        game = row["game"]
        require(original["game"] == game, f"Game mismatch at {i}")
        use_motion = bool(original["V5_240000_warp_error_255"])
        require(not use_motion or game == "ow", f"Unexpected motion score at {i}")
        groups.setdefault(game, []).append(row)
        for method in METHODS:
            for metric in METRICS:
                field = f"{method}_{metric}"
                if metric == "warp_error_255" and not use_motion:
                    require(row[field] == "", f"Unexpected valid area at {i}")
                    continue
                value = number(row, field)
                if metric == "ssim_y":
                    require(-1 <= value <= 1, f"Invalid SSIM at {i}")
                if field in original:
                    reference = number(original, field)
                    tolerance = 0.005 if metric == "psnr_db" else 1e-10
                    require(abs(value - reference) < tolerance, f"Mismatch at {i} in {field}")
                    if metric == "psnr_db":
                        errors.append(abs(value - reference))

    print("\nV5, V4, GameUpV2, bicubic, Real-ESRGAN x2plus")
    print(f"Largest change from published PSNR: {max(errors):.7f} dB")
    require(len(errors) == 4096, "Expected four PSNR cross-checks per sample")
    for game, rows in [("all", list(data.values())), *sorted(groups.items())]:
        best = {}
        for metric in METRICS:
            keys = [f"{m}_{metric}" for m in METHODS]
            scores = {int(r["sample"]): [number(r, k) for k in keys] for r in rows if r[keys[0]]}
            if metric == "warp_error_255":
                require(len(scores) == (256 if game in ("all", "ow") else 0), "Wrong motion count")
            else:
                require(len(scores) == len(rows), f"Wrong {metric} count")
            if not scores:
                continue
            means = [mean(column) for column in zip(*scores.values())]
            direction = -1 if metric in ("lpips", "warp_error_255") else 1
            differences = {i: [(v[0] - b) * direction for b in v[1:]] for i, v in scores.items()}
            best[metric] = {i for i, d in differences.items() if min(d) > 0}
            rank_counts = Counter()
            for values in scores.values():
                top = max(direction * v for v in values)
                winners = [m for m, v in zip(METHODS, values) if v * direction == top]
                rank_counts[winners[0] if len(winners) == 1 else "tie"] += 1
            require(rank_counts[METHODS[0]] == len(best[metric]), "Ranking mismatch")
            if game == "all":
                print(f"First-place counts: {[rank_counts[m] for m in METHODS]} "
                      f"(ties={rank_counts['tie']})")
            pair_wins = [sum(x > 0 for x in col) for col in zip(*differences.values())]
            print(f"{game:10} {metric:15} n={len(scores):4} "
                  + " ".join(f"{x:.6f}" for x in means)
                  + f"   V5 wins={pair_wins}  first={len(best[metric])}")
        together = set.intersection(*(best[k] for k in METRICS[:3]))
        print(f"{game:10} V5 first on all three image metrics: {len(together)} of {len(rows)}")


if __name__ == "__main__":
    validation = read("../validation.csv")
    context(validation)
    methods(validation)
