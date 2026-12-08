from difflib import SequenceMatcher

from django.utils.translation import gettext as _

from core import models as core_models

from dataclasses import dataclass
from enum import Enum
from typing import Callable

import pandas as pd

MISSION_COLUMN = "MISSION"
GEAR_TYPE_COLUMN = "GEAR_TYPE"
MESH_SIZE_COLUMN = "MESH"
EVENT_COLUMN = "EVENT"
DEPTH_COLUMN = "DEPTH"
SAMPLE_ID_COLUMN = "SAMPLE_ID"
STATION_COLUMN = "STN"
TOW_NUMBER_COLUMN = "TOW#"

REQUIRED_EVENT_COLUMNS = [
    MISSION_COLUMN,
    STATION_COLUMN,
    GEAR_TYPE_COLUMN,
    MESH_SIZE_COLUMN,
    EVENT_COLUMN,
    DEPTH_COLUMN,
    SAMPLE_ID_COLUMN,
    TOW_NUMBER_COLUMN,
]

SPLIT_FRACTION_COLUMN = "SPLIT_FRACTION"
NCODE_COLUMN = "NCODE"
SEX_COLUMN = "SEX"
STAGE_COLUMN = "STAGE"
PROC_COLUMN = "PROC_CODE"
WHAT_WAS_IT_COLUMN = "WHAT_WAS_IT"
DATA_VALUE_COLUMN = "DATA_VALUE"

REQUIRED_SAMPLE_COLUMNS = [
    SPLIT_FRACTION_COLUMN,
    SEX_COLUMN,
    STAGE_COLUMN,
    PROC_COLUMN,
    WHAT_WAS_IT_COLUMN,
]

DENOMINATOR_COLUMN = "DENOM"
NUMERATOR_COLUMN = "NUM"
SORTER_COLUMN = "SORTER"
GENERAL_COMMENT_COLUMN = "GENERAL_COMMENT"


def _parse_mission_name(mission_name: str) -> str:
    return mission_name.upper().replace('-', "").replace('_', "")

class SEVERITY(Enum):
    BLOCKING = "blocking"
    FIXABLE = "fixable"
    WARNING = "warning"

@dataclass
class ValidationReport:
    severity: SEVERITY
    message: str
    details: str

    def to_dict(self):
        dictionary = {
            "severity": self.severity,
            "message": self.message,
            "details": self.details
        }
        return dictionary

def _validate_required_columns(dataframe: pd.DataFrame) -> list[ValidationReport]:
    mission_columns = []
    for column in REQUIRED_EVENT_COLUMNS:
        if not column in dataframe.columns:
            mission_columns.append(column)

    if mission_columns:
        return [ValidationReport(
            SEVERITY.BLOCKING,
            _("Missing required columns"),
            ", ".join(mission_columns)
        )]

    return []

def _validate_mission(dataframe: pd.DataFrame) -> list[ValidationReport]:
    validation_issues: list[ValidationReport] = []

    if dataframe[MISSION_COLUMN].nunique() > 1:
        # There shouldn't be more than one unique mission name per dataframe
        report = ValidationReport(
            SEVERITY.FIXABLE,
            _("Too many mission names in file"),
            ", ".join(dataframe[MISSION_COLUMN].unique())
        )
        validation_issues.append(report)

    mission_names = dataframe[MISSION_COLUMN].unique()
    mismatched_names = []
    mission = core_models.Mission.objects.get(pk=1)
    for mission_name in mission_names:
        if _parse_mission_name(mission_name) != mission.name:
            # the mission name must match the existing mission
            mismatched_names.append(mission_name)

    if mismatched_names:
        report = ValidationReport(
            SEVERITY.BLOCKING,
            _("Mission name must match current mission"),
            f"[{mission.name}] {", ".join(mismatched_names)}"
        )
        validation_issues.append(report)

    return validation_issues

def _validate_gear_type(dataframe: pd.DataFrame) -> list[ValidationReport]:
    validation_issues: list[ValidationReport] = []

    dataframe[GEAR_TYPE_COLUMN] = dataframe[GEAR_TYPE_COLUMN].str.upper()

    missing_type = dataframe[GEAR_TYPE_COLUMN].isin(core_models.NET_TYPES.keys())
    if not missing_type.all():
        unknown_types = dataframe.loc[~missing_type, GEAR_TYPE_COLUMN].unique()
        unknown_types = [str(gear_type) for gear_type in unknown_types]
        report = ValidationReport(
            SEVERITY.FIXABLE,
            _("Unknown gear type"),
            ", ".join(unknown_types)
        )
        validation_issues.append(report)

    return validation_issues

def _validate_stations(event: core_models.Event, stations: list[str]) -> list[ValidationReport]:
    event_label = f"{event.event_id:03d}"

    if len(stations) > 1:
        return [ValidationReport(
            SEVERITY.FIXABLE,
            _("Event has multiple stations"),
            f"{event_label}: {", ".join(stations)}"
        )]
    elif len(stations) < 1:
        return [ValidationReport(
            SEVERITY.FIXABLE,
            _("No station provided"),
            f"{event_label}"
        )]

    station = stations[0]
    if event.station.name.upper() != station.upper():
        if SequenceMatcher(None, event.station.name.upper(), station.upper()).ratio() > 0.9:
            return [ValidationReport(
                SEVERITY.WARNING,
                _("Event has similar but not exact station names"),
                f"{event_label}: {station} - {event.station.name}"
            )]

        return [ValidationReport(
            SEVERITY.FIXABLE,
            _("Invalid station name"),
            f"{event_label}: {station}"
        )]

    return []

def _validate_sample_ids(event: core_models.Event, sample_ids: list[str]) -> list[ValidationReport]:
    invalid_sample_ids: list[ValidationReport] = []

    event_label = f"{event.event_id:03d}"
    start_id: int | None = event.sample_id

    if start_id is None:
        report = ValidationReport(
            SEVERITY.FIXABLE,
            _("Event has no sample ids"),
            f"{event_label}"
        )
        return [report]

    end_id = event.end_sample_id if event.end_sample_id is not None else start_id
    expected_ids = range(start_id, end_id + 1)
    unexpected_ids = [
        sample_id for sample_id in sample_ids
        if pd.isna(sample_id) or int(sample_id) not in expected_ids
    ]
    if unexpected_ids:
        report = ValidationReport(
            SEVERITY.FIXABLE,
            _("Unexpected sample id for event"),
            f"{event_label}: {", ".join(map(str, unexpected_ids))}"
        )
        invalid_sample_ids.append(report)

    return invalid_sample_ids

def _validate_events(dataframe: pd.DataFrame) -> list[ValidationReport]:
    validation_issues: list[ValidationReport] = []
    missing_events = []

    event_ids = dataframe[EVENT_COLUMN].unique()
    # all events must be "net" events in the mission
    events = core_models.Event.objects.filter(event_id__in=event_ids, instrument__type=core_models.InstrumentType.net)

    # this should compress an event down to one line (event_id: str, stations: List[str])
    # but there should only be one station per event.
    stations = dataframe.groupby(EVENT_COLUMN)[STATION_COLUMN].unique()

    # this should compress an event down to one line (event_id: str, sample_ids: List[str])
    sample_ids_by_event = dataframe.groupby(EVENT_COLUMN)[SAMPLE_ID_COLUMN].unique()

    for event, sample_ids in sample_ids_by_event.items():
        try:
            evt = events.get(event_id=event)
            validation_issues += _validate_sample_ids(evt, sample_ids)
            validation_issues += _validate_stations(evt, stations[event])
        except core_models.Event.DoesNotExist:
            missing_events.append(str(event))
            continue

    if missing_events:
        report = ValidationReport(
            SEVERITY.FIXABLE,
            _("Event(s) have not been loaded"),
            ", ".join(missing_events)
        )
        validation_issues.append(report)

    return validation_issues

def _validate_tow(dataframe: pd.DataFrame) -> list[ValidationReport]:
    validation_issues: list[ValidationReport] = []
    sample_ids = dataframe.groupby(SAMPLE_ID_COLUMN)[TOW_NUMBER_COLUMN].unique()
    for sample_id, tows in sample_ids.items():
        if len(tows) > 1:
            report = ValidationReport(
                SEVERITY.BLOCKING,
                _("Sample ID linked to more than one tow"),
                f"{sample_id}: {", ".join(map(str, tows))}"
            )
            validation_issues.append(report)

    return validation_issues

def _validate_taxa(dataframe: pd.DataFrame) -> list[ValidationReport]:
    # validate ncode and the taxonomic name against bio_tables.models.BCNatnlTaxonCode
    return []

def _validate_stage(dataframe: pd.DataFrame) -> list[ValidationReport]:
    # validate STAGE_COLUMN against bio_tables.models.BCLifeHistory
    return []

def _validate_sex(dataframe: pd.DataFrame) -> list[ValidationReport]:
    # validate STAGE_COLUMN against bio_tables.models.BCSex
    return []

# functions should take a dataframe and a dictionary of keyword arguments and should produce a "ValidationReport" object
# that specifies the severity of a discovered issue with a meaningful message
VALIDATE_DATAFRAME_RULES: list[Callable[[pd.DataFrame], list[ValidationReport]]] = [
    # Make sure the dataframe has the required columns
    _validate_required_columns,
    # Make sure the dataframe is for the correct mission
    _validate_mission,
    # Make sure the dataframe is using the correct gear_type
    _validate_gear_type,
    # make sure the dataframe has the correct event information
    _validate_events,
    # make sure the there is only one sample ID per tow#
    _validate_tow,
    # check taxa codes/names (Not implemented)
    _validate_taxa,
    # check the stage codes are correct (Not implemented)
    _validate_stage,
    # check the sex codes are correct (Not implemented)
    _validate_sex
]

def validate_dataframe(dataframe: pd.DataFrame) -> list[ValidationReport]:
    reports: list[ValidationReport] = []
    for validation in VALIDATE_DATAFRAME_RULES:
        report_list = validation(dataframe)
        if not report_list:
            continue

        reports += report_list
        if SEVERITY.BLOCKING in [report.severity.value for report in report_list]:
            break

    return reports


def has_fatal_errors(error_list: list[ValidationReport]) -> bool:
    report_severity = [report.severity for report in error_list if report.severity!=SEVERITY.WARNING]
    return True if len(report_severity) > 0 else False
