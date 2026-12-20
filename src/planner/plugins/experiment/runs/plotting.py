"""Standalone plotting of stored comparison statistics; never executes a model.

Copy distributed as plotting.py beside protocol.json and analysis.json.
Usage: python plotting.py --directory . --formats svg pdf png
"""

import argparse
import json
from pathlib import Path


def plot_saved(protocol, analysis, directory, formats, *, check=lambda: None):
    """Render one metric per figure, with family-level CI and missing pairs visible."""
    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    directory = Path(directory)
    formats = tuple(sorted(set(formats)))
    if not formats or not set(formats) <= {"svg", "pdf", "png"}:
        raise ValueError("1933_PLOT_FORMAT_UNSUPPORTED: formats must contain svg, pdf or png")
    if analysis["protocol_hash"] != protocol["protocol_hash"]:
        raise ValueError("1934_PLOT_PROTOCOL_MISMATCH: analysis belongs to a different protocol")
    outputs = []
    metrics = {row["metric_id"]: row for row in protocol["metrics"]}
    with rc_context({"svg.hashsalt": analysis["protocol_hash"], "text.usetex": False,
                     "text.parse_math": False, "font.family": "DejaVu Sans"}):
        for index, metric_id in enumerate(protocol["aggregation"]["plots"]):
            rows = [row for row in analysis["comparisons"] if row["metric_id"] == metric_id]
            # Paginate comparisons rather than allocate a figure proportional to an unbounded matrix.
            for page, start in enumerate(range(0, len(rows), 12)):
                check()
                selected = rows[start:start + 12]
                fig = Figure(figsize=(8, max(3, .5 * len(selected) + 1.5)), layout="constrained")
                fig.get_layout_engine().set(rect=(0, .10, 1, .90))
                FigureCanvasAgg(fig)
                ax = fig.subplots()
                labels = []
                for position, row in enumerate(selected):
                    estimate = row["improvement"]
                    labels.append(f'{row["candidate"]} vs {row["baseline"]} / {row["split"]}\n'
                                  f'{row["complete_pairs"]}/{row["expected_pairs"]} pairs, '
                                  f'{estimate["families"]} families')
                    if estimate["mean"] is None:
                        ax.text(.02, position, "No comparable measurements", transform=ax.get_yaxis_transform())
                    else:
                        ax.plot(estimate["mean"], position, "o", color="#1f5a85")
                        if estimate["interval"] is not None:
                            ax.hlines(position, *estimate["interval"], color="#1f5a85", linewidth=2)
                        else:
                            ax.annotate("CI unavailable", (estimate["mean"], position), xytext=(6, 5),
                                        textcoords="offset points", fontsize=8)
                ax.set_yticks(range(len(selected)), labels)
                ax.invert_yaxis()
                ax.axvline(0., color="gray", linewidth=.7)
                ax.grid(axis="x", alpha=.25)
                ax.set_xlabel(f'Signed improvement [{metrics[metric_id]["unit"]}]; positive favours candidate')
                ax.set_title(metrics[metric_id]["label"] + " — independent family means")
                fig.text(.01, .02, "Conditional on valid paired measurements; excluded runs remain in the tables.", fontsize=7)
                for extension in formats:
                    check()
                    path = directory / f"comparison-{index + 1:03d}-{page + 1:03d}.{extension}"
                    metadata = ({"Creator": "APS stored experiment report", "CreationDate": None, "ModDate": None}
                                if extension == "pdf" else {"Date": None} if extension == "svg"
                                else {"Software": "APS stored experiment report"})
                    fig.savefig(path, format=extension, dpi=160, metadata=metadata)
                    outputs.append(path)
                fig.clear()
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("."))
    parser.add_argument("--formats", nargs="+", choices=("svg", "pdf", "png"), default=("svg", "pdf", "png"))
    options = parser.parse_args()
    protocol = json.loads((options.directory / "protocol.json").read_text(encoding="utf-8"))
    analysis = json.loads((options.directory / "analysis.json").read_text(encoding="utf-8"))
    plot_saved(protocol, analysis, options.directory, options.formats)


if __name__ == "__main__":
    main()
