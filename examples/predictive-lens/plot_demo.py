"""Redraw the included anomaly figure from the checkpoint and logged callback events."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from matplotlib.lines import Line2D

from data import series
from experiment import WARMUP, replay
from lens import Lens


def main():
    result_dir = Path("results")
    run = json.loads((result_dir / "experiment.json").read_text())
    demo = run["anomaly"]
    x, _ = series(run["split_seeds"]["demo"], 1, 512)
    injections = {int(i): amplitude for i, amplitude in demo["injections"].items()}
    for t, amplitude in injections.items():
        x[0, t] += amplitude
    model = Lens().eval()
    model.load_state_dict(torch.load(result_dir / "lens.pt", weights_only=True, map_location="cpu"))
    torch.set_num_threads(1)
    pred = replay(model, x[:, :-1], torch.device("cpu"))[0, WARMUP-1:]
    t = np.arange(WARMUP, x.shape[1])
    obs = x[0, WARMUP:]
    score = np.abs(pred - obs)
    fig, (ax, residual) = plt.subplots(2, 1, figsize=(10.6, 5.1), sharex=True,
                                       gridspec_kw={"height_ratios": [2.1, 1]})
    fig.subplots_adjust(left=.085, right=.985, bottom=.12, top=.77, hspace=.22)
    fig.text(.085, .945, "When REFLEX requests an investigation", fontsize=17, weight="bold", color="#17283b")
    fig.text(.085, .888, "One held-out stream  ·  one-step forecasts  ·  first 48 observations used for warm-up",
             fontsize=10, color="#465669")
    teal, ink, red, amber = "#077e83", "#33465f", "#b4384b", "#b5670e"
    ax.plot(t, obs, lw=1.05, color=ink, alpha=.83)
    ax.plot(t, pred, lw=1., color=teal, linestyle="--")
    residual.plot(t, score, lw=.95, color=ink)
    residual.axhline(demo["threshold"], color=teal, lw=1.2, ls="--")
    for event in demo["events"]:
        i = event["index"]
        style = dict(marker="o" if i in injections else "D", s=39,
                     color=red if i in injections else amber, edgecolor="white", lw=.7, zorder=4)
        ax.scatter(i, x[0, i], **style)
        residual.scatter(i, abs(event["residual"]), **style)
    legend = [Line2D([], [], color=ink, label="Observed"), Line2D([], [], ls="--", color=teal, label="Prior forecast"),
              Line2D([], [], ls="", marker="o", color=red, label="Injected spike triggered"),
              Line2D([], [], ls="", marker="D", color=amber, label="Additional alert")]
    fig.legend(handles=legend, bbox_to_anchor=(.078,.857), loc="upper left", ncol=4, frameon=False, fontsize=9)
    residual.text(52, demo["threshold"]+.19, f"Threshold  {demo['threshold']:.2f}",
                  color=teal, fontsize=8, va="bottom", bbox=dict(facecolor="white", edgecolor="none", pad=1))
    ax.set_ylabel("Signal value")
    residual.set_ylabel("Absolute error")
    residual.set_xlabel("Observation index")
    residual.set_ylim(bottom=-.3)
    for axis in [ax, residual]:
        axis.spines[["top","right"]].set_visible(False)
        axis.spines[["left","bottom"]].set_color("#aeb8c1")
        axis.grid(axis="y", color="#e1e7eb", lw=.7)
        axis.tick_params(labelsize=9, color="#aeb8c1")
        axis.set_axisbelow(True)
        axis.margins(x=.005)
    fig.savefig(result_dir / "reactions.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
