"""Data sources, indicator definitions and output paths."""

from pathlib import Path
import os

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_FOLDER = PROJECT_ROOT / "public_data"
OUTPUT_ROOT = Path(os.environ.get("UK_MACROPREDICT_OUTPUT_ROOT", PROJECT_ROOT))
DATA_FOLDER = OUTPUT_ROOT / "data"
REPORT_FOLDER = OUTPUT_ROOT / "reports"
REQUEST_TIMEOUT_SECONDS = 30

CPI = {
    "name": "UK all-items CPI annual inflation",
    "publisher": "Office for National Statistics",
    "series_id": "D7G7",
    "dataset_id": "MM23",
    "unit": "%",
    "frequency": "monthly",
    "period_frequency": "M",
    "value_column": "inflation_rate",
    "source_url": "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/data",
    "source_page": "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/mm23",
    "release_timezone": "Europe/London",
    "minimum_observations": 300,
    "first_published_month": "1989-01",
    "data_file": DATA_FOLDER / "uk_inflation.csv",
    "analysis_file": DATA_FOLDER / "uk_inflation_analysis.csv",
    "chart_file": REPORT_FOLDER / "uk_inflation_analysis.png",
    "freshness_file": DATA_FOLDER / "uk_inflation_freshness.json",
    "target": 2.0,
}

GDP = {
    "name": "UK monthly real GDP (output approach)",
    "publisher": "Office for National Statistics",
    "series_id": "ECY2",
    "dataset_id": "MGDP",
    "unit": "Index (2024 = 100)",
    "frequency": "monthly",
    "period_frequency": "M",
    "seasonally_adjusted": True,
    "measure": "Chained-volume gross value added (output approach)",
    "first_published_month": "1997-01",
    "value_column": "real_gdp_index",
    "source_url": "https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp/data",
    "source_page": "https://www.ons.gov.uk/economy/grossdomesticproductgdp/timeseries/ecy2/mgdp",
    "release_timezone": "Europe/London",
    "data_file": DATA_FOLDER / "uk_gdp.csv",
    "analysis_file": DATA_FOLDER / "uk_gdp_analysis.csv",
    "chart_file": REPORT_FOLDER / "uk_gdp_analysis.png",
    "freshness_file": DATA_FOLDER / "uk_gdp_freshness.json",
}

UNEMPLOYMENT = {
    "name": "UK unemployment rate, ages 16 and over",
    "publisher": "Office for National Statistics",
    "series_id": "MGSX",
    "dataset_id": "LMS",
    "unit": "% of the economically active population",
    "frequency": "Rolling three months, published monthly (ONS label is the middle month)",
    "period_frequency": "M",
    "end_month_offset": 1,
    "seasonally_adjusted": True,
    "first_published_month": "1971-02",
    "value_column": "unemployment_rate_pct",
    "source_url": "https://www.ons.gov.uk/employmentandlabourmarket/peoplenotinwork/unemployment/timeseries/mgsx/lms/data",
    "source_page": "https://www.ons.gov.uk/employmentandlabourmarket/peoplenotinwork/unemployment/timeseries/mgsx/lms",
    "release_timezone": "Europe/London",
    "data_file": DATA_FOLDER / "uk_unemployment.csv",
    "analysis_file": DATA_FOLDER / "uk_unemployment_analysis.csv",
    "freshness_file": DATA_FOLDER / "uk_unemployment_freshness.json",
    "chart_file": REPORT_FOLDER / "uk_unemployment_analysis.png",
}

WAGES = {
    "name": "Great Britain regular average weekly earnings growth",
    "publisher": "Office for National Statistics",
    "series_id": "KAI9",
    "dataset_id": "LMS",
    "unit": "% year-on-year growth",
    "frequency": "Rolling three months, published monthly (ONS label is the final month)",
    "period_frequency": "M",
    "end_month_offset": 0,
    "seasonally_adjusted": True,
    "first_published_month": "2001-03",
    "value_column": "nominal_regular_pay_growth_pct",
    "source_url": "https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/timeseries/kai9/lms/data",
    "source_page": "https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/timeseries/kai9/lms",
    "release_timezone": "Europe/London",
    "data_file": DATA_FOLDER / "gb_wages.csv",
    "analysis_file": DATA_FOLDER / "gb_wages_analysis.csv",
    "freshness_file": DATA_FOLDER / "gb_wages_freshness.json",
    "chart_file": REPORT_FOLDER / "gb_wages_analysis.png",
}

CPI_INDEX = {
    "name": "UK all-items CPI index",
    "publisher": "Office for National Statistics",
    "series_id": "D7BT",
    "dataset_id": "MM23",
    "unit": "Index (2015 = 100)",
    "frequency": "monthly",
    "period_frequency": "M",
    "first_published_month": "1988-01",
    "value_column": "cpi_index",
    "source_url": "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23/data",
    "source_page": "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23",
    "release_timezone": "Europe/London",
}

RETAIL = {
    "name": "Great Britain retail sales volume, including automotive fuel",
    "publisher": "Office for National Statistics",
    "series_id": "J5EK",
    "dataset_id": "DRSI",
    "unit": "Volume index (2024 = 100)",
    "frequency": "monthly",
    "period_frequency": "M",
    "seasonally_adjusted": True,
    "first_published_month": "1996-01",
    "value_column": "retail_sales_volume_index",
    "source_url": "https://www.ons.gov.uk/businessindustryandtrade/retailindustry/timeseries/j5ek/drsi/data",
    "source_page": "https://www.ons.gov.uk/businessindustryandtrade/retailindustry/timeseries/j5ek/drsi",
    "release_timezone": "Europe/London",
    "data_file": DATA_FOLDER / "gb_retail_sales.csv",
    "analysis_file": DATA_FOLDER / "gb_retail_sales_analysis.csv",
    "chart_file": REPORT_FOLDER / "gb_retail_sales_analysis.png",
    "freshness_file": DATA_FOLDER / "gb_retail_sales_freshness.json",
}

BANK_RATE = {
    "name": "UK official Bank Rate",
    "publisher": "Bank of England",
    "series_id": "IUDBEDR",
    "end_month_series_id": "IUMBEDR",
    "unit": "% per year",
    "frequency": "UK business days",
    "first_observation": "1975-01-02",
    "value_column": "bank_rate_pct",
    "source_url": "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp",
    "source_page": "https://www.bankofengland.co.uk/boeapps/database/Bank-Rate.asp",
    "policy_url": "https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate",
    "release_timezone": "Europe/London",
    "data_file": DATA_FOLDER / "uk_bank_rate_daily.csv",
    "analysis_file": DATA_FOLDER / "uk_bank_rate_monthly_analysis.csv",
    "chart_file": REPORT_FOLDER / "uk_bank_rate_analysis.png",
    "freshness_file": DATA_FOLDER / "uk_bank_rate_freshness.json",
}
