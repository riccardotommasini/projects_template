from pathlib import Path

import duckdb
import pandas as pd
import pytest

from warehouse.staging.country_reference import (
    build_country_reference,
    load_country_reference,
)


ROOT = Path(__file__).resolve().parents[2]


def write_sources(tmp_path, cameo_rows, countrycode_rows):
    cameo_file = tmp_path / "CAMEO.country.txt"
    countrycode_file = tmp_path / "countrycode.csv"
    pd.DataFrame(cameo_rows).to_csv(cameo_file, sep="\t", index=False)
    pd.DataFrame(countrycode_rows).to_csv(countrycode_file, index=False)
    return cameo_file, countrycode_file


def test_country_reference_uses_cameo_name_and_countrycode_fips_and_continent(tmp_path):
    cameo_file, countrycode_file = write_sources(
        tmp_path,
        [{"CODE": "FRA", "LABEL": "French Republic"}],
        [{"ISO3": "FRA", "FIPS": "FR", "Continent": "Europe"}],
    )

    reference = build_country_reference(cameo_file, countrycode_file)

    assert reference.loc[0, ["country_name", "fips_code", "region"]].tolist() == [
        "French Republic",
        "FR",
        "Europe",
    ]


def test_country_reference_rejects_unmatched_cameo_code(tmp_path):
    cameo_file, countrycode_file = write_sources(
        tmp_path,
        [{"CODE": "ZZZ", "LABEL": "Unmapped"}],
        [{"ISO3": "FRA", "FIPS": "FR", "Continent": "Europe"}],
    )

    with pytest.raises(ValueError, match="no countrycode.csv match"):
        build_country_reference(cameo_file, countrycode_file)


def test_dimensions_use_reference_fips_without_wikidata_country_staging(tmp_path, monkeypatch):
    cameo_file, countrycode_file = write_sources(
        tmp_path,
        [{"CODE": "FRA", "LABEL": "French Republic"}],
        [{"ISO3": "FRA", "FIPS": "FR", "Continent": "Europe"}],
    )
    connection = duckdb.connect(":memory:")
    monkeypatch.chdir(tmp_path)
    try:
        load_country_reference(connection, cameo_file, countrycode_file)
        connection.execute(
            """
            CREATE TABLE stg_leader (
                leader_qid VARCHAR,
                leader_name VARCHAR,
                position_title VARCHAR,
                represented_country_iso3 VARCHAR,
                valid_from DATE,
                valid_to DATE
            )
            """
        )
        connection.execute((ROOT / "warehouse/dimensions_and_facts/schema.sql").read_text())
        connection.execute(
            "SET VARIABLE cameo_eventcodes_file = ?",
            [str(ROOT / "DB/CAMEO.eventcodes.txt")],
        )
        connection.execute("SET VARIABLE analysis_start_date = '2025-01-01'")
        connection.execute("SET VARIABLE analysis_end_date = '2025-01-31'")
        connection.execute("SET VARIABLE analysis_window_days = 1")
        connection.execute(
            (ROOT / "warehouse/dimensions_and_facts/dimensions.sql").read_text()
        )

        assert connection.execute(
            "SELECT country_name, iso3_code, fips_code, cameo_code, region FROM dim_country"
        ).fetchone() == ("French Republic", "FRA", "FR", "FRA", "Europe")
    finally:
        connection.close()
