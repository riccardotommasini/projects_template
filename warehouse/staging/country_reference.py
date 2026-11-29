"""Load and validate the shared countrycode and CAMEO references."""

import argparse
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from warehouse.duckdb_client import DEFAULT_DATABASE, open_database


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CAMEO_FILE = PROJECT_ROOT / "DB/CAMEO.country.txt"
DEFAULT_COUNTRYCODE_FILE = PROJECT_ROOT / "DB/countrycode.csv"
EXCLUDED_CAMEO_CODES = {
    "WSB", "BAG", "GZS", "AFR", "ASA", "BLK", "CRB", "CAU", "CFR", "CAS",
    "CEU", "EIN", "EAF", "EEU", "EUR", "LAM", "MEA", "MDT", "NAF", "NMR",
    "PGS", "SCN", "SAM", "SAS", "SEA", "SAF", "WAF", "WST", "ANT", "ALA",
    "GUF", "GLP", "MTQ", "NFK",
} # The 5 last codes are territories that are not countries and don't have a fips code in countrycode.csv, and the others are regions or aggregates of countries.
CAMEO_ISO_ALIASES = {"TMP": "TLS", "IMY": "IMN", "MTN": "MNE", "ROM": "ROU"} # Some CAMEO codes are not valid ISO3 codes, but have a valid ISO3 equivalent. 
# This mapping is used to replace them with the valid ISO3 code when building the country reference.


def load_country_reference(
    connection,
    cameo_file=DEFAULT_CAMEO_FILE,
    countrycode_file=DEFAULT_COUNTRYCODE_FILE,
):
    """Replace the validated country reference used to build dim_country."""
    reference = build_country_reference(cameo_file, countrycode_file)
    connection.register("country_reference_input", reference)
    connection.execute(
        """
        CREATE OR REPLACE TABLE stg_country_reference AS
        SELECT iso3_code, country_name, fips_code, cameo_code, region,
               source_cameo_file, source_countrycode_file, loaded_at
        FROM country_reference_input
        """
    )
    connection.unregister("country_reference_input")
    return {"reference_rows": len(reference), "source_rows": len(reference)}


def build_country_reference(cameo_file, countrycode_file):
    cameo = pd.read_csv(cameo_file, sep="\t", dtype=str)
    countrycode = pd.read_csv(countrycode_file, dtype=str)
    required_cameo_columns = {"CODE", "LABEL"}
    required_countrycode_columns = {"ISO3", "FIPS", "Continent"}
    if not required_cameo_columns.issubset(cameo.columns):
        raise ValueError("CAMEO country reference is missing CODE or LABEL")
    if not required_countrycode_columns.issubset(countrycode.columns):
        raise ValueError("Country-code reference is missing ISO3, FIPS or Continent")

    cameo = cameo.loc[~cameo["CODE"].isin(EXCLUDED_CAMEO_CODES)].copy()
    cameo["iso3_code"] = cameo["CODE"].replace(CAMEO_ISO_ALIASES)
    reference = cameo.merge(
        countrycode[["ISO3", "FIPS", "Continent"]],
        left_on="iso3_code",
        right_on="ISO3",
        how="left",
        validate="one_to_one",
        indicator=True,
    )
    unmatched = reference.loc[reference["_merge"] != "both", "CODE"].tolist()
    if unmatched:
        raise ValueError(
            f"CAMEO country codes have no countrycode.csv match: {unmatched}"
        )
    if not reference["iso3_code"].str.fullmatch(r"[A-Z]{3}").all():
        raise ValueError("CAMEO country reference contains an invalid ISO3 code")
    if not reference["CODE"].str.fullmatch(r"[A-Z]{3}").all():
        raise ValueError("CAMEO country reference contains an invalid CAMEO code")

    reference = reference.rename(
        columns={
            "CODE": "cameo_code",
            "LABEL": "country_name",
            "FIPS": "fips_code",
            "Continent": "region",
        }
    )
    reference = reference[
        ["iso3_code", "country_name", "fips_code", "cameo_code", "region"]
    ].copy()
    if (
        reference["country_name"].isna().any()
        or reference["country_name"].str.strip().eq("").any()
    ):
        raise ValueError("CAMEO country reference contains an empty country name")
    if (
        reference["region"].isna().any()
        or reference["region"].str.strip().eq("").any()
    ):
        raise ValueError("countrycode.csv contains a missing continent for a CAMEO country")
    fips_codes = reference["fips_code"].dropna()
    if not fips_codes.str.fullmatch(r"[A-Z]{2}").all():
        raise ValueError("countrycode.csv contains an invalid FIPS code for a CAMEO country")
    if reference["iso3_code"].duplicated().any():
        raise ValueError("Country reference contains duplicate ISO3 codes")
    if reference["fips_code"].dropna().duplicated().any():
        raise ValueError("Country reference contains duplicate FIPS codes")
    if reference["cameo_code"].duplicated().any():
        raise ValueError("Country reference contains duplicate CAMEO codes")
    reference["source_cameo_file"] = str(Path(cameo_file).resolve())
    reference["source_countrycode_file"] = str(Path(countrycode_file).resolve())
    reference["loaded_at"] = datetime.now(timezone.utc)
    return reference


def main():
    parser = argparse.ArgumentParser(description="Load the countrycode/CAMEO reference into DuckDB")
    parser.add_argument("--database", default=DEFAULT_DATABASE)
    parser.add_argument("--cameo-file", default=DEFAULT_CAMEO_FILE)
    parser.add_argument("--countrycode-file", default=DEFAULT_COUNTRYCODE_FILE)
    arguments = parser.parse_args()
    with open_database(arguments.database) as connection:
        connection.execute("BEGIN TRANSACTION")
        try:
            summary = load_country_reference(
                connection, arguments.cameo_file, arguments.countrycode_file
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
    print(summary)


if __name__ == "__main__":
    main()
