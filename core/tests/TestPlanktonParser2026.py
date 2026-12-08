import os.path
from pathlib import Path

import pandas as pd
from django.test import tag

from core.parsers.plankton import zooplankton_parser
from core.parsers.plankton import zooplankton_validation as zv

from config.tests.DartTestCase import DartTestCase

from core.tests import CoreFactoryFloor as corefactory
from core import models as core_models

import logging
logger = logging.getLogger(__name__)

if os.getenv("DART_TEST_DEBUG") == "1":
    logging.basicConfig(level=logging.DEBUG)
    logger.setLevel(logging.DEBUG)
else:
    logger.setLevel(logging.WARNING)

@tag('parsers', 'plankton_parser')
class TestPlanktonParser2026(DartTestCase):
    sample_path = Path("core", "tests", "sample_data", "plankton")
    sample_file_jc28302_multinet = Path(sample_path, "2026_zooplankton_multinet_new_format_jc28302.xlsx")
    sample_file_dy18402_ringnet = Path(sample_path, "2024_zooplankton_ringnet_old_format_dy18402.xlsx")
    sample_file_dy18402_multinet = Path(sample_path, "2024_zooplankton_multinet_old_format_dy18402.xlsx")
    sample_file_hud2010006_bioness = Path(sample_path, "2010_zooplankton_bioness_old_format_hud2010006.xlsx")

    def setUp(self):
        assert os.path.exists(self.sample_file_jc28302_multinet), "Missing testing sample file"
        assert os.path.exists(self.sample_file_dy18402_ringnet), "Missing testing sample file"

        self.dataframe: pd.DataFrame = pd.read_excel(self.sample_file_jc28302_multinet, sheet_name='data')

    @staticmethod
    def create_events_from_dataframe(mission, dataframe):
        sample_ids_by_event_station = (
            dataframe.groupby([zv.EVENT_COLUMN, zv.STATION_COLUMN], sort=False)[zv.SAMPLE_ID_COLUMN]
            .unique()
        )

        for (event, station), sample_ids in sample_ids_by_event_station.items():
            station = corefactory.StationFactory(name=station)
            kwargs = {
                "mission": mission,
                "station": station,
                "event_id": event,
                "sample_id": sample_ids[0]
            }
            if len(sample_ids) > 1:
                kwargs['end_sample_id'] = sample_ids[-1]

            corefactory.NetEventFactory(**kwargs)

    def test_validate_dataframe_pass(self):
        # provided a dataframe with the required columns, existing mission and events the _validate_dataframe()
        # function should pass without issue.
        self.mission = corefactory.MissionFactory(name="JC28302")
        corefactory.NetEventFactory(mission=self.mission, event_id=73)

        zv.validate_dataframe(self.dataframe)

    @tag("plankton_parser_test_validate_missing_mission")
    def test_validate_missing_mission(self):
        # provided a dataframe with missions spelled differently _validate_mission() should return a report
        # indicating lines where the mission name is incorrect
        self.mission = corefactory.MissionFactory(name="JC28302")
        dataframe = pd.DataFrame(
            columns=zv.REQUIRED_EVENT_COLUMNS,
            data=[
                ("JC283-02", "HL_02", "RINGNET", "202", "003", "150-100", "575", "1-1"),
                ("BM001-02", "HL_02", "RINGNET", "202", "003", "150-100", "576", "1-1"),
                ("BM002-02", "HL_02", "RINGNET", "202", "003", "150-100", "577", "1-1")
            ]
        )

        errors: list[zv.ValidationReport] = zv._validate_mission(dataframe)
        assert errors is not None, "None was returned instead of a list of issues"
        assert len(errors) == 2, f"expected 2 issues but {len(errors)} were returned"

        assert errors[0].message == "Too many mission names in file", errors[0].message
        assert errors[0].details == 'JC283-02, BM001-02, BM002-02', errors[0].details

        assert errors[1].message == "Mission name must match current mission", errors[1].message
        assert errors[1].details == '[JC28302] BM001-02, BM002-02', errors[1].message

    def test_validate_sample_id_tow(self):
        # a sample ID should be linked to only one tow#
        self.mission = corefactory.MissionFactory(name="JC28302")
        dataframe = pd.DataFrame(
            columns=zv.REQUIRED_EVENT_COLUMNS,
            data=[
                ("JC283-02", "HL_02", "RINGNET", "202", "003", "150-100", "575", "1-1"),
                ("JC283-02", "HL_02", "RINGNET", "202", "003", "150-100", "575", "1-2"),
            ]
        )

        errors: list[zv.ValidationReport] = zv._validate_tow(dataframe)
        assert errors[0].message == "Sample ID linked to more than one tow", errors[0].message
        assert errors[0].details == '575: 1-1, 1-2', errors[0].details

    def test_validate_no_sample_id(self):
        # check that if an event referenced in a dataframe has no sample ID an error is reported
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=1, sample_id=None)

        errors: list[zv.ValidationReport] = zv._validate_sample_ids(event, ['573'])
        assert errors[0].message == "Event has no sample ids", errors[0].message
        assert errors[0].details == "001", errors[0].details

    def test_validate_bad_sample_ids(self):
        # validate that errors are reported if an event has events outside the expected range
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=1, sample_id=574)

        report = zv._validate_sample_ids(event, ['573'])
        assert report[0].message == "Unexpected sample id for event", report[0].message
        assert report[0].details == "001: 573", report[0].details

        report = zv._validate_sample_ids(event, ["572", "573"])
        assert report[0].message == "Unexpected sample id for event", report[0].message
        assert report[0].details == "001: 572, 573", report[0].details

    def test_validate_too_many_station(self):
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=1, sample_id=None)

        report = zv._validate_stations(event, ['HL_01', 'HL_02'])
        assert report[0].message == "Event has multiple stations", report[0].message
        assert report[0].details == "001: HL_01, HL_02", report[0].details

    def test_validate_no_station(self):
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=1, sample_id=None)

        report = zv._validate_stations(event, [])
        assert report[0].message == "No station provided", report[0].message
        assert report[0].details == "001", report[0].details

    def test_validate_invalid_station(self):
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=1, sample_id=None)

        report = zv._validate_stations(event, ["HL_01"])
        assert report[0].message == "Invalid station name", report[0].message
        assert report[0].details == "001: HL_01", report[0].details

    @tag('plankton_parser_test_validate_bad_event')
    def test_validate_bad_event(self):
        # provided a dataframe with missions spelled differently _validate_mission() should return a report
        # indicating lines where the mission name is incorrect
        mission = corefactory.MissionFactory(name="JC28302")
        stn_hl_02 = corefactory.StationFactory(name="HL_02")
        stn_hl_03 = corefactory.StationFactory(name="HL_03")
        event = corefactory.NetEventFactory(mission=mission, station=stn_hl_02, event_id=1, sample_id=575, end_sample_id=578)
        event = corefactory.NetEventFactory(mission=mission, station=stn_hl_03, event_id=2, sample_id=580)

        dataframe = pd.DataFrame(
            columns=zv.REQUIRED_EVENT_COLUMNS,
            data=[
                ("JC283-02", "HL_02", "RINGNET", "202", "001", "150-100", "575", "1-1"),
                ("JC283-02", "HL_01", "RINGNET", "202", "001", "150-100", "576", "1-1"), # should create a too many stations error
                ("JC283-02", "HL_02", "RINGNET", "202", "001", "150-100", "577", "1-1"),
                ("JC283-02", "HL_02", "RINGNET", "202", "001", "150-100", "578", "1-1"),
                ("JC283-02", "HL_02", "RINGNET", "202", "001", "150-100", "579", "1-1"), # invalid ID for event 1
                ("JC283-02", "HL_01", "RINGNET", "202", "002", "150-100", "580", "1-1"), # incorrect station
                ("JC283-02", "BBL_01", "RINGNET", "202", "003", "150-100", "581", "1-1"), # missing event
            ]
        )

        errors = zv._validate_events(dataframe)
        assert errors is not None, "None was returned instead of a dictionary of issues"

        error_index = 0
        assert errors[error_index].message == "Unexpected sample id for event", errors[error_index].message
        assert errors[error_index].details == "001: 579", errors[error_index].details

        error_index = 1
        assert errors[error_index].message == "Event has multiple stations", errors[error_index].message
        assert errors[error_index].details == "001: HL_02, HL_01", errors[error_index].details

        error_index = 2
        assert errors[error_index].message == "Invalid station name", errors[error_index].message
        assert errors[error_index].details == "002: HL_01", errors[error_index].details

        error_index = 3
        assert errors[error_index].message == "Event(s) have not been loaded", errors[error_index].message
        assert errors[error_index].details == "003", errors[error_index].details


    @tag("plankton_parser_test_process_row")
    def test_create_bottles(self):
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=73, sample_id=521844, end_sample_id=521845)

        report = zv.validate_dataframe(self.dataframe)
        assert report is not None, "Report should be None"

        new_bottles = zooplankton_parser.create_bottles(self.dataframe)

        # should have created bottles 521844 and 521845
        bottles = core_models.Bottle.objects.all()
        assert len(bottles) == 2, "incorrect number of bottles"

        # The parser shouldn't call the create_bottles function twice, this is just a test
        # that if bottles were already exist no additional bottles should be created.
        existing_bottles = zooplankton_parser.create_bottles(self.dataframe)

        bottles = core_models.Bottle.objects.all()
        assert len(bottles) == 2, "incorrect number of bottles"

        # should have created samples for bottles.

    @tag("plankton_parser_test_create_samples")
    def test_create_samples(self):
        mission = corefactory.MissionFactory(name="JC28302")
        station = corefactory.StationFactory(name="HL_02")
        event = corefactory.NetEventFactory(mission=mission, station=station, event_id=73, sample_id=521844, end_sample_id=521845)
        file = corefactory.MissionFileFactory(mission=mission, filename=self.sample_file_jc28302_multinet, type=core_models.MissionFileType.Plankton)

        samples = zooplankton_parser.create_samples(file, self.dataframe)

    @tag("plankton_parser_test_create_samples_old_ringnet")
    def test_create_samples_old_ringnet(self):
        mission = corefactory.MissionFactory(name="DY18402")
        file = corefactory.MissionFileFactory(mission=mission, filename=self.sample_file_dy18402_ringnet, type=core_models.MissionFileType.Plankton)
        dataframe: pd.DataFrame = pd.read_excel(self.sample_file_dy18402_ringnet, sheet_name='data')

        dataframe = zooplankton_parser.prep_dataframe(dataframe)
        logger.debug(f"Net type: {dataframe.iloc[0][zv.GEAR_TYPE_COLUMN]}")
        self.create_events_from_dataframe(mission, dataframe)

        samples = zooplankton_parser.create_samples(file, dataframe)
        logger.debug(f"Created samples: {len(samples)}")

    @tag("plankton_parser_test_create_samples_old_multinet")
    def test_create_samples_old_multinet(self):
        mission = corefactory.MissionFactory(name="DY18402")
        file = corefactory.MissionFileFactory(mission=mission, filename=self.sample_file_dy18402_multinet, type=core_models.MissionFileType.Plankton)
        dataframe: pd.DataFrame = pd.read_excel(self.sample_file_dy18402_multinet, sheet_name='data')

        dataframe = zooplankton_parser.prep_dataframe(dataframe)
        logger.debug(f"Net type: {dataframe.iloc[0][zv.GEAR_TYPE_COLUMN]}")
        self.create_events_from_dataframe(mission, dataframe)

        samples = zooplankton_parser.create_samples(file, dataframe)
        logger.debug(f"Created samples: {len(samples)}")

    @tag("plankton_parser_test_create_samples_old_bioness")
    def test_create_samples_old_bioness(self):
        mission = corefactory.MissionFactory(name="HUD2010006")
        file = corefactory.MissionFileFactory(mission=mission, filename=self.sample_file_hud2010006_bioness, type=core_models.MissionFileType.Plankton)
        dataframe: pd.DataFrame = pd.read_excel(self.sample_file_hud2010006_bioness, sheet_name='Sheet1')

        dataframe = zooplankton_parser.prep_dataframe(dataframe)
        logger.debug(f"Net type: {dataframe.iloc[0][zv.GEAR_TYPE_COLUMN]}")
        self.create_events_from_dataframe(mission, dataframe)

        samples = zooplankton_parser.create_samples(file, dataframe)
        logger.debug(f"Created samples: {len(samples)}")

    def test_required_column_pass(self):
        # provided a dataframe with the required columns the _validate_required_columns()
        # function should not raise an exception
        columns: list[str] = zv.REQUIRED_EVENT_COLUMNS.copy()
        dataframe = pd.DataFrame(columns=columns)

        # should not throw an error
        report = zv._validate_required_columns(dataframe)
        assert not report, f"Report was supposed to be empty {report}"

    @tag('plankton_parser_test_missing_columns')
    def test_missing_columns(self):
        # For each of the required columns, test that the _validate_required_columns()
        # function raises an error if any of the columns are missing
        columns: list[str] = zv.REQUIRED_EVENT_COLUMNS.copy()

        for col in columns:
            bad_columns = columns.copy()
            bad_columns.remove(col)
            dataframe = pd.DataFrame(columns=bad_columns)

            report = zv._validate_required_columns(dataframe)
            assert report[0].severity == zv.SEVERITY.BLOCKING, report[0].severity
            assert report[0].message == "Missing required columns", report[0].message
            assert report[0].details == col, report[0].details