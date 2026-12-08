import csv
import pandas as pd
import numpy as np

from io import BufferedReader, BytesIO, StringIO

from datetime import datetime

from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower

from django.utils.translation import gettext as _

import core.models
from core import models as core_models
from settingsdb import models as settings_models
from config.utils import updated_value

import logging

logger = logging.getLogger('dart')
logger_notifications = logging.getLogger('dart.user.sampleparser')

# popular excel extensions
excel_extensions = ['xls', 'xlsx', 'xlsm']


def get_file_configs(data, file_type):
    sample_configs = settings_models.SampleTypeConfig.objects.filter(file_type=file_type).order_by('tab')

    # Store headers by tab/skip combination to avoid redundant reads
    tab_headers_cache = {}
    matching_configs = []

    # Convert data to BytesIO once if needed for Excel files
    if file_type in excel_extensions and not isinstance(data, (BufferedReader, BytesIO)):
        data = BytesIO(data)

    # Pre-load Excel file object if needed
    xls_file = pd.ExcelFile(data) if file_type in excel_extensions else None

    for sample_type in sample_configs:
        # Use tab and skip as cache key
        cache_key = (sample_type.tab, sample_type.skip)

        if cache_key not in tab_headers_cache:
            # Only read headers once for each tab/skip combination
            if file_type == 'csv' or file_type == 'dat':
                _, _, field_choices = get_headers(data, file_type, sample_type.tab, sample_type.skip)
                lowercase_fields = {field[0] for field in field_choices}  # Use set for O(1) lookups

            elif file_type in excel_extensions:
                # Check if tab exists
                if sample_type.tab >= len(xls_file.sheet_names):
                    continue

                try:
                    # Use the preloaded xls_file instead of re-reading data
                    xls_data = pd.read_excel(
                        io=xls_file,
                        sheet_name=sample_type.tab,
                        header=None,
                        skiprows=sample_type.skip,
                        nrows=1
                    )

                    if xls_data.empty:
                        continue

                    header = xls_data.iloc[0].tolist()
                    lowercase_fields = {str(column).lower() for column in header}
                except Exception:
                    continue

            tab_headers_cache[cache_key] = lowercase_fields
        else:
            lowercase_fields = tab_headers_cache[cache_key]

        # Check field requirements
        sample_field = sample_type.sample_field.lower()
        value_field = sample_type.value_field.lower()

        if sample_field in lowercase_fields and value_field in lowercase_fields:
            # Check optional fields with more concise logic
            required_fields_present = True
            for field_attr in ['limit_field', 'flag_field', 'comment_field']:
                field_value = getattr(sample_type, field_attr)
                if field_value and field_value.lower() not in lowercase_fields:
                    required_fields_present = False
                    break

            if required_fields_present:
                matching_configs.append(sample_type)

    return matching_configs

def get_headers(data, file_type: str, tab: int = 0, skip: int = -1) -> [int, int, list]:
    field_choices = []
    if file_type == 'csv' or file_type == 'dat':
        skip, csv_header = get_csv_header(data.decode('utf-8').split("\r\n"), skip)
        field_choices = [(str(field).lower(), field) for field in csv_header]
    elif file_type in excel_extensions:
        # users won't understand indexing starts at 0 so whatever we're showing them
        # make sure to subtract one
        tab, df = get_excel_dataframe(data, tab, skip)
        skip = df.index.start if skip == -1 else skip
        field_choices = [(str(column).lower(), column) for column in df.columns]

    return [tab, skip, field_choices]


def get_csv_header(file_string: str, header_row: int = -1) -> [int, list]:
    """ takes a file as a stream and uses a csv reader to locate and pull out
        the most likely line to be the header. This will typically be the first
        line that has a string value for every column.

        If a header row is provided that row is returned as the header row"""
    csv_reader = csv.reader(file_string, delimiter=',')
    skip = 0
    header_fields = next(csv_reader)
    if header_row < 0:
        while '' in header_fields:
            skip += 1
            header_fields = next(csv_reader)
    else:
        for i in range(header_row):
            skip += 1
            header_fields = next(csv_reader)

    return skip, header_fields


def get_excel_dataframe(stream, sheet_number=-1, header_row=-1) -> tuple[int, pd.DataFrame]:
    """ given a file stream this function will iterate over the rows
        to find the most likely row to use as a column header row then
        will return the dataframe """

    tab: int = -1
    # iterate over the dataframe until the header column has been found.
    if isinstance(stream, (bytes, BytesIO)):
        stream = BytesIO(stream)

    with pd.ExcelFile(stream) as xls_file:
        if sheet_number >= 0:
            # if a sheet number is provided use what the user specifies
            sheet_name = xls_file.sheet_names[sheet_number]
        else:
            # use the first sheet as the default
            sheet_name = xls_file.sheet_names[0]

            # If the 'data' tab exists, use that.
            lower_sheet_names = [name.lower() for name in xls_file.sheet_names]
            if "data" in lower_sheet_names:
                sheet_name = xls_file.sheet_names[lower_sheet_names.index("data")]

        tab = xls_file.sheet_names.index(sheet_name)
        if header_row < 0:
            df: pd.DataFrame = pd.read_excel(io=xls_file, sheet_name=sheet_name)
            df: pd.DataFrame = find_header(df, header_row)
        else:
            df: pd.DataFrame = pd.read_excel(io=xls_file, sheet_name=sheet_name, header=header_row)

    return (tab, df,)


def find_header(df, header_row):
    if header_row < 0:
        for i in range(25):
            temp_df = find_header(df, i)
            columns = [c for c in temp_df.columns if not pd.isna(c)]
            if len(columns) <= 1:
                # if only one column was returned, this is not the data we're looking for
                continue

            if False in [isinstance(c, str) for c in columns]:
                # if the columns are not all strings, this is not the data we're looking for
                continue

            test_col = [c.split(":")[0].lower() for c in columns]
            if test_col.count('unnamed') / len(columns) > 0.75:
                # if more than 3/4 of the columns are 'unnamed', this is not the data we're looking for
                continue

            if temp_df.shape[1] / df.shape[1] < 0.75:
                # if more than 3/4 of the columns were removed, this is not the data we're looking for
                continue

            return temp_df

    elif 0 <= header_row < df.shape[0]:
        header = df.iloc[header_row]
        df = df[header_row + 1:]
        df.columns = header

        # if the user says this is the header line then it's the header line
        # reshap the data to remove columns that do not have column names
        # columns = [c for c in df.columns if not pd.isna(c)]
        # df = df.loc[:, columns]

    return df


def _split_function(x):
    if isinstance(x, str):
        # if the value of x is a string, try to split it
        try:
            s_id, r_id = str(x).split("_") if '_' in str(x) else [x, np.nan]
        except ValueError as ex:
            raise ValueError(_("Badly formatted sample id") + f": {x}")
    else:
        # if the value of x is a number keep it and create a nan replica to go with it
        s_id, r_id = [x, np.nan] if not pd.isna(x) else [np.nan, np.nan]

    # if the s_id cannot be cast to an int mark it for removal in the next step
    if not pd.isna(s_id):
        try:
            int(s_id)
        except ValueError:
            s_id = 'N/A'

    return s_id, r_id


def split_sample(dataframe: pd.DataFrame, file_settings: settings_models.SampleTypeConfig) -> pd.DataFrame:
    """ if the sample column of the dataframe is of a string type and contains an underscore
        it should be split into s_id and r_id columns """

    sid, rid = 'sid', 'rid'
    # if the file settings specify blanks aren't allowed in the sample column, get rid of all nan rows
    if not file_settings.allow_blank:
        dataframe = dataframe[dataframe[file_settings.sample_field].notna()]

    # if samples have underscores in their column split, them up and create the initial 's_id', 'r_id' columns
    dataframe[[sid, rid]] = dataframe[file_settings.sample_field].apply(
        lambda x: pd.Series(_split_function(x))
    )

    # copy s_ids to nan rows
    if dataframe[sid].isnull().values.any():
        dataframe[sid] = dataframe[sid].ffill()

    # drop and 's_id' row that is not numeric, keeping any nan rows
    dataframe = dataframe[dataframe["sid"] != "N/A"]

    # Drop rows that that have no data in the value columns
    dataframe = dataframe.dropna(subset=[file_settings.value_field])

    # set the replicate ids
    if dataframe[rid].isnull().values.any():
        tmp = dataframe[[sid, rid]].groupby(sid, group_keys=True).apply(
            lambda x: pd.Series((np.arange(len(x)) + 1), x.index)
        )
        # sort the temp array holding all the rids by their row number so they line up
        # with the dataframe and then assign them to the rid column
        dataframe[rid] = tmp.sort_index(level=1).values

    dataframe[[sid, rid]] = dataframe[[sid, rid]].apply(pd.to_numeric)
    return dataframe


# once all the options are figured out (e.g what tab, what's the sample row, what's the value column)
# this function will convert the dataframe into a sample
def parse_data_frame(mission: core_models.Mission, sample_config: settings_models.SampleTypeConfig,
                     file: core_models.MissionFile, dataframe: pd.DataFrame):
    database = mission._state.db

    # clear errors for this file
    mission.file_errors.filter(file_name=file.filename).delete()

    create_samples = {}
    update_samples = {'fields': set(), 'models': []}

    create_discrete_values = []

    errors = []

    try:
        # convert column names to lower case because it's expected that the file_settings fields will be lowercase
        dataframe.columns = dataframe.columns.str.lower()
        # prep the dataframe by splitting the samples, adding replicates

        dataframe = split_sample(dataframe, sample_config)
        dataframe = dataframe.reset_index(drop=True)
        sample_id_field, replicate_id_field = 'sid', 'rid'
        value_field = sample_config.value_field
        limit_field = sample_config.limit_field
        flag_field = sample_config.flag_field
        comment_field = sample_config.comment_field

        sample_type = sample_config.sample_type
        mission_sample_type = sample_type.get_mission_sample_type(mission)
        bottles = {bottle.bottle_id: bottle for bottle in
                   core_models.Bottle.objects.filter(event__mission=mission, event__instrument__type=core_models.InstrumentType.ctd)}
        bottle_keys = sorted(bottles.keys())

        # for speed, we'll bulk delete Discrete values form all bottles with the requested sample type, then
        # recreate them.
        sample_ids = [sample_id for sample_id in dataframe[sample_id_field].unique()]

        existing_samples = mission_sample_type.samples.filter(
            bottle__event__mission=mission, bottle__event__instrument__type=core_models.InstrumentType.ctd
        )

        core_models.DiscreteSampleValue.objects.filter(sample__bottle__bottle_id__in=sample_ids,
                                                                       sample__type=mission_sample_type).delete()
        replicate_counter = {}
        rows = dataframe.shape[0]
        for index, row in dataframe.iterrows():
            # use the file configurations 'skip' to find the header line.
            # +1 for the header line
            # +1 because index starts at zero
            line = index + sample_config.skip + 2
            logger_notifications.info(f"{file.filename} : " + _("Processing row") + " %d/%d", index, rows)
            sample_id = int(row[sample_id_field])
            replicate = row[replicate_id_field]

            value = row[value_field]

            if str(value).upper() == 'NA' or str(value).strip() == '':
                # if the value is 'na' or 'NA' then skip over this row. Otherwise we'll create an empty
                # Sample and Biochem validation will fail later when a sample with a null value is created.

                # Todo: If this values is blank and there's an existing sample, with no values,
                #  it should probably be removed
                if (existing_sample:=existing_samples.filter(bottle__bottle_id=sample_id)).exists():
                       existing_sample = existing_sample.first()
                       if not existing_sample.discrete_values:
                            existing_sample.delete()
                continue

            if sample_id not in bottle_keys:
                # if this sample ID is in the excluded samples range then skip it.
                if mission.start_underway_sample and mission.end_underway_sample:
                    if sample_id >= mission.start_underway_sample or sample_id <= mission.end_underway_sample:
                        continue

                message = _("Could not find bottle matching id") + f" {sample_id} " + _("replicate") + f" {replicate}\n"
                event = mission.events.filter(sample_id__lte=sample_id, end_sample_id__gte=sample_id)
                if event:
                    event = event.first()
                    message += _("Possible Matching Event") + f" #{event.event_id} " + _("Bottle IDs")
                    message += f" {event.sample_id} - {event.end_sample_id}\n"
                    message += _("Event Comments : ")
                    for action in event.actions.all():
                        if action.comment:
                            message += f"\n{action.get_type_display()} : {action.comment}"

                error = core_models.FileError(mission=mission, file_name=file.filename, line=line,
                                              message=message, type=core_models.ErrorType.sample)
                errors.append(error)
                logger.warning(message)
                continue

            bottle = bottles[sample_id]

            if (existing_sample := existing_samples.filter(bottle=bottle, type=mission_sample_type)).exists():
                # if the sample exists then we want to update it. Not create a new one
                db_sample = existing_sample[0]

                if '' in update_samples['fields']:
                    update_samples['fields'].remove('')

                if len(update_samples['fields']) > 0:
                    update_samples['models'].append(db_sample)
            elif bottle.bottle_id not in create_samples:
                db_sample = core_models.Sample(bottle=bottle, type=mission_sample_type)
                create_samples[bottle.bottle_id] = db_sample
            else:
                db_sample = create_samples[bottle.bottle_id]

            if db_sample.bottle_id not in replicate_counter:
                replicate_counter[db_sample.bottle_id] = []

            # if replicates aren't allowed on this datatype then there should be an error here if the
            # replicate values is greater than 1
            if not sample_config.allow_replicate and replicate > 1:
                message = _("File configuration doesn't allow for replicates. Replicates found for sample with ID")
                message += " : " + str(sample_id)
                error = core_models.FileError(mission=mission, file_name=file.filename, line=line, message=message,
                                              type=core_models.ErrorType.sample)
                errors.append(error)
                logger.warning(message)
                continue

            comment = None
            if comment_field and comment_field in row and not pd.isna(row[comment_field]):
                comment = row[comment_field]

            limit = None
            if limit_field and limit_field in row and not pd.isna(row[limit_field]):
                limit = row[limit_field]

            flag = None
            if flag_field and flag_field in row and not pd.isna(row[flag_field]):
                flag = row[flag_field]

            if replicate in replicate_counter[db_sample.bottle_id]:
                message = _("Duplicate replicate id found for sample ") + str(db_sample.bottle.bottle_id)
                error = core_models.FileError(mission=mission, file_name=file.filename, line=line, message=message,
                                              type=core_models.ErrorType.sample)
                errors.append(error)
                logger.warning(message)
                continue
            else:
                discrete_sample = core_models.DiscreteSampleValue(sample=db_sample, value=value)
                discrete_sample.replicate = replicate
                discrete_sample.comment = comment
                discrete_sample.limit = limit
                discrete_sample.flag = flag
                discrete_sample.file = file
                create_discrete_values.append(discrete_sample)

                replicate_counter[db_sample.bottle_id].append(replicate)

        with transaction.atomic():
            core_models.Sample.objects.bulk_create(create_samples.values())
            if len(update_samples['models']) > 0:
                core_models.Sample.objects.bulk_update(update_samples['models'], update_samples['fields'])

            core_models.DiscreteSampleValue.objects.bulk_create(create_discrete_values)

        # if all goes well, mark the sample_type as requiring an upload if a BioChemUpload entry exists
        if mission_sample_type.uploads.first():
            bcu = mission_sample_type.uploads.first()
            bcu.status = core.models.BioChemUploadStatus.upload
            bcu.modified_date = datetime.now()
            bcu.save()

    except ValueError as ex:
        message = _("Could not read column") + f" '{sample_config.sample_field}'"
        message += " - " + str(ex)
        logger.error(message)
        logger.exception(ex)
        error = core_models.FileError(mission=mission, file_name=file.filename, line=-1, message=message,
                                      type=core_models.ErrorType.sample)
        errors.append(error)
    except Exception as ex:
        message = f"Unknown issue {ex}: see error log"
        logger.error(message)
        logger.exception(ex)
        error = core_models.FileError(mission=mission, file_name=file.filename, line=-1, message=message,
                                      type=core_models.ErrorType.sample)
        errors.append(error)

    core_models.FileError.objects.bulk_create(errors)
