"""Plot interval coverage, width and score on paired forecast origins."""

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def save_comparison_chart(summary, title, path, labels):
    """Show both nominal levels for the point model already selected at each horizon."""
    metrics = (
        ("coverage_pct", "Empirical coverage"),
        ("average_width_pp", "Average width (pp)"),
        ("mean_interval_score_pp", "Mean interval score (pp)"),
    )
    styles = (
        {"color": "#536170", "linestyle": "--", "marker": "s"},
        {"color": "#163b62", "linestyle": "-", "marker": "o"},
        {"color": "#2376ac", "linestyle": "-", "marker": "^"},
        {"color": "#426b84", "linestyle": ":", "marker": "D"},
    )
    fig, axes = plt.subplots(3, 2, figsize=(11, 9), sharex=True, sharey="row")
    fig.subplots_adjust(left=0.105, right=0.97, top=0.815, bottom=0.13, hspace=0.5, wspace=0.18)
    fig.text(0.105, 0.95, f"{title} uncertainty", fontsize=19, fontweight="bold", color="#152438")
    fig.text(0.105, 0.91, "Exploratory comparison on the previously evaluated final period",
             fontsize=11, color="#465568")

    for col, level in enumerate((80, 95)):
        level_data = summary[summary["nominal_level_pct"].eq(level)]
        horizons = sorted(level_data["horizon_months"].unique())
        for row, (metric, axis_label) in enumerate(metrics):
            ax = axes[row, col]
            for (method, label), style in zip(labels.items(), styles):
                series = level_data.loc[level_data["method"].eq(method)].sort_values("horizon_months")
                ax.plot(series["horizon_months"], series[metric], **style, label=label,
                        linewidth=1.55, markersize=4)
            ax.set_title(f"{level}% intervals", loc="left", fontsize=10, fontweight="bold")
            if col == 0:
                ax.set_ylabel(axis_label, fontsize=9, color="#314256")
            if row == 0:
                ax.axhline(level, color="#9ca8b4", linewidth=0.8, zorder=0)
                ax.yaxis.set_major_formatter(PercentFormatter(100, decimals=0))
                ax.set_ylim(0, 104)
            else:
                ax.set_ylim(0, max(1, 1.08 * summary[metric].max()))
            if row == 2:
                ax.set_xlabel("Forecast horizon (months)", color="#465568", fontsize=9)
            ax.set_xticks(horizons)
            ax.spines[["top", "right"]].set_visible(False)
            ax.spines[["left", "bottom"]].set_color("#c9d1db")
            ax.tick_params(axis="both", colors="#465568", length=0, labelsize=9)
            ax.grid(axis="y", color="#e5e9ef", linewidth=0.65)

    handles, names = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, names, loc="upper left", bbox_to_anchor=(0.102, 0.895),
               frameon=False, ncol=4, fontsize=9)
    fig.text(0.105, 0.055, "Each horizon uses the original validation-selected model and identical scored origins.",
             fontsize=9, color="#465568")
    fig.text(0.105, 0.029, "Lower interval scores are better. Coverage uses revised data and assumed historical release dates.",
             fontsize=9, color="#465568")
    fig.savefig(path, dpi=170, facecolor="white")
    plt.close(fig)
