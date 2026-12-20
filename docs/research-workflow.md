# Local research workflow

Run these commands from the repository root. Start with the [installation instructions](../README.md#installation). Local updates require access to the official data endpoints. The public dashboard reads the bundled snapshot.

## Unified economic analysis

Open **Analysis** and choose a reference-month range and a correlation method. The heatmap compares observations for the same reference month. Choose any pair for the scatter plot, the 0–24 month lag chart and trailing 12-, 24-, 36- or 60-month correlations. A positive lag pairs X in month `t` with Y in month `t + lag`. Both monthly references must be inside the selected range. The rolling plot is dated at the later series' reference month.

The monthly dataset spans the union of all six histories. Missing observations stay blank. Labour estimates use the end month of their rolling three-month windows while retaining the original ONS label and both boundary dates. Bank Rate retains its verified month-end and the business date used for it. The dataset retains original values and the accompanying JSON identifies units, geography, source and retrieval metadata for each series.

| Indicator | Measure used in correlations |
| --- | --- |
| CPI | Published annual CPI inflation (%) |
| GDP and retail sales | Annual percentage growth from their volume indices (%) |
| Unemployment | Change in the published three-month rate from the window ending 12 months earlier (percentage points) |
| Regular pay | Published annual nominal growth for the three-month window (%) |
| Bank Rate | Change from 12 months earlier in the verified month-end rate (percentage points) |

Pearson measures linear association. Spearman computes Pearson correlation on the paired ranks, using average ranks for ties. Each coefficient uses only months with both values available. The charts and tables report the number of pairs. Fewer than three pairs or a constant series produce an undefined result. Rolling windows span calendar months and use the available pairs within each window, so the pair count can be smaller than the window length.

**Correlation does not establish causation.** Published labour estimates share months across adjacent windows. Annual changes and rolling correlations also share underlying data, so paired-month counts are not counts of independent observations. Autocorrelation, common shocks and searching across many lags can produce apparent patterns. The charts provide descriptive coefficients without significance tests or causal inference. [ONS Labour Force Survey guidance](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/articles/singlemonthlabourforcesurveyestimates/july2019) · [NIST on autocorrelation](https://itl.nist.gov/div898/handbook/eda/section3/eda35c.htm)

**Reference month and historical availability are separate.** This analysis uses the current saved versions of earlier observations. CPI and retail are generally published in a later release, GDP arrives with a lag and can be revised, and labour estimates are released after their rolling windows close. The JSON retains the latest recorded release information, which does not establish when each historical figure first became available. A historical forecast exercise would require release dates and archived versions of each series as they existed at the cutoff. A reference-month date filter or lag setting cannot reconstruct that information. [ONS National Accounts revisions policy](https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/revisions/revisionspoliciesforeconomicstatistics/nationalaccountsrevisionspolicyupdateddecember2017) · [FRED on real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)

The Analysis tab offers both files for download. To regenerate `data/uk_macro_monthly_analysis.csv` and `data/uk_macro_monthly_metadata.json` from the saved exports in the project folder, run:

```sh
.venv/bin/python -m src.economic_analysis
```

## Inflation and real GDP growth forecasting

Run from the project folder after generating the unified dataset. Both commands read the existing monthly CSV and source metadata and run offline. Each defaults to the current UK date. Add `--as-of 2026-12-20` to reproduce the origin date of the documented run with the same saved inputs.

```sh
MPLBACKEND=Agg .venv/bin/python -m src.inflation_forecasting
MPLBACKEND=Agg .venv/bin/python -m src.gdp_forecasting
```

The inflation target is the ONS all-items annual CPI rate (D7G7). The GDP target is `100 × (ECY2 in the reference month / ECY2 12 months earlier − 1)`, calculated from the ONS monthly seasonally adjusted chained-volume output index. Both targets are percentages. In the GDP series, “annual” means a comparison with the same month a year earlier. Because the calculation uses rounded index levels, the growth rate may differ slightly from the ONS headline. [ONS monthly GDP series](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp)

A forecast at horizon `h` targets the reference month `h` calendar months after the origin month. For a 20 December origin, the one-month target is January. Backtests use UK calendar month-ends. A dated run uses an end-of-day UK cutoff.

- **Persistence** carries forward the latest released reading of the target.
- **Historical mean** averages all available readings of the target at each cutoff, including earlier months without other indicators.
- **Autoregression** fits a linear equation to earlier readings of the target. Each horizon has its own fitted equation.
- **Multivariate Ridge** adds lagged economic indicators. Its penalty shrinks coefficients toward zero. Both regressions centre and scale predictors using their own training rows at each origin. The intercept is exempt from the penalty.

| Feature | Inflation models | GDP models | Measure and rationale |
| --- | --- | --- | --- |
| CPI inflation | Both regressions at lags 1, 2, 3, 6, 12 | Ridge at lag 1 | Published annual rate (%). Own lags capture recent and longer-running inflation, and lagged CPI provides price context for GDP. |
| Real GDP growth | Ridge at lag 2 | Both regressions at lags 2, 3, 4, 6, 12 | Annual real output growth (%). Own lags capture momentum and longer-running growth. Lag 2 gives time for GDP to be published. |
| Unemployment | Ridge at lag 2 | Ridge at lag 2 | Year-on-year change in the published unemployment rate (pp), used as a measure of slack. |
| Regular pay | Ridge at lag 2 | Ridge at lag 2 | Published annual nominal regular pay growth (%), used as a measure of wage pressure and household income growth. |
| Bank Rate | Ridge at lag 1 | Ridge at lag 1 | Year-on-year change in the verified month-end rate (pp), used as a measure of recent policy moves. |
| Retail sales | Ridge at lag 1 | Ridge at lag 1 | Annual real sales volume growth (%), used as a measure of goods demand. |

All feature lags are measured in calendar months from the forecast origin month. Each regression uses the specified lags at every horizon.

CPI and retail are assumed available by the end of the following month. GDP and labour measures are assumed available by the end of the second following month. Labour lags count from the end of each rolling three-month window. Bank Rate observations become usable at their verified month-end. A matching official release date from the saved ONS metadata overrides the assumed date for the latest reference month. The script leaves gaps blank, omits unavailable rows from training, and reports an error if required features for the requested forecast are unavailable.

Walk-forward evaluation expands each training window chronologically. Every historical feature is checked at its own origin, and a training target enters the fit only after its assumed or recorded release. Regression fits require at least 60 usable rows. The four models use the same scored origins within each phase and horizon. Model choice and the Ridge penalty (0.1, 1, 10 or 100) are chosen by MAE on validation origins from January 2015 with targets released by 31 December 2019. Final evaluation starts at January 2020 origins. The chosen model and penalty stay fixed while coefficients are refitted as new labels become available. [Walk-forward evaluation](https://otexts.com/fpp3/tscv.html)

### Empirical prediction intervals

For each target, model and horizon, the engine takes the 80th and 95th percentiles of absolute out-of-sample validation errors, using the higher observed error when a percentile falls between two observations. Each interval adds and subtracts that half-width from its point forecast. At least 20 usable validation errors are required per model and horizon. Validation also informs point-model and Ridge penalty selection. The engine holds the widths fixed throughout final evaluation, and coverage is the percentage of final actuals that fall on or between the bounds. [Empirical prediction intervals](https://www.jbs.cam.ac.uk/wp-content/uploads/2020/08/wp1302.pdf)

This is **retrospective backtesting using revised data and assumed publication delays**. Historical releases can depart from the assumed schedule. The saved dataset has no complete set of first-published vintages, so an earlier `--as-of` date still uses the latest saved versions. The interval levels describe the calibration rule. Actual coverage can be lower when shocks or lasting economic changes make errors larger. Annual rates and overlapping labour windows also make errors across nearby origins dependent. In the documented run, final coverage fell well below both nominal levels for GDP and inflation.

| Output | Inflation | Real GDP growth | Contents |
| --- | --- | --- | --- |
| Forecasts | [CSV](../public_data/uk_inflation_forecasts.csv) | [CSV](../public_data/uk_gdp_forecasts.csv) | All models and horizons with both interval bounds |
| Backtest | [CSV](../public_data/uk_inflation_backtest.csv) | [CSV](../public_data/uk_gdp_backtest.csv) | Origin, target, actual, forecast, signed error, training count and final-period interval hits |
| Performance | [CSV](../public_data/uk_inflation_forecast_performance.csv) | [CSV](../public_data/uk_gdp_forecast_performance.csv) | Sample size, MAE, RMSE, mean error, relative MAE improvement and final coverage by model and horizon |
| Metadata | [JSON](../public_data/uk_inflation_forecast_metadata.json) | [JSON](../public_data/uk_gdp_forecast_metadata.json) | Sources, availability, features, training, coefficients, calibration counts and half-widths |
| Forecasts versus actuals | `reports/uk_inflation_forecast_vs_actual.png` | `reports/uk_gdp_forecast_vs_actual.png` | Final backtest with the validation-selected model, interval bands and persistence |

Forecast errors are calculated as forecast minus actual, in percentage points. Positive mean error indicates forecasts were too high on average. Positive relative MAE improvement means a smaller error than persistence. The exports leave interval and coverage fields blank for the validation phase used to estimate widths.

### Adaptive uncertainty analysis

Run the comparison from the project root after both forecast commands have written their exports.

```sh
MPLBACKEND=Agg .venv/bin/python -m src.forecast_uncertainty
```

This separate command reads the saved point forecasts, model choices and backtests. Its outputs show four interval methods around the same points.

| Method | Calibration errors |
| --- | --- |
| Fixed | The original validation errors, with the saved bounds carried into the comparison |
| Expanding | All eligible errors in the saved archive by the forecast origin |
| Rolling 36 months | Eligible errors released in the most recent 36 calendar months, including the origin month |
| Rolling 60 months | Eligible errors released in the most recent 60 calendar months, including the origin month |

The 36- and 60-month candidates were defined in advance. Three years gives recent conditions more influence, while five years trades responsiveness for more tail observations. Each candidate requires at least 20 errors. The two interval levels use the same empirical percentile rule as the fixed method. The command applies each rule independently and reports their results without choosing a production method.

Calibration uses only errors from the same indicator, model and horizon. The earlier forecast must have been issued before the current origin, and its target must have been released by the end of that UK date. An overlapping forecast with an outstanding outcome is excluded. The replay uses the releases in the saved archive. The original validation cut removes some forecasts with targets released after 2019, leaving gaps around the split, especially at the longest horizon.

The previous final period is now an **exploratory retrospective replay**. The summary compares methods on common eligible forecast origins. Target months through February 2020 are grouped as pre-pandemic, March 2020 to December 2021 as the pandemic period, and January 2022 onward as the post-pandemic comparison period. January 2022 is an analytical boundary. The error report retains the original validation versus final phase, and nearly all pre-pandemic errors come from validation. [ONS analysis of the March 2020 shock](https://www.ons.gov.uk/economy/grossdomesticproductgdp/articles/coronavirusandtheimpactonoutputintheukeconomy/march2020)

Coverage counts actual values on or inside the bounds. The interval score adds the width to a penalty for misses. The penalty is the distance outside the interval multiplied by `2 / (1 − nominal coverage)`, with nominal coverage expressed as a fraction. Lower scores are better within the same level. This penalises unnecessary width and especially large misses. [Interval score definition](https://sites.stat.washington.edu/people/raftery/Research/PDF/Gneiting2007jasa.pdf)

Rolling windows learn from shocks only once their outcomes arrive, and old shocks can fall out of the sample abruptly. Expanding windows can retain extreme errors for years. Longer horizons receive new errors later, while overlapping annual targets reduce the effective number of independent observations. The 95% estimates can be sensitive to one or two large errors. Revised data and assumed historical release dates limit this replay. Future coverage remains uncertain.

| Output | Contents |
| --- | --- |
| [Forecast errors by period](../public_data/uk_forecast_error_periods.csv) | Counts, bias, MAE, RMSE and the upper tail of absolute errors |
| [Interval comparison](../public_data/uk_forecast_uncertainty_comparison.csv) | Coverage, mean width, mean interval score and paired sample sizes by indicator, model, horizon, level and period |
| [Interval replay](../public_data/uk_forecast_uncertainty_replay.csv) | Per-origin bounds and scores, calibration sample sizes and earliest and latest calibration release dates |
| [Intervals at the saved origin](../public_data/uk_forecast_uncertainty_latest.csv) | All four variants using each saved forecast’s original point estimate |
| `reports/uk_inflation_uncertainty_comparison.png` · `reports/uk_gdp_uncertainty_comparison.png` | Exploratory comparison for the original validation-selected models |

## Project maintenance

Use the managed update to collect data, prepare forecasts and record eligible forward predictions. A clean checkout starts without local research outputs or an archive.

Run these commands from the project root with the existing virtual environment. The unified updater runs on macOS and Linux.

| Task | Command |
| --- | --- |
| Complete update | `.venv/bin/python -m src.project_update update` |
| Verify with saved data, without publishing | `.venv/bin/python -m src.project_update update --offline` |
| Launch dashboard | `.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true` |
| Run tests | `MPLBACKEND=Agg .venv/bin/python -B -m unittest discover -s tests -v` |
| Check update status | `.venv/bin/python -m src.project_update status` |
| Back up the archive | `.venv/bin/python -m src.project_update backup-archive` |

The update reuses the six source pipelines, then validates freshness, builds the unified dataset and full-history Pearson and Spearman output, prepares forecasts and intervals, and checks the dashboard files. It holds an exclusive update lock. All generated files go to an isolated directory. The dashboard switches to the complete directory only after the forecast archive, matched outcomes and snapshot pointer commit in one SQLite transaction. Failed builds leave the previous published snapshot selected. The header shows the last successful publication time in UK time.

Provider requests use an 8-second connection timeout and a 30-second read timeout. Transient connection errors, timeouts and selected HTTP errors can receive up to two retries. The worker stops after ten minutes. The status report records each provider retrieval date, observation coverage, change and freshness flags, processing steps, and the log location. A release due today is flagged separately from an overdue release. If scheduling metadata is unavailable, the report says so and still checks the age of the observations. Missing, regressed, inconsistent or stale series block publication.

When the origin, unified observations, publication dates and forecast-method versions match point forecasts already in the archive, the update can reuse the saved forecast and interval exports. Update the explicit model, feature, release-policy, evaluation, calibration or export-schema version when changing that part of the workflow. Other online runs fit from the new data and can archive forward forecasts.

When required releases are pending, validated indicator data still publish. The update reports the latest eligible CPI and GDP observations at the cutoff and lists which model inputs are missing. It retains the previous forecast bundle and its original metadata and history when available. Otherwise the outlook is explicitly unavailable. These updates add no new forecast archive rows. Fixed feature lags, undercoverage reporting and retrospective labelling remain in place.

Offline checks use the saved forecast origin, skip live retrieval and stop before archive updates or publication. Standalone scripts still write legacy exports under `data/` and `reports/`. Published dashboard snapshots live under `.updates/snapshots/`.

The latest attempt is in `.updates/last_attempt.json`. Each published snapshot has its own `update_summary.json`, and full logs are in `.updates/logs/`. Successful snapshots and backups accumulate locally.

### Restore a backup

The backup command uses SQLite's backup API, validates the copy and prints its path. It refuses to overwrite an existing file. To verify or recover a backup, first restore it into a separate file.

```sh
.venv/bin/python -m src.project_update restore-archive .updates/backups/FORECAST_BACKUP.sqlite3 --into .updates/restored_forecast_archive.sqlite3
```

To put the restored archive into service, stop the dashboard and any forecast or update commands. Keep the current archive by renaming it, then move the checked restored copy to `data/forecast_archive.sqlite3`. Keep matching `.updates/snapshots/` directories with the database if you need to restore the dashboard's published state. The SQLite backup contains forecast history and the snapshot pointer. Files created after the backup need a newer copy for recovery.

## Individual pipelines

Run from the project folder to refresh all six indicators and save the charts without opening windows. The runner reports each result, continues after an individual pipeline failure and exits with code `1` if any pipeline failed.

```sh
.venv/bin/python run_all.py
```

To refresh individual pipelines, use the commands below. The `&&` runs CPI analysis after successful collection and validation.

```sh
.venv/bin/python src/main.py && MPLBACKEND=Agg .venv/bin/python src/analysis.py
MPLBACKEND=Agg .venv/bin/python src/gdp.py
MPLBACKEND=Agg .venv/bin/python src/labour.py
MPLBACKEND=Agg .venv/bin/python src/bank_rate.py
MPLBACKEND=Agg .venv/bin/python src/retail.py
```

To analyse the existing CPI CSV on its own, run `.venv/bin/python src/analysis.py`. The GDP script saves its chart as a PNG.

| Output | Contents |
| --- | --- |
| `data/uk_inflation.csv` | Cleaned monthly observation dates and annual CPI inflation rates |
| `data/uk_inflation_analysis.csv` | Cleaned observations with 3-, 6- and 12-month moving averages |
| `data/uk_inflation_freshness.json` | Provider, series ID, observation date, retrieval timestamp and publication schedule |
| `reports/uk_inflation_analysis.png` | Inflation chart |
| `data/uk_gdp.csv` | Cleaned monthly real GDP index values from the complete ONS response |
| `data/uk_gdp_analysis.csv` | Monthly index, rolling three-month average and three growth measures |
| `data/uk_gdp_freshness.json` | GDP observation date, retrieval timestamp and ONS publication schedule |
| `reports/uk_gdp_analysis.png` | Historical real GDP index and year-on-year growth |
| `data/uk_unemployment.csv`, `data/uk_unemployment_analysis.csv` | UK unemployment rates with window dates and changes in percentage points |
| `data/gb_wages.csv`, `data/gb_wages_analysis.csv` | Great Britain nominal regular pay growth, matched CPI and estimated real growth |
| `data/uk_unemployment_freshness.json`, `data/gb_wages_freshness.json` | Labour reference windows, retrieval times and ONS publication metadata. The wage report also records the CPI source. |
| `reports/uk_unemployment_analysis.png`, `reports/gb_wages_analysis.png` | Historical unemployment and regular pay charts |
| `data/uk_bank_rate_daily.csv`, `data/uk_bank_rate_monthly_analysis.csv` | Original daily Bank Rate observations and verified month-end rates with monthly changes and matched CPI |
| `data/gb_retail_sales.csv`, `data/gb_retail_sales_analysis.csv` | Retail sales volumes and monthly, annual and rolling three-month growth |
| `data/uk_bank_rate_freshness.json`, `data/gb_retail_sales_freshness.json` | Bank Rate policy and feed checks, and ONS retail publication dates |
| `reports/uk_bank_rate_analysis.png`, `reports/gb_retail_sales_analysis.png` | Historical Bank Rate and retail volume charts |

CSV dates on the first day of a month identify the observation month. Moving averages use consecutive months ending at each observation. The historical standard deviation uses the sample formula. For CPI, monthly changes in the annual rate and the gap to target are in percentage points.

GDP growth measures are percentage changes in the index. The rolling three-month average is expressed in index points. The rolling growth figure compares the latest three-month average with the preceding three-month average. For October 2026, those windows are August–October and May–July. Calendar-quarter GDP is a separate ONS estimate. Early growth fields are blank where a prior month, prior year or complete rolling window is unavailable. [ONS monthly GDP bulletin](https://www.ons.gov.uk/economy/grossdomesticproductgdp/bulletins/gdpmonthlyestimateuk/october2026)

ECY2 is published to one decimal place. Growth calculated from its rounded index can differ slightly from the bulletin's growth rates. The GDP export reflects the latest release, and ONS may revise historical figures as more data arrive or methods change. The index reference year can also change in future releases. [ONS previous versions](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp/previous) · [ONS revisions policy](https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/revisions/revisionspoliciesforeconomicstatistics/nationalaccountsrevisionspolicyupdateddecember2017)

### Labour periods and real pay

Each labour CSV preserves the ONS label in `ons_reference_month` and records the actual `window_start` and `window_end`. Adjacent releases share two months. Historical means, medians and sample standard deviations describe the published series. The standard deviations measure variation over time. Changes compare with the preceding non-overlapping three-month window and with the same window a year earlier. They are in percentage points and use rounded published rates, so they can differ slightly from bulletin changes.

For each pay window, the script averages the three single-month UK CPI index values and repeats this for the same three months a year earlier. The ratio of the two price averages is the matched price change factor. Estimated real pay growth is `100 × ((1 + nominal_growth_pct / 100) / price_change_factor − 1)`. The calculation uses the exact pay months, so a newer CPI month outside the pay window does not enter it. If either CPI window is incomplete, the real estimate stays blank.

This estimate applies UK consumer prices to Great Britain employee earnings. ONS compiles its official real-pay series separately, including a CPI-based series in dataset X09. The Labour Force Survey and earnings survey have sampling uncertainty. Historical unemployment estimates may change when ONS reweights the survey, and earnings can be revised as responses arrive and seasonal factors are updated. Average pay growth can also reflect changes in the mix of employees. [ONS labour market quality assessment](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/articles/labourforcesurveyqualityupdate/december2026) · [ONS pay bulletin](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/bulletins/averageweeklyearningsingreatbritain/december2026)

### Bank Rate and retail sales

Month-end Bank Rate uses the last available observation dated on or before the calendar month-end. The CSV records that source date. The pipeline excludes the current month and verifies the earlier months against the Bank's separately published end-month series. One percentage point equals 100 basis points. Freshness checks compare the daily series with the current policy rate, the latest announcement, the next scheduled MPC decision and the age of the daily observation. The MPC can leave Bank Rate unchanged or announce changes outside its regular schedule. [MPC calendar](https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates)

The backward-looking real Bank Rate estimate divides the nominal rate factor by the observed annual CPI inflation factor for the same reference month, subtracts one and converts to percent. Missing CPI leaves the estimate blank. It uses realised inflation; expected real rates use expected future inflation. Because month-matched CPI is published after the reference month and the series uses the latest available vintage, the real-rate column is retrospective and unsuitable as a month-end signal in a historical backtest.

Retail growth is calculated from J5EK volume index levels. The rolling comparison divides the mean of the latest three reporting periods by the mean of the preceding three. Early rows are blank until a comparison period is available. Retail volumes cover goods sold by Great Britain retailers. Rounded index levels can yield changes that differ slightly from headline rates, and later releases can revise historical values. Freshness uses the next release stated by ONS. [ONS retail sales bulletin](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/bulletins/retailsales/november2026) · [Retail series previous versions](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/timeseries/j5ek/drsi/previous)

Run the offline tests with:

```sh
MPLBACKEND=Agg .venv/bin/python -B -m unittest discover -s tests -v
```

## Project layout

| Path | Responsibility |
| --- | --- |
| `src/main.py`, `src/analysis.py` | Inflation collection and analysis entry points |
| `src/gdp.py` | GDP collection, analysis and chart entry point |
| `src/labour.py` | Unemployment and regular pay collection, CPI matching and charts |
| `src/bank_rate.py`, `src/retail.py` | Bank Rate and retail sales collection, analysis and charts |
| `run_all.py` | Runs the six pipelines independently and reports their results |
| `app.py` | Streamlit dashboard entry point and views |
| `src/dashboard_data.py`, `src/dashboard.css` | Dashboard data definitions, validation and layout styles |
| `src/economic_analysis.py`, `src/analysis_view.py` | Monthly dataset, statistical calculations and Analysis dashboard view |
| `src/forecast_data.py`, `src/forecast_models.py`, `src/forecast_intervals.py`, `src/forecast_engine.py` | Shared target configuration, feature alignment, model fitting, interval calibration and walk-forward evaluation |
| `src/inflation_forecasting.py`, `src/gdp_forecasting.py` | Forecast command-line entry points |
| `src/forecast_uncertainty.py`, `src/uncertainty_charts.py` | Release-gated interval replay, regime diagnostics and comparison charts |
| `src/forecast_view_data.py`, `src/forecast_view.py` | Forecast export checks, cached reads and interactive Forecasts page |
| `src/forecast_archive.py`, `src/forecast_archive_schema.sql`, `src/archive_workflow.py`, `src/forecast_track_view.py` | Local archive, forecast capture, ONS outcome matching and track record |
| `src/project_update.py`, `src/update_worker.py` | Managed update command, isolated build, publication, status and archive backup |
| `.streamlit/config.toml` | Local dashboard theme and usage-statistics setting |
| `src/config.py` | Indicator metadata, source URLs and output paths |
| `src/collection.py` | HTTP requests and JSON downloads |
| `src/observations.py` | Source date parsing, table cleaning and period validation |
| `src/freshness.py` | Publication schedule assessment and retrieval metadata |
| `src/series_stats.py` | Descriptive statistics and moving averages |
| `data/`, `reports/` | Data exports, historical backups and charts |
| `tests/` | Offline regression tests |

Future collectors can define their own source metadata and parsing rules and reuse the shared functions for dated series. Period validation should match the series definition.

See [PROJECT_STATUS.md](../PROJECT_STATUS.md) for the latest verified run and project scope.

## Forecast archive and track record

**Forecast Track Record** uses the same indicator, horizon, model, interval method and level as the outlook. It shows pending and matched predictions, first-observed and latest ONS values, historical forecast errors and downloadable records. It reads `data/forecast_archive.sqlite3` without writing to it. No packages beyond the existing requirements are needed. Python includes SQLite.

Running either forecast command for the current UK date archives the point forecasts and their fixed intervals. Running the uncertainty command adds the available adaptive interval variants to those saved forecasts. A backdated `--as-of` run still produces retrospective exports. It stays outside the forward archive. `run_all.py` checks the archive for new outcomes after successful CPI and GDP refreshes. After refreshing those series individually, run:

```sh
.venv/bin/python -m src.archive_workflow update-outcomes
```

The initial archive uses the original 20 December 2026 point and interval exports. If you retain the original local December exports with their provenance, the following command imports those files or verifies that repeating the import adds no duplicates. A public checkout should start its own archive through the managed update.

```sh
.venv/bin/python -m src.archive_workflow import-december-2026
```

The original December files recorded a cutoff but no generation timestamp. Their generation field is blank, their import time is recorded in UTC, and they retain the source retrieval provenance and export hashes. New runs record their actual generation timestamp and input file hashes. The identity of a point forecast is its indicator, origin, horizon, model, model version and source snapshot. Identical reruns keep the original row and timestamp. The first saved bounds for a method and level are also retained. Update and delete triggers protect archived rows during normal database use.

| SQLite table | Contents |
| --- | --- |
| `forecast_snapshots` | Source retrieval provenance, keyed by a SHA-256 identifier |
| `forecasts` | Point estimates, selected model flags, observation and target months, version, timestamps and links to provenance |
| `prediction_intervals` | One pair of bounds per forecast, calibration method and nominal level, with its own archive time |
| `ons_snapshots` | Retrieval timestamp, series, source hash and ONS release metadata for each processed snapshot |
| `outcomes` | Each target's first observed value and subsequent observed changes |

Metrics use results captured before the target month began, with a separate coverage denominator for intervals archived before that month. Bias is forecast minus actual. The outcome used for scoring is the first value seen by this local archive. GDP growth is computed from both index levels in the same downloaded vintage. Later observed revisions appear separately and leave the original score intact. A release vintage can change between refreshes, so the first value seen locally may already have been revised. [ONS GDP revisions policy](https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/revisions/revisionspoliciesforeconomicstatistics/nationalaccountsrevisionspolicyupdateddecember2017)

The archive stays local and is ignored by Git. Keep a backup of the database after stopping writers, especially before switching machines. The current workflow observes ONS releases when the local data pipelines run. Coverage and error metrics remain unavailable until archived forecasts have matching outcomes.
