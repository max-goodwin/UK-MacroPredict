
# UK MacroPredict
# Day 2: UK Inflation Analysis

import pandas as pd
import matplotlib.pyplot as plt
if __package__:
    from .config import CPI
    from .observations import clean_observations, validate_periodic_data
    from .series_stats import add_moving_averages, describe_series
else:
    from config import CPI
    from observations import clean_observations, validate_periodic_data
    from series_stats import add_moving_averages, describe_series

# -----------------------------------------
# 1. PROJECT PATHS
# -----------------------------------------

DATA_FILE = CPI["data_file"]
VALUE_COLUMN = CPI["value_column"]
CPI_TARGET = CPI["target"]
MOVING_AVERAGES = (
    (3, "three_month_average"),
    (6, "six_month_average"),
    (12, "twelve_month_average"),
)

# -----------------------------------------
# 2. LOAD THE DATA
# -----------------------------------------

def load_data():

    print("Loading UK inflation dataset...")

    df = clean_observations(pd.read_csv(DATA_FILE), VALUE_COLUMN)

    if len(df) < 6:
        raise ValueError("At least 6 observations are needed.")

    print(f"Loaded {len(df)} observations.")

    return df


def check_data_frequency(df):

    validate_periodic_data(df, VALUE_COLUMN, CPI["period_frequency"], "month", "inflation rate")

    print("\n========== DATA QUALITY CHECK ==========")
    print("Total observations:", len(df))
    print("First month:", df["date"].min().strftime("%B %Y"))
    print("Last month:", df["date"].max().strftime("%B %Y"))
    print("Missing months: 0")
    print("Duplicate months: 0")


# -----------------------------------------
# 3. CALCULATE STATISTICS
# -----------------------------------------

def calculate_statistics(df):

    stats = describe_series(df, VALUE_COLUMN)
    highest_dates = ", ".join(stats["highest_dates"].dt.strftime("%B %Y"))
    lowest_dates = ", ".join(stats["lowest_dates"].dt.strftime("%B %Y"))

    print("\n========== UK INFLATION STATISTICS ==========")

    print(f"Historical mean annual CPI inflation: {stats['mean']:.2f}%")
    print(f"Historical median annual CPI inflation: {stats['median']:.2f}%")
    print(f"Historical standard deviation (sample): {stats['sample_std']:.2f} percentage points")
    print(f"Highest recorded annual CPI inflation: {stats['highest']:.2f}% ({highest_dates})")
    print(f"Lowest recorded annual CPI inflation: {stats['lowest']:.2f}% ({lowest_dates})")

    print("=============================================")


# -----------------------------------------
# 4. CALCULATE ROLLING AVERAGE
# -----------------------------------------

def calculate_trends(df):

    # Each average uses a full window of consecutive months ending on that row.
    add_moving_averages(df, VALUE_COLUMN, MOVING_AVERAGES)

    latest = df.iloc[-1]
    previous = df.iloc[-2]

    change = latest[VALUE_COLUMN] - previous[VALUE_COLUMN]
    target_gap = latest[VALUE_COLUMN] - CPI_TARGET

    print("\n========== RECENT INFLATION TREND ==========")

    print(
        f"Latest annual CPI inflation ({latest['date']:%B %Y}): "
        f"{latest[VALUE_COLUMN]:.2f}%"
    )

    print(
        f"Previous month's annual CPI inflation ({previous['date']:%B %Y}): "
        f"{previous[VALUE_COLUMN]:.2f}%"
    )

    print(
        f"Monthly change in the annual rate: {change:+.2f} percentage points"
    )

    print(
        f"Gap from the Bank of England's {CPI_TARGET:g}% target (latest rate minus target): "
        f"{target_gap:+.2f} percentage points"
    )
    for months, column in MOVING_AVERAGES:
        average = latest[column]
        value = f"{average:.2f}%" if pd.notna(average) else "unavailable (need more months)"
        print(f"Latest {months}-month moving average of annual CPI inflation: {value}")


    print("=============================================")

    return df


# -----------------------------------------
# 5. CREATE INFLATION GRAPH
# -----------------------------------------

def create_graph(df):

    plt.figure(figsize=(12, 6))

    plt.plot(
        df["date"],
        df[VALUE_COLUMN],
        label="Annual CPI inflation",
        linewidth=1.5
    )

    plt.plot(
        df["date"],
        df["six_month_average"],
        label="Six-month rolling average",
        linewidth=2.5
    )

    plt.axhline(
        y=CPI_TARGET,
        linestyle="--",
        label=f"Bank of England {CPI_TARGET:g}% target"
    )

    plt.title(
        "UK CPI Annual Inflation Over Time",
        fontsize=15
    )

    plt.xlabel("Date")
    plt.ylabel("Inflation rate (%)")

    plt.legend()
    plt.grid(alpha=0.3)

    plt.tight_layout()

    graph_path = CPI["chart_file"]
    graph_path.parent.mkdir(exist_ok=True)
    plt.savefig(graph_path, dpi=300)

    if plt.get_backend().lower() != "agg":
        plt.show()
    plt.close()

    print(f"\nGraph saved to: {graph_path}")


# -----------------------------------------
# 6. SAVE ANALYSED DATA
# -----------------------------------------

def save_analysis(df):

    output_path = DATA_FILE.with_name(CPI["analysis_file"].name)

    # Keep the original CSV columns first for existing readers.
    columns = [
        "date", VALUE_COLUMN, "six_month_average",
        "three_month_average", "twelve_month_average",
    ]
    df.to_csv(output_path, index=False, columns=columns)

    print(f"Analysed dataset saved to: {output_path}")


# -----------------------------------------
# 7. RUN PROGRAM
# -----------------------------------------

def main():

    df = load_data()

    check_data_frequency(df)

    calculate_statistics(df)

    df = calculate_trends(df)

    create_graph(df)

    save_analysis(df)

    print("\nUK MacroPredict analysis complete!")


if __name__ == "__main__":
    main()
