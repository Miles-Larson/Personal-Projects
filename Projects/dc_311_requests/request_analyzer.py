import sys
from pathlib import Path

import pandas as pd
import polars as pl

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

FILE_PATH = Path(r"C:\Users\legis\Downloads\311_City_Service_Requests_in_2024.csv")


def load_data(file_path: Path) -> pd.DataFrame:
    """Load CSV via Polars for speed, then convert to pandas for analysis."""
    df = pl.read_csv(
        file_path,
        ignore_errors=True,
        encoding="utf8-lossy",
    )
    return df.to_pandas()


def coerce_dates(df: pd.DataFrame) -> pd.DataFrame:
    date_cols = [
        "ADDDATE",
        "RESOLUTIONDATE",
        "SERVICEDUEDATE",
        "SERVICEORDERDATE",
        "CREATED",
        "EDITED",
        "INSPECTIONDATE",
    ]
    for col in date_cols:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def summarize(df: pd.DataFrame) -> None:
    total_requests = len(df)
    total_columns = df.shape[1]

    date_span = df["ADDDATE"].agg(["min", "max"]).tolist() if "ADDDATE" in df else [None, None]
    resolved_mask = df["RESOLUTIONDATE"].notna() if "RESOLUTIONDATE" in df else pd.Series([], dtype=bool)
    resolved_requests = resolved_mask.sum()
    resolution_rate = resolved_requests / total_requests if total_requests else 0

    resolution_time = None
    if "RESOLUTIONDATE" in df and "ADDDATE" in df:
        duration = df.loc[resolved_mask, "RESOLUTIONDATE"] - df.loc[resolved_mask, "ADDDATE"]
        resolution_time = duration.dt.total_seconds().mean() / 86400 if len(duration) else None

    print("=== DC 311 Service Requests 2024 ===")
    print(f"Total requests: {total_requests:,} across {total_columns} columns")
    print(f"Coverage window: {date_span[0]} to {date_span[1]}")
    print(f"Resolved requests: {resolved_requests:,} ({resolution_rate:.1%})")
    print(f"Avg resolution time: {resolution_time:.1f} days" if resolution_time else "Avg resolution time: n/a")

    if "SERVICECODEDESCRIPTION" in df:
        print("\nTop 10 service types")
        service_counts = (
            df["SERVICECODEDESCRIPTION"].fillna("Unknown").value_counts().head(10)
        )
        for svc, count in service_counts.items():
            share = count / total_requests
            print(f"- {svc}: {count:,} ({share:.1%})")

    if "SERVICEORDERSTATUS" in df:
        print("\nService order status distribution")
        status_counts = df["SERVICEORDERSTATUS"].fillna("Unknown").value_counts()
        for status, count in status_counts.items():
            print(f"- {status}: {count:,} ({count/total_requests:.1%})")

    if {"WARD", "SERVICECODEDESCRIPTION"}.issubset(df.columns):
        print("\nTop wards by request volume")
        ward_counts = (
            df.groupby("WARD")["SERVICECODEDESCRIPTION"].count().sort_values(ascending=False).head(10)
        )
        for ward, count in ward_counts.items():
            print(f"- Ward {ward}: {count:,} requests")

    if {"ADDDATE", "SERVICECODEDESCRIPTION"}.issubset(df.columns):
        print("\nMonthly request trend (all services)")
        monthly_counts = (
            df.dropna(subset=["ADDDATE"])
            .set_index("ADDDATE")
            .resample("ME")["SERVICECODEDESCRIPTION"]
            .count()
            .rename("requests")
        )
        for month, count in monthly_counts.items():
            print(f"- {month:%Y-%m}: {count:,}")

    if {"ADDDATE", "RESOLUTIONDATE"}.issubset(df.columns):
        open_backlog = df[df["RESOLUTIONDATE"].isna()]
        backlog_over_30 = open_backlog[
            (pd.Timestamp.now(tz=open_backlog["ADDDATE"].dt.tz) - open_backlog["ADDDATE"]).dt.days > 30
        ]
        print("\nBacklog overview")
        print(f"- Open requests: {len(open_backlog):,}")
        print(f"- Open >30 days: {len(backlog_over_30):,}")


def main() -> None:
    if not FILE_PATH.exists():
        print(f"CSV not found at {FILE_PATH}")
        return

    df = load_data(FILE_PATH)
    df = coerce_dates(df)
    summarize(df)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Error analyzing CSV: {exc}")


#generate images of charts that show this data
