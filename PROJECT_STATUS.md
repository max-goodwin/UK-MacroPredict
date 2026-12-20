# UK MacroPredict project status

Updated 20 December 2026.

## Project structure

- `src/main.py` downloads the ONS all-items CPI annual inflation series (D7G7), cleans it, saves a CSV and prints a summary. [ONS series D7G7](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/mm23)
- `src/analysis.py` validates the monthly CSV, prints descriptive statistics and recent trends, and saves a derived CSV and an inflation chart.
- `src/gdp.py` collects and analyses the ONS monthly real GDP index and saves the historical chart.
- `src/labour.py` runs the unemployment and regular pay pipelines. It aligns their rolling windows, matches CPI prices and writes labour charts and outputs.
- `src/bank_rate.py` and `src/retail.py` add the official Bank Rate and the Great Britain retail sales volume index.
- `run_all.py` runs the six pipelines, reports each result and exits with code `1` when any pipeline fails. One failed indicator leaves the independent pipelines runnable.
- `app.py` serves the local Streamlit dashboard. `src/dashboard_data.py` defines its figures, validates export files and calculates period summaries. `src/dashboard.css` and `.streamlit/config.toml` define the visual layout and theme.
- `src/config.py` holds indicator source definitions, units and output paths. `src/collection.py` downloads JSON, `src/observations.py` cleans and validates dated observations, and `src/series_stats.py` calculates statistics for any numeric column on a dated table.
- `src/freshness.py` interprets ONS publication metadata and records it alongside the retrieval timestamp.
- `src/forecast_data.py` aligns observations to forecast origins, `src/forecast_models.py` fits and scores the models, and `src/forecast_intervals.py` calculates bounds and coverage. `src/forecast_engine.py` runs evaluation and exports for the inflation and GDP commands.
- `tests/` contains offline regression tests using synthetic fixtures. `.venv/` is the local Python environment.
- `README.md` documents setup, use and extension. `requirements.txt` pins the direct dependencies. `.gitignore` excludes local environments, caches, credentials and derived reports.

## Inflation pipeline

- The cleaner now creates `df`, the pandas table, before it tries to read any columns. The old order caused `UnboundLocalError` because Python reached `df["date"]` before `df` had been assigned.
- The parser accepts full month names such as `January`, which ONS sends, and abbreviations such as `Jan`. Rows with unreadable dates or rates now stop the run before export. Silently dropping those rows could remove a month from the series.
- Both scripts use the same validation. It rejects invalid dates, missing or non-finite rates, repeated months and gaps between the first and last recorded months. The collection script still requires at least 300 observations and now exits with an error status if collection fails, so a chained analysis command can stop before reading stale data.
- `analysis.py` now defines its data-frequency check before `main()` starts. The old script called the function before Python had defined it, which caused `NameError`.
- The analysis prints the latest and previous annual rates, the difference between them and the gap to the 2% target. Both differences are measured in percentage points. The historical standard deviation uses the sample formula, which divides by the number of observations minus one before taking the square root. Every tied high or low month is listed. [Bank of England inflation target](https://www.bankofengland.co.uk/monetary-policy/inflation)

## Data files and backups

- `data/uk_inflation.csv` is the cleaned ONS input to the analysis. It contains one date and annual CPI inflation rate per month. The pre-run copy already had 455 consecutive monthly rows.
- `data/uk_inflation_analysis.csv` contains the same dates and rates plus trailing 3-, 6- and 12-month moving averages. Each average includes the current row and the preceding months in the window. The first 2, 5 and 11 rows are blank in their respective average columns because a full window is unavailable. The original six-month column is still present. The pre-run analysis CSV had just 38 May observations with 407 missing months within its date range, so its six-row averages were based on observations a year apart.
- The two pre-run files were copied and verified byte for byte in `data/backups/2026-12-20/` before both active CSVs were regenerated. `reports/uk_inflation_analysis.png` was also regenerated using the full series.
- Each successful collection writes `data/uk_inflation_freshness.json`. The timestamp records when the download completed. The report compares the latest observation with the period advertised by ONS and checks the published schedule using the UK calendar date.

## Monthly real GDP pipeline

- Uses ECY2 from ONS dataset MGDP. It is the UK monthly seasonally adjusted chained-volume gross value added index, the output approach to monthly GDP. The reference year for the downloaded release is 2024 = 100. [ONS series ECY2](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp) · [ONS monthly GDP methodology](https://www.ons.gov.uk/economy/grossdomesticproductgdp/bulletins/gdpmonthlyestimateuk/october2026#data-sources-and-quality)
- Checks the series identifiers, dates, continuity, positive index values and coverage from the known start. When ONS advertises a latest month, the script checks that it matches the last row before exporting. The run retained every available monthly observation.
- Produces `data/uk_gdp.csv`, `data/uk_gdp_analysis.csv`, `data/uk_gdp_freshness.json` and `reports/uk_gdp_analysis.png`. The chart uses separate panels for the index and year-on-year growth.
- Growth is calculated as the ratio of the two index values or period averages, minus one, multiplied by 100. The rolling comparison uses two adjacent, non-overlapping three-month windows. GDP growth can differ slightly from the official bulletin because ECY2 is rounded to one decimal place. Historical figures can be revised and the reference year can change. The export reflects the release available at retrieval. [ONS previous versions](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp/previous) · [ONS revisions policy](https://www.ons.gov.uk/methodology/methodologytopicsandstatisticalconcepts/revisions/revisionspoliciesforeconomicstatistics/nationalaccountsrevisionspolicyupdateddecember2017)

## Labour market pipelines

- **Unemployment (MGSX, LMS):** UK rate for people aged 16 and over, seasonally adjusted, as a percentage of the economically active population. The ONS label is the middle month of the three-month window. The full rolling series contains **668 estimates**, from January–March 1971 to August–October 2026. ONS models parts of the historical series. [ONS MGSX series](https://www.ons.gov.uk/employmentandlabourmarket/peoplenotinwork/unemployment/timeseries/mgsx/lms) · [ONS labour market methodology](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/methodologies/labourmarketqmi)
- **Regular pay growth (KAI9, LMS):** seasonally adjusted Great Britain whole-economy employee average weekly earnings growth, excluding bonuses and arrears. The ONS label is the last month of the three-month window. The **308 estimates** run from January–March 2001 to August–October 2026. Each rate compares average regular pay with the same three months a year earlier. [ONS KAI9 series](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/timeseries/kai9/lms) · [ONS earnings methodology](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/methodologies/averageweeklyearningsqmi)
- **CPI input (D7BT, MM23):** 467 UK all-items monthly price index values (2015 = 100), from January 1988 through November 2026. The real pay estimate divides the nominal growth factor by the ratio of the current and year-earlier three-month CPI averages, then converts the result to percentage growth. The latest match uses August–October of 2026 and 2025. All 308 historical pay windows matched both price periods. [ONS CPI index](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23)
- The cleaned and analysed labour CSVs keep the original reference month and the full date range of each window. There were zero missing or duplicate ONS reference months in either rolling series. Adjacent estimates overlap, so the historical statistics describe the series over time. Rate changes compare with the preceding non-overlapping three-month window and the year-earlier window. The scripts use the rolling observations without mixing in separate calendar-quarter or annual rows.
- The labour release was 15 December 2026, with the next release scheduled for 19 January 2027. The freshness reports store the ONS label convention and the actual dates of the latest window. The wage report also records CPI retrieval and the last matched real-pay period. [ONS labour market bulletin](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/bulletins/uklabourmarket/december2026)

| Labour measure, August–October 2026 | Latest | Change vs May–July 2026 | Change vs August–October 2025 | Historical mean | Median | Sample SD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| UK unemployment rate | 4.7% | −0.20 pp | −0.40 pp | 6.60% | 5.60% | 2.37 pp |
| Great Britain nominal regular pay growth | 3.4% | −0.20 pp | −1.20 pp | 3.39% | 3.40% | 1.62 pp |
| Estimated real regular pay growth | 0.0% | −0.81 pp | −0.87 pp | 0.75% | 1.13% | 1.91 pp |

The unemployment change of −0.20 percentage points comes from the rounded series values (4.9% to 4.7%). The ONS bulletin reports −0.3 percentage points. Historical estimates can change with reweighting, additional survey returns and adjustments to seasonal factors. The pay estimate uses UK CPI for Great Britain pay and can differ from the ONS's separately compiled real-pay statistics. In December 2026, ONS also reported a potential small understatement in recent earnings growth linked to how some payroll records were processed. [ONS labour market bulletin](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/bulletins/uklabourmarket/december2026) · [ONS earnings bulletin](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/bulletins/averageweeklyearningsingreatbritain/december2026) · [ONS labour market quality assessment](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/articles/labourforcesurveyqualityupdate/december2026)

## Verified run on 20 December 2026

All six pipelines passed through `run_all.py` with Python 3.14.7 in the existing `.venv`. All 48 automated tests passed, including the 35 prior tests and 13 new Bank Rate, retail and runner tests. The CPI, GDP, unemployment and wage histories retained their previous counts of 455, 358, 668 and 308 respectively.

| Check | Observed result |
| --- | --- |
| Latest and previous annual CPI inflation | 3.60% in November 2026 and 3.60% in October 2026 |
| Monthly change in the annual rate | 0.00 percentage points |
| Gap to target | 1.60 percentage points above 2% |
| Latest 3-, 6- and 12-month moving averages | 3.57%, 3.22% and 3.13% |
| Historical mean and median | 2.84% and 2.40% |
| Historical standard deviation (sample) | 2.12 percentage points |
| Highest annual CPI inflation | 11.10% in October 2022 |
| Lowest annual CPI inflation | −0.10% in April, September and October 2015 |
| CPI download completed | 20 December 2026 at 14:23:34 UTC |
| ONS release and next scheduled release | 16 December 2026 and 20 January 2027 |
| Freshness assessment | November 2026 matched the latest period in the ONS response metadata |

GDP contained 358 observations from January 1997 through October 2026 with zero missing or duplicate months. Every observation matched the separate ONS CSV download. An independent calculation verified every derived value and blank field in the analysis CSV.

| GDP measure | Observed result |
| --- | --- |
| Latest index | 103.3 in October 2026 (2024 = 100) |
| Month-on-month growth | 0.0% |
| Year-on-year growth | +2.3% |
| Three-month average index | 103.2 for August–October 2026 |
| August–October vs May–July 2026 | +0.6% |
| Mean month-on-month, year-on-year and rolling three-month growth | 0.16%, 1.90% and 0.48%, respectively |
| GDP download completed | 20 December 2026 at 14:23:34 UTC |
| ONS release and next scheduled release | 11 December 2026 and 15 January 2027 |

### Bank Rate and retail sales

- **Bank Rate:** IUDBEDR is the Bank of England's UK official policy rate in percent per year, published on business days. The daily CSV preserves **13,137 observations from 2 January 1975 to 17 December 2026**. The separate historical change-rate archive extends further back. The analysis derives **623 completed month-ends from January 1975 to November 2026**, taking the last observation dated on or before the calendar month-end. Every value matched official series IUMBEDR. The pipeline records the source observation date and excludes unfinished months. [Bank of England database series](https://www.bankofengland.co.uk/boeapps/database/FromShowColumns.asp?CategId=6&FromCategoryList=Yes&HighlightCatValueDisplay=Official+Bank+Rate&NewMeaningId=RBASER&Travel=NIxAZxI3x) · [Bank Rate and history](https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate)
- **Real Bank Rate estimate:** the monthly analysis divides `1 + Bank Rate/100` by `1 + annual CPI inflation/100` using the same month from ONS D7G7, then converts the result to percent. **455 months**, January 1989 to November 2026, had CPI matches. Earlier months remain blank. This is a backward-looking comparison using realised inflation. The CPI figure for the reference month was published after month-end, so the estimate does not represent information available at that month-end. [ONS annual CPI](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/mm23)
- **Retail sales:** DRSI series J5EK is the Great Britain seasonally adjusted chained-volume index of average weekly sales, all retailers including automotive fuel (2024 = 100 in this release). It measures volumes of goods from a retailer sample, with price effects removed. The source publishes monthly labels for retail reporting periods. The complete export contains **371 consecutive observations from January 1996 to November 2026**, with zero missing or duplicate periods. Later releases may revise the figures or change the reference year. [ONS retail sales series](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/timeseries/j5ek/drsi) · [ONS retail sales methodology](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/methodologies/retailsalesindexrsiqmi)
- The Bank Rate report checks publication and decision dates, the latest advertised rate and the age of the daily feed. It prompts a check if five elapsed weekdays pass without a new daily observation or the next scheduled decision date is reached. The retail report compares the latest reference period with the ONS response and uses its monthly release schedule. [Bank of England MPC calendar](https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates) · [ONS retail release](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/bulletins/retailsales/november2026)

| Measure | Latest verified result |
| --- | --- |
| Bank Rate, latest daily observation | 4.00% on 17 December 2026 |
| Bank Rate, November month-end | 4.00%, up 0.25 percentage points (25 basis points) from October |
| November backward-looking real Bank Rate | +0.39%, using November annual CPI of 3.60% |
| Next scheduled MPC decision | 4 February 2027 |
| November retail sales volume index | 103.6 (2024 = 100) |
| Retail volume growth | +0.3% month-on-month, +2.7% year-on-year and +0.1% in the latest three periods compared with the preceding three |
| Retail release dates | 18 December 2026 publication, 22 January 2027 next scheduled release |

Every original daily Bank Rate, selected source date, month-end value, monthly change and calculated real-rate estimate reconciled with the source data. Every retail index value matched the separate ONS CSV export, and an independent calculation reconciled all rates and leading blanks. The Bank Rate and retail outputs were retrieved on 20 December 2026 at 14:23:37 and 14:23:38 UTC respectively.

Run from the project root to refresh all six indicators and run tests.

```sh
.venv/bin/python run_all.py
MPLBACKEND=Agg .venv/bin/python -m unittest discover -s tests -v
```

## Remaining issues and next steps

- Freshness checks use the release or decision metadata available from the provider. Update the configured index label if ONS changes the GDP or retail reference year.
- Add future indicator collectors individually. Each should define its own source, frequency and validation rules before the shared statistics are used.

## Dashboard v1

- **Overview** shows six latest values, their reference periods, a factual summary from the saved data and five-year CPI and GDP charts. Daily Bank Rate is labelled separately from the month-end series used in the explorer.
- **Economic indicators** provides date-range and measure controls, Plotly charts, selected-period statistics, source links and CSV downloads. **Data and methodology** compares freshness metadata with the exported dates and flags a scheduled release or decision that is due.
- The dashboard uses the existing local exports. Reads are cached by file modification time and size, so the app can pick up regenerated exports on the next interaction. Source downloads remain a separate `run_all.py` operation. Missing or invalid exports show recovery instructions. A saved freshness status represents the last retrieval, and it cannot establish whether a provider has since released new data.
- Streamlit 1.68.0 and Plotly 7.2.0 resolved as binary-compatible under Python 3.14.7 before installation. `pip check` reported no broken requirements. All **57 tests passed** (48 pipeline tests and nine dashboard data tests). Streamlit smoke checks exercised all four sections, all six indicator selectors and CSV controls. Browser checks verified the 1,280-pixel desktop layout and the stacked chart layout at 390 pixels without horizontal overflow. A one-year CPI CSV downloaded through the browser contained 13 observations, November 2025 through November 2026 inclusive.

Launch the dashboard from the project root and open [127.0.0.1:8501](http://127.0.0.1:8501).

```sh
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true
```

## Unified economic analysis

- `src/economic_analysis.py` combines the six validated local exports into **669 monthly rows (March 1971 to November 2026)**. The six transformed measures are all available from March 2001 to October 2026 in the current snapshot. The dataset keeps original series values and dates. The two labour series retain their published window start and end dates and are aligned by the end month. The Bank Rate series retains both the month-end and the daily observation date used for it. Missing data are left blank.
- `data/uk_macro_monthly_analysis.csv` holds the monthly dataset. `data/uk_macro_monthly_metadata.json` records sources, units, geographies, transformations, typical publication timing and saved freshness metadata. Regenerate them with `.venv/bin/python -m src.economic_analysis`.
- The **Analysis** view adds selectable reference months, Pearson and Spearman heatmaps, paired scatter plots, 0–24 month lag analysis and rolling correlations. Positive lags put X earlier than Y. For rolling charts, the date is the Y reference month at the end of the calendar window. Sample sizes are available in hover details and tables, including cases where correlation is undefined. The existing styling and pipeline entry points were preserved.
- **Verification:** All **67 tests passed** (57 existing and 10 new). The tests cover source-date alignment, missing months, annual transformations, pair-specific sample sizes, Pearson, Spearman ties, lag direction and rolling windows. The Streamlit smoke test rendered all four analysis charts and switched to Spearman at lag 24. Browser checks verified the method switch, lag control and responsive layout at desktop and mobile widths.
- **Remaining statistical limitations:** The saved values are retrospective and can include revisions. There is no per-observation historical release calendar or archive of versions for all six series, so this dataset cannot reconstruct information available at a historical forecast cutoff. Overlapping labour windows, annual changes and autocorrelation reduce independence. Different pairs and lags may use different samples, and exploring many lags can surface chance correlations. Results are descriptive associations. [FRED on historical information sets](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html) · [NIST on autocorrelation](https://itl.nist.gov/div898/handbook/eda/section3/eda35c.htm)

## Inflation forecasting engine v1

- The first run used the saved unified dataset and a UK forecast origin of **20 December 2026**. The latest published annual CPI rate in the inputs was **3.6% for November 2026**. [ONS CPI bulletin](https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/november2026)
- The four models are persistence, historical mean, autoregressive linear regression and multivariate Ridge. The regressions fit directly for each horizon. They scale only their training rows. The input dates, model coefficients, release assumptions and Ridge grid results are recorded in the metadata. GDP and labour lags use a two-month buffer, with the labour references based on the end of their rolling three-month windows. The README lists all features and lags.
- Expanding windows use only CPI labels eligible at each forecast origin and build predictors as of each historical row's own origin. Phase and horizon comparisons use identical origins across models. Validation started at January 2015 origins, with scored labels available by 31 December 2019. The final comparison uses origins from January 2020. Validation selected autoregression at every horizon and Ridge penalties of 0.1, 0.1, 1 and 10 in horizon order.
- The final comparison favoured autoregression by MAE at one, three and six months. The historical mean had the lowest 12-month MAE, while the validation-selected autoregression had the lowest 12-month RMSE. These scores describe a single retrospective evaluation period. The 12-month validation choice stays recorded as selected.
- All **79 automated tests passed**, including 12 new forecasting tests for alignment, publication cutoffs, missing rows, leakage guards, direct horizons, training-only scaling, metric definitions and separation of tuning from final evaluation. NumPy 2.5.5 was already present in the Python 3.14.7 environment. The offline dependency dry run and `pip check` both passed.
- This retrospective backtest uses revised data and assumed publication delays. Official dates in saved metadata cover the latest matching observations. Historical release exceptions and later revisions can affect backtest results. The GDP milestone below adds prediction intervals to these forecasts.

| Horizon | Target month | Validation-selected CPI forecast | Final paired origins | Selected MAE (pp) | Selected RMSE (pp) | Selected mean error (pp) | Selected MAE improvement vs persistence |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 month | January 2027 | 3.648% | 82 | 0.607 | 0.786 | −0.158 | 8.7% |
| 3 months | March 2027 | 3.849% | 80 | 0.941 | 1.242 | −0.338 | 20.0% |
| 6 months | June 2027 | 4.026% | 77 | 1.535 | 2.054 | −0.694 | 21.6% |
| 12 months | December 2027 | 3.501% | 71 | 2.753 | 3.612 | −1.667 | 17.8% |

Run the engine independently from the project root.

```sh
MPLBACKEND=Agg .venv/bin/python -m src.inflation_forecasting --as-of 2026-12-20
```

[Forecasts](public_data/uk_inflation_forecasts.csv) · [Backtest rows](public_data/uk_inflation_backtest.csv) · [Performance comparison](public_data/uk_inflation_forecast_performance.csv) · [Forecast metadata](public_data/uk_inflation_forecast_metadata.json) · `reports/uk_inflation_forecast_vs_actual.png`

## Real GDP growth forecasting and prediction intervals

- The GDP engine uses annual growth in ONS ECY2, calculated as the percentage change from the same month a year earlier in the seasonally adjusted chained-volume output index. The UK forecast cutoff was **20 December 2026**. The most recent GDP observation was October 2026, released on 11 December, with index-derived annual growth of **2.277%**. [ONS series ECY2](https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp) · [ONS October GDP release](https://www.ons.gov.uk/releases/gdpmonthlyestimateukoctober2026)
- Both engines now use the same persistence, historical mean, linear autoregression and Ridge implementations. GDP autoregression uses GDP growth lags of 2, 3, 4, 6 and 12 months. Ridge also uses CPI, unemployment, regular pay, Bank Rate and retail volumes. The metadata identifies the reference month and availability date of every predictor.
- Validation uses origins from January 2015 and labels available by 31 December 2019. It selected GDP autoregression at one, three and six months and Ridge at twelve months. The final GDP period starts at January 2020 origins. Persistence had the lowest one-month final MAE, Ridge the lowest three-month MAE, and the historical mean the lowest six- and twelve-month MAEs.
- Both engines use model- and horizon-specific 80% and 95% empirical percentiles of absolute validation errors as half-widths. Validation also supports model selection. The widths remain fixed when evaluated from 2020 onwards. GDP intervals used 46–57 calibration errors per horizon, and CPI intervals used 47–58.
- Final coverage fell well below the nominal interval levels. GDP coverage for the validation-selected models ranged from **27.1% to 38.0%** for the 80% intervals and **38.6% to 55.3%** for the 95% intervals. CPI coverage ranged from **27.3% to 41.3%** and **42.3% to 61.3%**, respectively. The final period includes the pandemic and subsequent inflation shocks. Pre-2020 errors provide limited evidence about the size of errors under those conditions.
- The evaluation remains retrospective. It uses revised series and assumed historical release delays. Exact first-publication vintages, historical release exceptions and structural changes can affect the measured performance. Adjacent annual growth rates and labour windows overlap, reducing the effective number of independent observations.
- **88 tests passed** under Python 3.14.7, including nine new tests for GDP timing, labels, horizons, interval calibration and coverage. Both offline commands completed and both charts were inspected. The original CPI forecast, backtest and performance columns matched the previous exports exactly. Existing dependencies passed `pip check`.

| Horizon | Target month | Selected GDP model | GDP forecast | GDP 80% interval | GDP 95% interval | Final MAE / RMSE (pp) | Final GDP coverage (80% / 95%) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 month | January 2027 | Autoregression | 2.400% | 1.796 to 3.004% | 1.303 to 3.497% | 4.575 / 8.667 | 32.1% / 50.6% (81 forecasts) |
| 3 months | March 2027 | Autoregression | 2.230% | 1.346 to 3.114% | 0.981 to 3.479% | 5.064 / 9.739 | 38.0% / 54.4% (79 forecasts) |
| 6 months | June 2027 | Autoregression | 2.280% | 1.271 to 3.288% | 0.825 to 3.735% | 4.872 / 8.680 | 35.5% / 55.3% (76 forecasts) |
| 12 months | December 2027 | Ridge | 1.124% | 0.260 to 1.988% | −0.173 to 2.421% | 5.127 / 7.698 | 27.1% / 38.6% (70 forecasts) |

```sh
MPLBACKEND=Agg .venv/bin/python -m src.gdp_forecasting --as-of 2026-12-20
MPLBACKEND=Agg .venv/bin/python -m src.inflation_forecasting --as-of 2026-12-20
```

[GDP forecasts](public_data/uk_gdp_forecasts.csv) · [GDP backtest](public_data/uk_gdp_backtest.csv) · [GDP performance](public_data/uk_gdp_forecast_performance.csv) · [GDP metadata](public_data/uk_gdp_forecast_metadata.json) · `reports/uk_gdp_forecast_vs_actual.png`

[Updated CPI forecasts](public_data/uk_inflation_forecasts.csv) · [CPI performance and coverage](public_data/uk_inflation_forecast_performance.csv) · `reports/uk_inflation_forecast_vs_actual.png`

## Adaptive uncertainty replay

- Added a separate release-gated replay for both indicators. The original forecast, backtest, model performance, metadata and forecast chart files retain their original contents, verified with SHA-256 file checksums. The replay keeps the original point forecasts and model selections.
- Compared the original fixed intervals with expanding calibration and rolling 36- and 60-calendar-month windows. The candidates were defined before running the comparison to contrast responsiveness with a larger sample for estimating tail errors. Each interval uses at least 20 errors from the same indicator, model and horizon whose outcomes were available at the forecast origin. The previously examined final period is **exploratory**.
- The original validation-selected models had much larger GDP errors during the pandemic. At three months, GDP MAE rose from 0.517 pp on 55 pre-pandemic validation forecasts to 15.165 pp on 21 pandemic-period forecasts, then fell to 1.407 pp on 58 post-pandemic forecasts. At twelve months, CPI MAE was 0.753 pp in pre-pandemic validation, 1.857 pp during the pandemic and 2.935 pp after it, with 47, 12 and 59 forecasts respectively. Periods refer to target months.
- The 36-month rule raised coverage above fixed at both levels for all eight indicator–horizon combinations on the original selected models. Higher coverage sometimes came with much wider bounds and a worse interval score. At the 80% three-month GDP horizon it achieved 82.3% coverage with 21.41 pp mean width and a 50.51 mean interval score. The fixed counterpart achieved 38.0% coverage, 1.77 pp width and a lower 45.33 score. At the 95% one-month GDP horizon its interval score improved from 152.81 to 80.56. Expanding had the lowest scores at 12 months for both targets and levels in this exploratory comparison.
- At the 20 December 2026 origin, the example GDP one-month point forecast of 2.400% had a 95% interval of 1.12% to 3.68% under rolling 36 months and −12.31% to 17.11% under expanding. Older shock errors remain in expanding calibration while shorter windows can drop them completely. Neither estimate establishes future coverage.
- **98 tests passed** under Python 3.14.7, including ten tests for overlap and publication cutoffs, rolling windows, matching model and horizon, score and coverage calculations, and calendar regimes. The two comparison charts were generated offline. Score summaries use common origins. The replay contains 19,712 scored interval rows and the latest-origin export contains 256 candidate interval rows.
- Further evaluation needs a new set of forecast origins and preferably first-release vintages. Historical publication delays remain assumed for most dates. Overlapping forecasts and annual rates reduce the number of independent errors, and the archive’s missing target releases around the validation split reduce early calibration samples. Even a timely adaptive method can only respond after new errors become observable.

```sh
MPLBACKEND=Agg .venv/bin/python -m src.forecast_uncertainty
```

[Period diagnostics](public_data/uk_forecast_error_periods.csv) · [Comparison scores](public_data/uk_forecast_uncertainty_comparison.csv) · [Scored interval replay](public_data/uk_forecast_uncertainty_replay.csv) · [Latest-origin intervals](public_data/uk_forecast_uncertainty_latest.csv) · `reports/uk_inflation_uncertainty_comparison.png` · `reports/uk_gdp_uncertainty_comparison.png`

## Interactive Forecasts dashboard

- The Forecasts section now shows experimental CPI and real GDP growth forecasts. Controls select the indicator, horizon, model, calibration method and interval level. Each horizon defaults to its saved validation-selected model. Expanding calibration is a provisional presentation default, and the page explains the exploratory nature of the adaptive interval study.
- The outlook shows the saved UK forecast origin, latest observed reference month and recorded release date, plus the four target values and intervals. The interactive chart uses unconnected future markers with individual shaded ranges. The historical chart and model table follow the selected horizon. The uncertainty table compares coverage, width, interval score and forecast count on the previous final period. Outlook, performance, historical forecast and interval comparison CSVs can be downloaded.
- The page checks point selections, dates, bounds and agreement among the saved exports. It caches file reads by path and revision. Missing or inconsistent exports produce a recovery message, while a missing interval in an otherwise valid set leaves the point forecast visible. The original point forecasts, performance and uncertainty inputs matched their previous checksums, along with the shared dashboard CSS and theme.
- Browser verification covered 1,280-pixel desktop and 390-pixel mobile layouts. Both chart and table containers fit the mobile content width and the page had no horizontal overflow. Desktop GDP at 12 months selected Ridge. Rolling 36 months at 95% displayed the expected 80.0% exploratory coverage and produced a CSV containing four target forecasts. The mobile check exercised CPI at 95%, its uncertainty table and the methodology disclosure.
- **108 automated tests passed** under Python 3.14.7, including ten new tests for saved-model defaults, inconsistent and missing data, chart gaps and discrete forecast markers, and Streamlit control changes. Forecasts are generated offline at the saved cutoff. Backtests use revised data and assumed historical publication delays, and historical interval coverage falls short of nominal coverage for many combinations.

## Permanent forecast archive and track record

- Created `data/forecast_archive.sqlite3` with five tables for forecast source snapshots, immutable points, interval variants, processed ONS snapshots and observed outcomes. The point key uses indicator, origin, horizon, model, model version and snapshot. Interval keys add calibration method and nominal level to the point ID. Writes are transactional. Update and delete triggers protect archived history.
- Imported **32 December 2026 points and 256 interval variants**, covering both indicators, four horizons, four models, four calibration methods and two nominal levels. The first import was 20 December 2026 at 21:50 UTC. Each point retains the original 20 December cutoff and target months January, March, June and December 2027. Generation timestamps were absent from the original metadata and are stored as NULL. The actual archive time confirms that each imported point and interval was present before its target month began. A repeated import added zero rows.
- The latest local ONS files had no matching target months. The archive recorded two processed source snapshots, zero outcomes and 32 pending predictions. Real-world MAE, RMSE, bias and interval coverage remain unavailable. The first-observed value remains the scoring reference when a later change is captured.
- Forward forecast runs now record their generation time and input hashes and archive their fixed intervals. The uncertainty workflow appends eligible interval variants. `run_all.py` records outcomes after successful CPI and GDP pipelines when an archive exists. The manual update command processes individually refreshed files. The dashboard can read the track record even when the current forecast export is unavailable.
- **117 tests passed**, including nine new archive tests for persistence, duplicate prevention, append-only writes, temporal matching, revisions, scoring, and the dashboard tracker. SQLite reported `integrity_check = ok` and no foreign-key issues. Checksums confirmed that the original forecast exports and dashboard styling were preserved.
- The tracker depends on local refreshes. Intermediate ONS vintages can be missed, and captured outcomes are labelled first observed or observed revision. Archived predictions are scored only if their local archive timestamp precedes the target month. Separate interval timestamps guard against scoring intervals added too late.

Local archive path: `data/forecast_archive.sqlite3`

## Unified project updates

- The project update command runs the six official-source pipelines in an isolated build, checks freshness, writes the unified dataset and correlation export, creates or reuses the CPI and GDP forecast bundle, validates dashboard inputs, and commits outcome matching and the publication pointer together. The dashboard masthead shows the successful publication time.
- The command uses limited retries, explicit HTTP timeouts and a ten-minute worker deadline. A process lock prevents simultaneous managed updates. Missing, inconsistent, stale or regressed inputs block publication, and the last successful snapshot stays selected. The status command distinguishes the last attempt from the last successful publication.
- The live update on **20 December 2026** published in **5.077 seconds**. All six official series passed the freshness checks and their observations were unchanged. The same-cutoff forecast bundle was already archived and was reused. The archive remained at 32 pending predictions and 256 intervals, with no duplicate forecasts or new observed outcomes. The dashboard read the published snapshot successfully.
- A complete offline rebuild regenerated both models and uncertainty outputs in **15.363 seconds**, validated both forecast bundles, and left the archive and published snapshot alone. Offline simulated failures cover transient timeouts, exhausted retries, staged-file failures, rollback of partial archive writes, and update lock contention.
- **130 automated tests passed** in Python 3.14.7, including 13 new update tests.
- The SQLite backup passed integrity checks and a separate restore was verified. The [research workflow](docs/research-workflow.md#restore-a-backup) documents a non-overwriting restore. Archive backups retain the publication pointer, so recovery of the displayed snapshot also needs its corresponding `.updates/snapshots/` directory.
- The application still follows provider publication lags. A scheduled release day and a stale release are reported separately. Incomplete schedules can reduce certainty about freshness, and forecasts may be unavailable early in a month while required features await publication. Update snapshots, logs and backups use local disk space and are retained until maintained locally.

## Pre-release remediation

- Added a read-only `public_app.py` and the 31-file public snapshot. Its payload is **7,513,472 bytes** (about **7.17 MiB**), including a versioned manifest, source and analysis CSVs, dated forecast and uncertainty results, and curated track-record tables. The authoritative SQLite archive stays local. The public figures remain the audited December snapshot, with 32 pending point forecasts and no observed matches.
- The six source collectors now check series identity, provider titles and units where available, complete observation structure and release consistency. ECY2's official JSON leaves its unit blank, so the validator also checks the index and chained-volume wording in its title. The Bank's CSV identifies percentage rates by their official codes. A missing latest official Bank month-end is disclosed as awaiting confirmation.
- Forecast validation independently reconciles point metrics, sample sizes, comparison and fixed-interval coverage, bounds, widths and interval scores against the saved backtest. Reuse requires matching methodological versions. Managed and public releases check file manifests.
- The 10 December 2026 eligibility replay found October CPI and September GDP as the latest eligible target observations. The complete new forecast was unavailable because required predictors had not been released. The update can publish valid observations without recording a new forecast. A separate replay verified retention of the original forecast files and dates when a previous forecast is available.
- **140 tests passed** on Python 3.14.7. A clean-directory test rendered all five public dashboard sections with network connections, SQLite, local snapshot resolution and forecasting execution blocked. A full live-source run in a temporary workspace validated all six official sources and completed in **18.804 seconds**. It did not replace the authoritative archive or public bundle.
- GitHub Actions Linux testing is configured and has yet to run. The source and archive have not been published or deployed. Before public launch, verify the actual tracked Git history, choose a code licence and confirm Linux CI. See [data attribution](DATA_NOTICE.md) and [remediation evidence](AUDIT_REPORT.md#remediation-and-release-decision).

## GitHub release preparation

- The supplied directory has no Git metadata or enclosing repository. A temporary Git repository and clean clone verify the proposed file set without altering the project directory or existing history elsewhere.
- The candidate includes 97 files before a licence decision, including the unchanged 31-file public snapshot. Git exclusions leave the authoritative SQLite archive, backup and update snapshots, generated local exports, logs and virtual environment outside that set.
- The public snapshot manifest and all five public dashboard pages were checked from the candidate checkout. The local Python 3.14.7 suite passed all 140 tests. Linux GitHub Actions is configured to install and check dependencies, validate the bundle and run the full suite. The workflow has yet to run.
- No licence was applied and no external transfer took place. The [publication checklist](docs/publication-checklist.md) covers the MIT decision, initial private push, CI gate, public visibility approval and 1.0.0 release commands.

## Initial private GitHub push

- Initialized the project directory as a local Git repository on `main`. The owner approved MIT for the original software and confirmed the Git author name. Git identity is repository-local. The existing source data notice retains the upstream licensing and attribution.
- The initial push target is `max-goodwin/UK-MacroPredict` with private visibility. The [publication checklist](docs/publication-checklist.md) records the commands and the approval gate. A clean staged export has no SQLite archive or local snapshots.
- Linux CI remains pending. The first push needs approval after staged-file review, and the release tag is deferred until CI succeeds on the intended commit.
