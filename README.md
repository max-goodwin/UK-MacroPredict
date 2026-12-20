# UK MacroPredict

UK MacroPredict is an independent research dashboard for UK macroeconomic data. It combines six official indicators, tools for comparing their historical behaviour, and experimental forecasts of annual CPI inflation and annual real GDP growth.

## Key features

- Interactive charts, date filters, CSV downloads and source release information for six indicators.
- Pearson and Spearman correlations, rolling and lagged relationships, and scatter plots. Pair counts reflect available observations. Correlation does not establish causation.
- Forecast comparisons at 1, 3, 6 and 12 calendar months, with backtest results and empirical uncertainty intervals.
- A read-only forecast track record from the public snapshot. A separate local archive preserves eligible forward forecasts and records published outcomes and observed revisions.

## Dashboard preview

| Overview | Forecasts |
| --- | --- |
| *Screenshot placeholder: six indicator readings, reference periods and historical charts.* | *Screenshot placeholder: forecast horizon, uncertainty bands and model comparison.* |

## Economic indicators

| Indicator | Coverage and measure | Official series |
| --- | --- | --- |
| CPI inflation | UK monthly all-items annual inflation rate (%) | [ONS MM23 · D7G7](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/mm23) |
| Real GDP | UK monthly seasonally adjusted chained-volume index (2024 = 100 in this snapshot) | [ONS MGDP · ECY2](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp) |
| Unemployment | UK seasonally adjusted unemployment rate, aged 16+, rolling three months (%) | [ONS LMS · MGSX](https://www.ons.gov.uk/employmentandlabourmarket/peoplenotinwork/unemployment/timeseries/mgsx/lms) |
| Regular pay growth | Great Britain seasonally adjusted annual growth in average weekly pay excluding bonuses and arrears, rolling three months (%) | [ONS LMS · KAI9](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/timeseries/kai9/lms) |
| Bank Rate | UK policy interest rate (% per year), with original business-day observations and verified month-ends | [Bank of England · IUDBEDR and IUMBEDR](https://www.bankofengland.co.uk/boeapps/database/FromShowColumns.asp?CategId=6&FromCategoryList=Yes&HighlightCatValueDisplay=Official+Bank+Rate&NewMeaningId=RBASER&Travel=NIxAZxI3x) |
| Retail sales | Great Britain monthly seasonally adjusted chained-volume index, all retailing including automotive fuel (2024 = 100 in this snapshot) | [ONS DRSI · J5EK](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/timeseries/j5ek/drsi) |

The [ONS all-items CPI index D7BT](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23) supplies the price levels for the project's real pay estimate. Labour series retain their three-month reference windows. The dashboard shows reference periods, source release information and the dates on which the bundled observations were retrieved. Missing observations stay blank.

## Forecasting methodology

The CPI target is the published annual inflation rate. The GDP target is the percentage change in the monthly real GDP index from the same month a year earlier. Each horizon compares persistence, the historical mean, autoregressive linear regression and multivariate Ridge regression.

Chronological walk-forward backtests expand the training sample as data become eligible. Regressions scale inputs using only training data. The engine selects models and Ridge penalties using validation origins with targets available by the end of 2019, then evaluates them at forecast origins from January 2020. The latest release metadata and historical delay assumptions govern when values can enter the model. The research guide documents [feature lags and cutoffs](docs/research-workflow.md#inflation-and-real-gdp-growth-forecasting).

**These forecasts are experimental research estimates. Official economic observations come from the ONS and the Bank of England.** The historical evaluation uses revised data and assumed release delays. It cannot reproduce what a forecaster would have known from the original releases. Adjacent forecast errors can be dependent, especially when annual growth targets and rolling labour estimates overlap.

## Model performance

Final retrospective backtest results for the validation-selected models. Mean absolute error (MAE) is in percentage points. The persistence baseline uses the same scored origins within each horizon.

| Target | Horizon | Selected model | Forecasts scored | Selected MAE | Persistence MAE |
| --- | ---: | --- | ---: | ---: | ---: |
| CPI inflation | 1 month | Autoregression | 82 | 0.61 | 0.66 |
| CPI inflation | 3 months | Autoregression | 80 | 0.94 | 1.18 |
| CPI inflation | 6 months | Autoregression | 77 | 1.54 | 1.96 |
| CPI inflation | 12 months | Autoregression | 71 | 2.75 | 3.35 |
| Real GDP growth | 1 month | Autoregression | 81 | 4.57 | 4.06 |
| Real GDP growth | 3 months | Autoregression | 79 | 5.06 | 5.09 |
| Real GDP growth | 6 months | Autoregression | 76 | 4.87 | 5.41 |
| Real GDP growth | 12 months | Ridge | 70 | 5.13 | 7.43 |

Persistence had lower MAE at the one-month GDP horizon. The full exports include RMSE, signed bias, sample sizes and model comparisons. The bundled forward track record contains pending forecasts and has no scored outcomes. [CPI performance](public_data/uk_inflation_forecast_performance.csv) · [GDP performance](public_data/uk_gdp_forecast_performance.csv)

### Prediction interval limitations

The dashboard compares fixed, expanding and 36- and 60-month rolling calibrations at 80% and 95% nominal levels. The adaptive comparison revisits the final backtest period and is exploratory. Expanding calibration is the provisional display default. On the 70 common origins for the twelve-month GDP Ridge model, the nominal 95% interval covered 38.6% with fixed calibration and 75.7% with expanding calibration. The expanding method also increased average width from 2.59 to 19.92 percentage points. Regime changes, overlapping outcomes and small calibration samples limit what coverage can tell us about future forecasts. [Interval results](public_data/uk_forecast_uncertainty_comparison.csv)

## Installation

From the repository root on macOS or Linux, use Python 3.14 and install the pinned dependencies in a virtual environment.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Launch the public dashboard

```sh
.venv/bin/python -m streamlit run public_app.py
```

Open the local URL printed by Streamlit. Once dependencies are installed, the public app uses only the validated files in `public_data/`. It runs without data downloads, model fitting, an API key or a SQLite archive. The snapshot date shows when the bundled data were last prepared.

### Run the local research engine

```sh
.venv/bin/python -m src.project_update update
.venv/bin/python -m src.project_update status
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

A managed update downloads and validates source observations, regenerates the analysis, and prepares eligible forecasts and intervals. It keeps the previous successful snapshot if an update fails. If a required release is still pending, the update can publish the indicators with a clearly labelled older forecast or an unavailable outlook. Keep the authoritative SQLite archive and its backups on the local research machine. See the [research workflow](docs/research-workflow.md#project-maintenance) for offline checks, backups and restoration.

To prepare a candidate for a future public snapshot, run this after a successful managed update. Choose a fresh destination for each export.

```sh
.venv/bin/python -m src.public_bundle .updates/public-candidate
```

Review the source series and retrieval dates, forecast cutoff and track record. Replace the bundled contents as one reviewed set, including the new manifest, then run the complete test suite. The public app validates the manifest before loading the snapshot.

## Testing

```sh
.venv/bin/python -m pip check
MPLBACKEND=Agg .venv/bin/python -B -m unittest discover -s tests -v
```

The test suite covers collection, publication timing, analysis, forecasting, archive integrity, managed updates and offline dashboard rendering. The [Linux workflow](.github/workflows/linux-tests.yml) installs the pinned dependencies and checks the snapshot manifest before running the suite. The [publication checklist](docs/publication-checklist.md) records the outstanding CI release gate.

## Project architecture

| Path | Purpose |
| --- | --- |
| `public_app.py`, `public_data/` | Read-only dashboard entry point and versioned CSV/JSON snapshot |
| `app.py`, `src/*_view*.py` | Shared Streamlit views and local dashboard entry point |
| `run_all.py`, `src/config.py`, `src/observations.py` | Six source pipelines, series metadata and validation |
| `src/economic_analysis.py` | Aligned monthly data and historical correlations |
| `src/forecast_*.py` | Forecasting, evaluation, uncertainty, local archive and export handling |
| `src/project_update.py`, `src/update_worker.py` | Managed local refresh and snapshot publication |
| `tests/` | Automated tests, including offline public dashboard checks |

## Data attribution and software licensing

Contains Office for National Statistics data © Crown copyright and Bank of England data © the Governor and Company of the Bank of England, reused under the Open Government Licence v3.0. UK MacroPredict produces the derived analysis and experimental forecasts. The original project software is MIT licensed. [MIT licence](LICENSE) · [Data notice](DATA_NOTICE.md)

## AI-assisted development

The project used AI assistance for implementation, debugging, test design and documentation. Forecast values come from the documented statistical models and official numerical data. The repository includes the calculations and tests so readers can inspect and reproduce the results.

## Future development

- Accumulate a forward forecast record with clear outcome and revision provenance.
- Investigate historical data vintages and improve release-timing evidence.
- Monitor interval coverage as new outcomes arrive and document changes to the scoring policy.

[Version 1.0.0 release notes](RELEASE_NOTES.md) · [Pre-release audit](AUDIT_REPORT.md) · [Project status](PROJECT_STATUS.md)
