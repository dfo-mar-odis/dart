import logging
import re
from typing import Callable

import numpy as np
import pandas as pd

# This is where we get Biochem Codes from
from bio_tables import models as bio_models
from core import models as core_models
from core.parsers.plankton import zooplankton_validation as zv

logger = logging.getLogger('dart')

# ================ Progress indicator ================ #
# Functions that take a progress callback object will report on their progress
# Usage Example:
#
#  def report_progress(message: str, total: int, current: int) -> None:
#     print(f"{message}: {completed}/{total}")
#
#  issues = validate_dataframe(dataframe, progress=report_progress)
#  samples = create_samples(mission_file, dataframe, progress=report_progress)
#
def default_reporter(message: str, total: int, current: int) -> None:
    logger.debug(f"{message}: {current}/{total}")

ProgressCallback = Callable[[str, int, int], None]


# ==================================================== #

HEADER_FIELDS = ["MISSION", "DATE", "STN", "TOW#", "GEAR_TYPE", "MESH", "EVENT", "DEPTH", "SORTER", "SORT_DATE",
                 "SAMPLE_ID", "#SPLITS", "BEAKER", "NUM", "DENOM", "SPLIT_FRACTION", "ORIGINAL TAXON", "TAXA", "NCODE",
                 "ORIGINAL_STAGE", "STAGE", "SEX", "DATA_VALUE", "GENERALS_COMMENT", "PROC_CODE", "WHAT_WAS_IT"]



WHAT_WAS_IT_REGISTER: dict[int, str] = {1: "count", 2: "raw_wet_weight", 3: "raw_dry_weight", 4: "volume", 5: "percent"}

DATA_TAB = 'DATA'

def _uppercase_columns(dataframe: pd.DataFrame) -> pd.DataFrame:
    for column in dataframe.columns:
        dataframe = dataframe.rename(columns={column: column.upper()})

    return dataframe

def _rename_sample_id_column(dataframe: pd.DataFrame) -> pd.DataFrame:
    if "SAMPLEID" in dataframe.columns:
        dataframe = dataframe.rename(columns={"SAMPLEID": zv.SAMPLE_ID_COLUMN})

    return dataframe

def _rename_gear_to_mesh_column(dataframe: pd.DataFrame) -> pd.DataFrame:
    if "GEAR" in dataframe.columns:
        dataframe = dataframe.rename(columns={"GEAR": zv.MESH_SIZE_COLUMN})

    return dataframe

def _combine_start_end_depth_column(dataframe: pd.DataFrame) -> pd.DataFrame:
    if "START_DEPTH" in dataframe.columns and "END_DEPTH" in dataframe.columns:
        dataframe[zv.DEPTH_COLUMN] = (dataframe["START_DEPTH"].astype(str) + "-" + dataframe["END_DEPTH"].astype(str))

    return dataframe

def _add_gear_type_column(dataframe: pd.DataFrame) -> pd.DataFrame:
    if zv.GEAR_TYPE_COLUMN not in dataframe.columns:
        # if events have multiple sample ids this is a multi or bioness file, if not it's a ringnet
        # BIONESS uses a mesh_size of 240 whereas multinets are normally 200.
        has_multiple_sample_ids = (dataframe.groupby(zv.EVENT_COLUMN)[zv.SAMPLE_ID_COLUMN].nunique().gt(1).any())

        net_type = "RINGNET"
        if has_multiple_sample_ids is not None:
            mesh_size = str(dataframe.iloc[0]["MESH"])
            net_type = "BIONESS" if mesh_size == "240" else "MULTINET"

        dataframe[zv.GEAR_TYPE_COLUMN] = net_type

    return dataframe

PREP_DATAFRAME_RULES: list[Callable[[pd.DataFrame], pd.DataFrame]] = [
    _uppercase_columns,
    _rename_sample_id_column,
    _rename_gear_to_mesh_column,
    _combine_start_end_depth_column,
    _add_gear_type_column
]

# prep dataframe is where dataframes created from older file formats can be converted into the new format
def prep_dataframe(dataframe):

    for callable_transform in PREP_DATAFRAME_RULES:
        dataframe = callable_transform(dataframe)

    return dataframe

def _get_gear(gear_type: str, mesh: str) -> dict[str, str]:
    if gear_type.upper() not in core_models.NET_TYPES:
        raise KeyError(f"invalid gear type: {gear_type}")

    gear = core_models.NET_TYPES[gear_type.upper()]
    if gear_type.upper() == "RINGNET":
        if str(mesh) not in gear:
            raise KeyError(f"invalid mesh size: {mesh}")

        return gear[str(mesh)]

    return gear

def _parse_depth_string(depth_str: str) -> tuple[int, int]:
    # If this is a BIONESS or Multinet the depth string will be in the format max-min (i.e 150-100)
    if isinstance(depth_str, str):
        if re.match(r'^\d+-\d+$', depth_str):
            depth = depth_str.split('-')
            return int(depth[0]), int(depth[1])

    # if this is a RINGNET the depth will just be the starting depth and the end depth will be surface
    return int(depth_str), 0

def create_bottles(dataframe: pd.DataFrame, reporter: ProgressCallback | None = None) -> dict[int, core_models.Bottle]:

    if reporter is None:
        reporter = default_reporter

    bottles = []
    sample_ids = dataframe.groupby(zv.EVENT_COLUMN)[zv.SAMPLE_ID_COLUMN].unique()

    total = len(sample_ids)
    for current, (event_id, sample_ids) in enumerate(sample_ids.items()):
        reporter("Processing Events", total, current)
        for sample_id in sample_ids:
            datarow = dataframe[(dataframe[zv.EVENT_COLUMN]==event_id) & (dataframe[zv.SAMPLE_ID_COLUMN]==sample_id)].iloc[0]

            mesh_size = datarow[zv.MESH_SIZE_COLUMN]
            gear = _get_gear(datarow[zv.GEAR_TYPE_COLUMN], mesh_size)
            start_pressure, end_pressure = _parse_depth_string(datarow[zv.DEPTH_COLUMN])

            event = core_models.Event.objects.get(event_id=event_id, instrument__type=core_models.InstrumentType.net)
            bottle = core_models.Bottle.objects.get_or_create(
                event=event,
                bottle_id=sample_id,
                defaults={
                    # must be a BCGearType code
                    "gear_type": gear["GEAR_TYPE"],
                    "mesh_size": gear["MESH_SIZE"],
                    "pressure": start_pressure,
                    "end_pressure": end_pressure,
                    "closed": event.end_date
                }
            )[0]

            bottles.append(bottle)

    return {bottle.bottle_id: bottle for bottle in bottles}

def _get_taxa_code(taxa_id: str) -> int:
    taxa_key = 90000000000000 + int(taxa_id)
    taxa = bio_models.BCNatnlTaxonCode.objects.get(pk=taxa_key)
    return taxa.pk

def _get_sex_code(sex_id: str) -> int:
    return 90000000 + int(sex_id) if not np.isnan(sex_id) else 90000000

def _get_stage_code(stage_id: str) -> int:
    return 90000000 + int(stage_id) if not np.isnan(stage_id) else 90000000

# values taken from AZMP template
def _get_min_sieve(proc_code: int, mesh_size: int):
    if proc_code in [21]:
        return 10
    elif proc_code in [20, 22, 23, 50, 99]:
        return mesh_size / 1000

    return None

# values taken from AZMP template
def _get_max_sieve(proc_code: int):
    if proc_code in [20, 22, 50, 99]:
        return 10
    elif proc_code in [21, 23]:
        return None

    return None

def create_samples(
        mission_file: core_models.MissionFile,
        dataframe: pd.DataFrame,
        reporter: ProgressCallback | None = None,
) -> list[core_models.PlanktonSample]:
    if reporter is None:
        reporter = default_reporter

    sample_list: list[core_models.PlanktonSample] = []
    bottles: dict[int, core_models.Bottle] = create_bottles(dataframe, reporter)

    total = len(dataframe)
    for current, (index, row) in enumerate(dataframe.iterrows()):

        reporter("Processing Samples", total, current)

        # Required identifying columns
        bottle = bottles[row[zv.SAMPLE_ID_COLUMN]]
        taxa_code = _get_taxa_code(row[zv.NCODE_COLUMN])
        sex_code = _get_sex_code(row[zv.SEX_COLUMN])
        stage_code = _get_stage_code(row[zv.STAGE_COLUMN])

        # Required columns
        mesh = row[zv.MESH_SIZE_COLUMN]
        value = row[zv.DATA_VALUE_COLUMN]

        # "PROC_CODE" and "WHAT_WAS_IT" tells us if this should be a count, raw_wet_weight, raw_dry_weight, volume, percent
        proc_code = row[zv.PROC_COLUMN]
        what_was_it = row[zv.WHAT_WAS_IT_COLUMN]

        sample = core_models.PlanktonSample.objects.get_or_create(
            bottle = bottle,
            taxa = taxa_code,
            sex = sex_code,
            stage = stage_code,
            proc_code = proc_code,
        )[0]

        sample.file = mission_file
        sample.split_fraction = row.get(zv.SPLIT_FRACTION_COLUMN, None)
        sample.min_sieve = _get_min_sieve(proc_code, mesh)
        sample.max_sieve = _get_max_sieve(proc_code)
        setattr(sample, WHAT_WAS_IT_REGISTER[int(what_was_it)], value)

        sample.denominator = row.get(zv.DENOMINATOR_COLUMN, None)
        sample.numerator = row.get(zv.NUMERATOR_COLUMN, None)
        sample.sorter = row.get(zv.SORTER_COLUMN, None)
        sample.comments = row.get(zv.GENERAL_COMMENT_COLUMN, None)

        sample_list.append(sample)

    return sample_list


# (check) file - File coming in should have already been saved
# (check) bottle
# (check) taxa
# (check) stage
# (check) sex
# (check) split_fraction
# (check) min_sieve
# (check) max_sieve
# (check) comments
# (check) proc_code
# All Check:
#   count
#   raw_wet_weight
#   raw_dry_weight
#   volume
#   percent
# plank_data_num - This is never actually used
# modifier - Used only for phytoplankton
# flag - Used for Bioness nets


# Example of what we're trying to create
#
# DB Links
# Missions
# '-> Events (event_id) //event_id should match EVENT column
#     |-> Actions (type, date_time)
#     |-> Instruments (type, name) // type is net for a ringnet, multinet or bioness
#     |-> Stations (name) //Should match the STATION column
#     '-> Bottles (sample_id, closed)
#         `-> PlanktonSample
#
# plankton_key = f'{mission.mission_descriptor}_{event.event_id:03d}_{bottle.bottle_id}_{bottle.gear_type}'
#
# Biochem Plankton Station table (BCS_P)
# bcs_row = models.BcsP(
#     plank_sample_key_value=plankton_key,
#     created_date=date_now_string,
#     created_by=uploader,
#     mission_descriptor=mission.mission_descriptor,
#     mission_name=mission.name,
#     mission_leader=mission.lead_scientist,
#     mission_sdate=m_start_date,
#     mission_edate=m_end_date,
#     mission_institute=institute.name if institute else "Not Specified",
#     mission_platform=mission.platform,
#     mission_protocol=mission.protocol,
#     mission_geographic_region=mission.geographic_region,
#     mission_collector_comment=mission.collector_comments,
#     mission_more_comment=mission.more_comments,
#     mission_data_manager_comment=mission.data_manager_comments,
#
#     event_collector_event_id=f'{event.event_id:03d}',
#     event_collector_stn_name=event.station.name,
#     event_sdate=datetime.strftime(event.start_date, "%Y-%m-%d"),
#     event_edate=datetime.strftime(event.end_date, "%Y-%m-%d"),
#     event_stime=datetime.strftime(event.start_date, "%H%M"),
#     event_etime=datetime.strftime(event.end_date, "%H%M"),
#     event_utc_offset=0,
#     event_min_lat=min(event.start_location[0], event.end_location[0]),
#     event_max_lat=max(event.start_location[0], event.end_location[0]),
#     event_min_lon=min(event.start_location[1], event.end_location[1]),
#     event_max_lon=max(event.start_location[1], event.end_location[1]),
#
#     event_collector_comment=None,
#     event_data_manager_comment=DART_EVENT_COMMENT,
#
#     pl_headr_collector_sample_id=bottle.bottle_id,
#     pl_headr_gear_seq=bottle.gear_type,
#
#     # This was set to 1 in the existing AZMP Template for phyto
#     pl_headr_time_qc_code=1,
#
#     # This was set to 1 in the existing AZMP Template for phyto
#     pl_headr_position_qc_code=1,
#     pl_headr_preservation_seq=90000039,
#
#     # use the event starts and stops if not provided by the bottle.
#     pl_headr_sdate=datetime.strftime(event.start_date, "%Y-%m-%d"),
#     pl_headr_edate=datetime.strftime(event.end_date, "%Y-%m-%d"),
#     pl_headr_stime=datetime.strftime(event.start_date, "%H%M"),
#     pl_headr_etime=datetime.strftime(event.end_date, "%H%M"),
#
#     pl_headr_slat=header_slat,
#     pl_headr_elat=header_elat,
#
#     pl_headr_slon=header_slon,
#     pl_headr_elon=header_elon,
#
#     pl_headr_start_depth=start_pressure,
#     pl_headr_end_depth=end_pressure,
#
#     process_flag='NR',
#     data_center_code=institute.data_center_code,
#
#     pl_headr_sounding=header_sounding,
#     pl_headr_collector=header_collector,
#     event_more_comment=header_comment,
#
#     pl_headr_volume_method_seq=bottle_volume[0],
#     pl_headr_volume=bottle_volume[1],
#
#     pl_headr_lrg_plankton_removed=large_plankton_removed,
#     pl_headr_mesh_size=bottle.mesh_size,
#     pl_headr_collection_method_seq=collection_method,
#     pl_headr_collector_deplmt_id=None,
#     pl_headr_procedure_seq=procedure,
#     pl_headr_storage_seq=storage,
#     pl_headr_meters_sqd_flag="Y",
#     pl_headr_collector_comment=event.comments,
#     pl_headr_data_manager_comment=DART_EVENT_COMMENT,
#     pl_headr_responsible_group=mission.protocol,
#     pl_headr_shared_data=shared,
# )
#
# Biochem Plankton Data (BCD_P)
#
# bcd_row = models.BcdP(
#     plank_data_num=count,
#     plank_sample_key_value=plankton_key,
#     pl_gen_national_taxonomic_seq=sample.taxa,
#     pl_gen_collector_taxonomic_id=taxonomic_id,
#     pl_gen_life_history_seq=sample.stage,
#     pl_gen_trophic_seq=90000000,
#     pl_gen_min_sieve=sample.min_sieve,
#     pl_gen_max_sieve=sample.max_sieve,
#     pl_gen_split_fraction=sample.split_fraction,
#     pl_gen_sex_seq=sample.sex,
#     pl_gen_counts=sample.count,
#     pl_gen_count_pct=sample.percent,
#     pl_gen_wet_weight=wet_weight,
#     pl_gen_dry_weight=sample.raw_dry_weight,
#     pl_gen_bio_volume=sample.volume,
#     pl_gen_data_qc_code=sample.flag,
#     pl_gen_presence='Y',
#     pl_gen_collector_comment=sample.collector_comment,
#     pl_gen_source="UNASSIGNED",
#     pl_gen_modifier=sample.modifier,
#     event_collector_event_id=f'{event.event_id:03d}',
#     event_collector_stn_name=event.station.name,
#     mission_descriptor=mission.mission_descriptor,
#     created_by=uploader,
#     data_center_code=mission.data_center,
#     created_date=date_now_string,
#     process_flag='NR'
# )