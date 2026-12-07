"""Plot the capacity sweep from two existing measurement CSVs."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--small", type=Path, required=True, help="4 KiB guest CSV"
)
parser.add_argument(
    "--large", type=Path, required=True, help="2 MiB guest CSV"
)
parser.add_argument("--out", type=Path, required=True, help="New PNG file")
args = parser.parse_args()
target = args.out.resolve()
if "m5out" in target.parts or target.suffix.lower() != ".png":
    parser.error("--out must be a PNG outside any m5out directory")


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


small = read(args.small)
large = read(args.large)
fig, axs = plt.subplots(
    3, 1, figsize=(9, 10), layout="constrained", sharex=True
)
colors = dict(
    native="#3f4e64", stage1="#9b4a00", combined="#007775", hybrid="#9c427a"
)
for ax, rows, title in zip(
    axs[1:], (small, large), ("4 KiB guest pages", "2 MiB guest data pages")
):
    for mode, col in colors.items():
        data = [r for r in rows if r["arm"] == mode]
        ax.plot(
            [int(r["pages"]) for r in data],
            [float(r["cycles_per_load"]) for r in data],
            color=col,
            label=mode,
            marker=".",
            markersize=5,
        )
    ax.set_title(title, loc="left")
    ax.set_ylabel("ROI cycles / dependent load")
axs[1].legend(ncol=4, loc="upper left")
for mode, label in [
    ("combined", "Native, guest-stage and combined"),
    ("hybrid", "Hybrid"),
]:
    data = [r for r in small if r["arm"] == mode]
    axs[0].plot(
        [int(r["pages"]) for r in data],
        [
            (int(r["dtb_starts::guest"]) - int(r["pages"]))
            / (8192 - int(r["pages"]))
            for r in data
        ],
        color=colors[mode],
        label=label,
        marker=".",
    )
axs[0].set_title(
    "4 KiB guest pages · data walks after the first lap", loc="left"
)
axs[0].set_ylabel("Share of repeat loads walking")
axs[0].yaxis.set_major_formatter(PercentFormatter(1))
axs[0].legend(loc="upper left")
for ax in axs:
    ax.grid(axis="y", alpha=0.22)
    ax.spines[["right", "top"]].set_visible(False)
    ax.set_xlim(0, 2075)
axs[-1].set_xticks([0, 256, 512, 768, 1024, 1280, 1536, 1792, 2048])
axs[-1].set_xlabel("Distinct 4 KiB data regions in the shuffled cycle")
fig.suptitle("Translation capacity and caching strategy", fontsize=17)
with target.open("xb") as output:
    fig.savefig(output, format="png", dpi=160)
