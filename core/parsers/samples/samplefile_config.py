from dataclasses import dataclass
from io import BytesIO
from typing import Self, Sequence

from core.parsers.samples.samplefile_parser_abstract import AbstractFileParser
from core.parsers.samples.samplefile_parser_csv_or_dat import CSVFileParser, DATFileParser
from core.parsers.samples.samplefile_parser_xls import XLSFileParser

from settingsdb.models import SampleFileConfig, SampleFileConfigColumns

FILE_PARSER_REGISTER = {
    'XLS': XLSFileParser,
    'CSV': CSVFileParser,
    'DAT': DATFileParser
}

@dataclass
class FileConfigColumns:
    alias: str | None
    value_column: str
    detection_limit_column: str | None
    quality_control_column: str | None
    datatype_id: int = -1

@dataclass
class FileConfigData:
    file_type: str
    tab_names: list[str]
    column_names: list[str]

    sample_column: str | None
    comment_column: str | None

    selected_tab: int = -1
    header_line_number: int = -1

    allow_replicates: bool = True

    # If blank sample ids are not ignored, that means one row contains the sample ID for the first replicate
    # and if the next row is blank, the previous sample ID should be used, but as an incremented replicate number.
    # Which is the common format for Chlorophyll data.
    # In most cases this won't matter because most data types will have repeated sample IDs or will have a
    # sample ID with an underscore and a number to represent a replicate (e.g 565002_1, 565002_2).
    # The only time this really matters is if we want to ignore values that appear on lines with no sample ID
    # such as with Salinity data where there may be up to 10 lines of data, and line 11 is the average of the runs.
    # Only line 11 will contain a sample ID, we want to ignore the other lines.
    ignore_blank_sample_ids: bool = False
    value_columns: list[FileConfigColumns] | None = None

    def get_column_position_by_name(self, column_name: str | None):
        if not column_name:
            return {"id": "", "str": ""}

        col_dict: dict[str, dict[str, int | str]] = {c.upper(): {"id": idx, "str": c} for idx, c in enumerate(self.column_names)}
        return col_dict[column_name.upper()]

    def get_column_position_by_index(self, index: int):
        if index < 0:
            return {"id": "", "str": ""}

        col_dict: dict[int, dict[str, int | str]] = {idx: {"id": idx, "str": c} for idx, c in enumerate(self.column_names)}
        return col_dict[index]

def file_config_from_db(db_config: SampleFileConfig, file_name: str, file_content: BytesIO):
    fc = parse_file(file_name, file_content, db_config.tab)

    columns = [col.upper() for col in fc.column_names]
    if db_config.sample_id_column_name.upper() not in columns:
        raise IndexError("Sample ID not found in config columns")

    fc.header_line_number = db_config.header_line or 0
    # set allow_replicates / ignore_blank_sample_ids mapping
    fc.allow_replicates = db_config.allow_replicates
    fc.ignore_blank_sample_ids = not db_config.allow_blank_sample_ids
    # build value_columns from SampleFileConfigColumns rows
    fc.sample_column = db_config.sample_id_column_name.upper()
    if db_config.comment_column_name:
        fc.comment_column = db_config.comment_column_name.upper()

    vcs = []
    for c in db_config.config_columns.all():
        vc = FileConfigColumns()
        vc.alias = c.column_alias
        # find indices by header name
        vc.value_column = c.value_column_name.upper()
        if c.detection_limit_column_name:
            vc.detection_limit_column = c.detection_limit_column_name.upper()

        if c.quality_control_column_name:
            vc.quality_control_column = c.quality_control_column_name.upper()

        # if your FileConfigColumns doesn't accept alias attribute, extend or store it externally
        vcs.append(vc)
    fc.value_columns = vcs
    return fc

def _find_column_index(column_names: list[str], column_name_priority_list: list[str]) -> tuple[int, str] | None:
    upper_column_names = [(c.upper() if c else '') for c in column_names]
    for scn in column_name_priority_list:
        if scn in upper_column_names:
            index = upper_column_names.index(scn)
            return index, column_names[index]

    return None

def parse_file(filename: str, content: BytesIO | bytes, tab: int = -1) -> FileConfigData:
    ext = filename.rsplit(".")[1]
    stream = BytesIO(content) if isinstance(content, bytes) else content
    file_type = ext[:3].upper()
    parser = FILE_PARSER_REGISTER[file_type](stream)

    tab_names = parser.get_tab_names()
    header_row, column_names = parser.find_header_line(tab)
    selected_tab = parser.selected_tab

    # list of common names for sample IDs in a priority order. Some files may have both a "sample_id" and "bottle label"
    # column, so if bottle label is found first that's the column to be used
    expected_sample_column_names = ['BOTTLE LABEL', 'DIS_DETAIL_COLLECTOR_SAMPLE_ID', 'SAMPLE_ID', 'SAMPLE', 'I.D.',
                                    'TURNERID', 'ID']
    sample_column = _find_column_index(column_names, expected_sample_column_names)
    sample_column_name = sample_column[1].upper() if sample_column else None

    expected_sample_column_names = ['COMMENT', 'COMMENTS']
    comment_column = _find_column_index(column_names, expected_sample_column_names)
    comment_column_name = comment_column[1].upper() if comment_column else None

    return FileConfigData(file_type, tab_names, column_names, sample_column_name, comment_column_name, selected_tab, header_row)