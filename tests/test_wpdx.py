import io
from types import SimpleNamespace

from app.importers import wpdx

HEADER = "lat_deg,lon_deg,status_id,report_date,water_source_clean,water_tech_clean,clean_adm1,clean_adm2,wpdx_id,install_year,status_clean,local_population,dataset_title\n"
TAGS = "#geo+lat,#geo+lon,#indicator+water_avail+bool,#date+reported,#indicator+water_source,#indicator+water_tech,#adm1+name,#adm2+name,#loc+wpdx+id,#date+install+year,#indicator+water_avail_detail,#indicator+pop_within_1km+num,#meta+wpdx+dataset\n"


def row(**over):
    base = {
        "lat_deg": "5.01", "lon_deg": "6.42", "status_id": "Yes", "report_date": "2015-02-16",
        "water_source_clean": "Borehole/Tubewell", "water_tech_clean": "Motorized Pump",
        "clean_adm1": "Rivers", "clean_adm2": "Ahoada West", "wpdx_id": "wpdx-1",
        "install_year": "2013", "status_clean": "Functional, not in use", "local_population": "2226",
        "dataset_title": "Federal Ministry of Water Resources_Nigeria_2015",
    }
    base.update(over)
    return base


def test_a_working_borehole_keeps_its_survey_date_and_source():
    p = wpdx.parse_row(row())
    assert p.name == "Borehole, Ahoada West"
    assert p.condition == "Working" and p.is_active
    assert p.surveyed_at.year == 2015
    assert p.population_served == 2226
    assert p.data_source == "WPDx: Federal Ministry of Water Resources_Nigeria_2015"
    assert "2,226 people" in p.description and "installed 2013" in p.description


def test_status_words():
    assert wpdx.parse_row(row(status_clean="Non-Functional", status_id="No")).condition == "Not working"
    assert wpdx.parse_row(row(status_clean="", status_id="No")).condition == "Not working"
    assert wpdx.parse_row(row(status_clean="", status_id="Unknown")).condition == "Unknown"


def test_abandoned_points_are_not_shown_as_in_service():
    p = wpdx.parse_row(row(status_clean="Abandoned/Decommissioned", status_id="No"))
    assert p.condition == "Abandoned" and not p.is_active


def test_other_states_are_skipped_including_cross_river():
    assert wpdx.parse_row(row(clean_adm1="Cross River")) is None
    assert wpdx.parse_row(row(clean_adm1="Lagos")) is None


def test_rows_without_a_usable_position_or_id_are_skipped():
    assert wpdx.parse_row(row(lat_deg="")) is None
    assert wpdx.parse_row(row(wpdx_id="")) is None
    assert wpdx.parse_row(row(lat_deg="9.5", lon_deg="6.4")) is None  # north of Rivers State
    assert wpdx.parse_row(row(lat_deg="0", lon_deg="0")) is None


def test_missing_optional_fields_are_fine():
    p = wpdx.parse_row(row(clean_adm2="", water_tech_clean="", local_population="", install_year="", report_date=""))
    assert p.name == "Borehole" and p.lga is None and p.technology is None
    assert p.population_served is None and p.surveyed_at is None


def test_csv_skips_the_tag_line_and_other_states():
    def line(*vals):
        return ",".join(vals) + "\n"

    text = (
        HEADER + TAGS
        + line("5.01", "6.42", "Yes", "2015-02-16", "Borehole/Tubewell", "Hand Pump", "Rivers", "Khana", "a", "2012", "Functional", "10", "d")
        + line("6.0", "7.0", "Yes", "2015-02-16", "Borehole/Tubewell", "Hand Pump", "Bayelsa", "Brass", "b", "2012", "Functional", "10", "d")
    )
    points = list(wpdx.parse_csv(io.StringIO(text)))
    assert [p.ref for p in points] == ["a"]


def test_storing_twice_uses_an_upsert_keyed_on_the_wpdx_id():
    calls = []
    db = SimpleNamespace(execute=lambda clause, params: calls.append((str(clause), params)),
                         commit=lambda: calls.append(("commit", {})))
    points = [wpdx.parse_row(row()), wpdx.parse_row(row(wpdx_id="wpdx-2"))]
    assert wpdx.store(db, points) == 2
    sql, params = calls[0]
    assert "ON CONFLICT (source_ref) DO UPDATE" in sql
    assert params["ref"] == "wpdx-1" and params["lat"] == 5.01 and params["lng"] == 6.42
    assert calls[-1][0] == "commit"
