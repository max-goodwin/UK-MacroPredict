"""Statistical calculations that can be used with any dated series."""

ROLLING_INDEX = "three_month_average_index"
MONTHLY_GROWTH = "month_on_month_growth_pct"
ANNUAL_GROWTH = "year_on_year_growth_pct"
ROLLING_GROWTH = "three_month_on_previous_three_month_growth_pct"


def describe_series(df, value_column, date_column="date"):
    values = df[value_column]
    highest = values.max()
    lowest = values.min()
    return {
        "mean": values.mean(),
        "median": values.median(),
        "sample_std": values.std(ddof=1),
        "highest": highest,
        "highest_dates": df.loc[values == highest, date_column],
        "lowest": lowest,
        "lowest_dates": df.loc[values == lowest, date_column],
    }


def add_moving_averages(df, value_column, windows):
    """Add trailing averages to a table whose periods are already sorted and validated."""
    for periods, column in windows:
        df[column] = df[value_column].rolling(window=periods).mean()


def analyse_index_growth(df, value_column):
    """Calculate growth for a validated, consecutive monthly index."""
    analysed = df.copy()
    index = analysed[value_column]
    analysed[MONTHLY_GROWTH] = index.pct_change(periods=1, fill_method=None) * 100
    analysed[ANNUAL_GROWTH] = index.pct_change(periods=12, fill_method=None) * 100
    add_moving_averages(analysed, value_column, [(3, ROLLING_INDEX)])
    # Compare adjacent, non-overlapping three-month windows.
    analysed[ROLLING_GROWTH] = analysed[ROLLING_INDEX].pct_change(periods=3, fill_method=None) * 100
    return analysed
