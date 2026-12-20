"""Run all six indicator pipelines and give each an independent result."""

import matplotlib

from src import analysis, bank_rate, gdp, labour, retail
from src import main as inflation
from src.archive_workflow import sync_indicator
from src.forecast_archive import ARCHIVE_PATH


def run_inflation(*, archive=True):
    result = inflation.main()
    return result if result else run_with_outcomes(analysis.main, "cpi", archive=archive)


def run_with_outcomes(pipeline, indicator, *, archive=True):
    result = pipeline()
    if not result and archive and ARCHIVE_PATH.is_file():
        first, revisions = sync_indicator(indicator)
        print(f"Forecast archive: {first} first observations and {revisions} revisions.")
    return result


def run_pipelines(pipelines, outcomes=None):
    results = []
    for name, run in pipelines:
        print(f"\n=== {name} ===", flush=True)
        reason = None
        try:
            failed = bool(run())
            if failed:
                reason = "Pipeline returned a failure status. See the update log."
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            print(reason)
            failed = True
        results.append((name, failed))
        if outcomes is not None:
            outcomes.append({"pipeline": name, "status": "failed" if failed else "ok", "error": reason})

    print("\n=== Pipeline results ===")
    for name, failed in results:
        print(f"{'FAILED' if failed else 'OK'}  {name}")
    failures = sum(failed for _, failed in results)
    print(f"{len(results) - failures}/{len(results)} succeeded.")
    return int(failures > 0)


def main(*, archive=True, outcomes=None):
    matplotlib.use("Agg")
    return run_pipelines([
        ("CPI inflation", lambda: run_inflation(archive=archive)),
        ("Real GDP", lambda: run_with_outcomes(gdp.main, "gdp", archive=archive)),
        ("Unemployment", labour.run_unemployment),
        ("Wage growth", labour.run_wages),
        ("Bank Rate", bank_rate.main),
        ("Retail sales volumes", retail.main),
    ], outcomes)


if __name__ == "__main__":
    raise SystemExit(main())
