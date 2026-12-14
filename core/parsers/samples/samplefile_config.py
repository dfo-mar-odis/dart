from dataclasses import dataclass
from io import BytesIO

from core.parsers.samples.samplefile_parser_csv_or_dat import CSVFileParser, DATFileParser
from core.parsers.samples.samplefile_parser_xls import XLSFileParser

from settingsdb.models import SampleFileConfig

# list of common names for sample IDs in a priority order. Some files may have both a "sample_id" and "bottle label"
# column, so if bottle label is found first that's the column to be used
COMMON_SAMPLE_COLUMNS = ['BOTTLE LABEL', "BOTTLELABEL", 'DIS_DETAIL_COLLECTOR_SAMPLE_ID',
                         'SAMPLE_ID', 'SAMPLE', 'I.D.', 'TURNERID', 'ID']

COMMON_COMMENT_COLUMNS = ['COMMENT', 'COMMENTS']

FILE_PARSER_REGISTER = {
    'XLS': XLSFileParser,
    'CSV': CSVFileParser,
    'DAT': DATFileParser
}

def get_parser(extension: str, content: BytesIO | bytes):
    stream = BytesIO(content) if isinstance(content, bytes) else content
    return FILE_PARSER_REGISTER[extension](stream)

@dataclass
class FileConfigColumns:
    column_alias: str | None
    value_column_name: str
    detection_limit_column_name: str | None = None
    quality_control_column_name: str | None = None
    datatype_id: int | None = None


@dataclass
class FileConfig:
    file_type: str
    tab_names: list[str]
    column_names: list[str]

    sample_id_column_name: str | None
    comment_column_name: str | None = None

    tab: int | None = None
    header_line: int = -1

    allow_replicates: bool = True

    # If blank sample ids are not ignored, that means one row contains the sample ID for the first replicate
    # and if the next row is blank, the previous sample ID should be used, but as an incremented replicate number.
    # Which is the common format for Chlorophyll data.
    # In most cases this won't matter because most data types will have repeated sample IDs or will have a
    # sample ID with an underscore and a number to represent a replicate (e.g 565002_1, 565002_2).
    # The only time this really matters is if we want to ignore values that appear on lines with no sample ID
    # such as with Salinity data where there may be up to 10 lines of data, and line 11 is the average of the runs.
    # Only line 11 will contain a sample ID, we want to ignore the other lines.
    allow_blank_sample_ids: bool = False
    value_columns: list[FileConfigColumns] | None = None

    def get_column_details_by_name(self, column_name: str | None):
        if not column_name:
            return {"id": "", "str": ""}

        col_dict: dict[str, dict[str, int | str]] = {c.upper(): {"id": idx, "str": c} for idx, c in
                                                     enumerate(self.column_names)}
        return col_dict[column_name.upper()]

    def get_column_details_by_index(self, index: int):
        if index < 0:
            return {"id": "", "str": ""}

        col_dict: dict[int, dict[str, int | str]] = {idx: {"id": idx, "str": c} for idx, c in
                                                     enumerate(self.column_names)}
        return col_dict[index]


def file_config_from_db(db_config: SampleFileConfig, file_name: str, file_content: BytesIO):
    # Read a file for columns and tabs in the file, but then set values to match the SampleFileConfig object
    fc = parse_file(file_name, file_content, db_config.tab)

    columns = [col.upper() for col in fc.column_names]
    if db_config.sample_id_column_name.upper() not in columns:
        raise IndexError("Sample ID not found in config columns")

    fc.header_line = db_config.header_line or 0
    # set allow_replicates / ignore_blank_sample_ids mapping
    fc.allow_replicates = db_config.allow_replicates
    fc.allow_blank_sample_ids = not db_config.allow_blank_sample_ids
    # build value_columns from SampleFileConfigColumns rows
    fc.sample_id_column_name = db_config.sample_id_column_name.upper()
    if db_config.comment_column_name:
        fc.comment_column_name = db_config.comment_column_name.upper()

    vcs = []
    for c in db_config.config_columns.all():
        vc = FileConfigColumns(c.column_alias, c.value_column_name, c.detection_limit_column_name, c.quality_control_column_name, c.datatype_id)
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


def parse_file(filename: str, content: BytesIO | bytes, tab: int = -1) -> FileConfig:
    ext = filename.rsplit(".")[1].upper()
    file_type = ext[:3] if ext[:3] == "XLS" else ext

    parser = get_parser(file_type, content)

    tab_names = parser.get_tab_names()
    header_row, column_names = parser.find_header_line(tab)
    selected_tab = parser.selected_tab

    sample_column = _find_column_index(column_names, COMMON_SAMPLE_COLUMNS)
    sample_column_name = sample_column[1].upper() if sample_column else None

    comment_column = _find_column_index(column_names, COMMON_COMMENT_COLUMNS)
    comment_column_name = comment_column[1].upper() if comment_column else None

    return FileConfig(file_type, tab_names, column_names, sample_column_name, comment_column_name, selected_tab,
                      header_row)
