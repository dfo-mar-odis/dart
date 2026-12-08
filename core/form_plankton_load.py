import pandas as pd

from io import BufferedReader
from io import BytesIO

from PyQt6.QtWidgets import QFileDialog
from bs4 import BeautifulSoup
from crispy_forms.bootstrap import StrictButton
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Field, Layout, Row, Column
from crispy_forms.utils import render_crispy_form

from django import forms
from django.db.models import Subquery, OuterRef
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import reverse_lazy, path
from django.utils.translation import gettext as _
from django_pandas.io import read_frame
from django.conf import settings

from bio_tables.models import BCNatnlTaxonCode, BCSex, BCLifeHistory
from core import models as core_models
from core import forms as core_forms

from core.parsers.PlanktonParser import parse_phytoplankton
from core.parsers.SampleParser import get_excel_dataframe
from core.parsers.BionessParser import parse_bioness
from core.parsers.plankton import zooplankton_parser as zp, zooplankton_validation as zv

from config.utils import load_svg

import logging

debug_logger = logging.getLogger('dart.debug')
logger = logging.getLogger('dart')

user_logger = logging.getLogger("dart.user")

def reporter(message: str, total: int, current: int):
    user_logger.info(message + ": %d/%d", current, total)


class PlanktonForm(forms.Form):
    header = forms.IntegerField(label="Header Line")
    tab = forms.IntegerField(label="Tab")

    def __init__(self, mission, *args, **kwargs):
        self.mission = mission

        tabs = None
        self.file_data = None

        if 'file_data' in kwargs:
            self.file_data = kwargs.pop('file_data')
            if isinstance(self.file_data, BufferedReader):
                tabs = pd.ExcelFile(self.file_data).sheet_names
            else:
                tabs = pd.ExcelFile(BytesIO(self.file_data)).sheet_names

        super().__init__(*args, **kwargs)

        if tabs:
            s_field = self.base_fields['tab']
            self.fields['tab'] = forms.ChoiceField(help_text=s_field.help_text, required=s_field.required)
            self.fields['tab'].choices = [(i, tabs[i]) for i in range(0, len(tabs))]

        self.helper = FormHelper(self)
        self.helper.form_tag = False

        url = reverse_lazy("core:form_plankton_load_plankton", args=(mission.pk,))
        tab_field = Field('tab')
        tab_field.attrs['hx-post'] = url
        tab_field.attrs['hx-target'] = "#div_id_plankton_form"
        tab_field.attrs['class'] = "form-select form-select-sm"

        header_field = Field('header')
        header_field.attrs['hx-post'] = url
        header_field.attrs['hx-target'] = "#div_id_plankton_form"
        header_field.attrs['class'] = "form-control form-control-sm"

        importurl = reverse_lazy("core:form_plankton_import_plankton", args=(mission.pk,))
        button_attrs = {
            'title': _('Import'),
            'name': 'import',
            'hx_get': importurl,
            'hx_target': '#div_id_plankton_message'
        }

        icon = load_svg('arrow-down-square')
        submit = StrictButton(icon, css_class="btn btn-sm btn-primary", **button_attrs)

        self.helper.layout = Layout(
            Row(
                Column(tab_field, css_class='col-auto'),
                Column(header_field, css_class='col-auto'),
                Column(submit, css_class="align-self-end mb-3"),
                css_class='input-group input-group-sm',
                id="div_id_plankton_form_details"
            )
        )


def load_plankton_form(request, mission_id):
    mission = core_models.Mission.objects.get(pk=mission_id)

    if request.method == 'GET':
        # you can only get the file though a POST request
        url = request.path
        attrs = {
            'component_id': 'div_id_plankton_load',
            'message': _("Loading"),
            'alert_type': 'info',
            'hx-trigger': "load",
            'hx-post': url,
        }
        load_card = core_forms.save_load_component(**attrs)
        response = HttpResponse(load_card)
        return response

    if 'plankton_file' not in request.FILES:
        soup = core_forms.AlertSoup("div_id_plankton_load")
        soup.set_status("warning")
        soup.add_message("No File chosen")

        return HttpResponse(soup)

    file = request.FILES['plankton_file']

    # the file can only be read once per request
    data = file.read()
    file_type: str = file.name.split('.')[-1].lower()

    if not file_type.startswith('xls'):
        soup = core_forms.AlertSoup("div_id_plankton_form")
        soup.set_status("warning")
        soup.add_message(_("Only Excel formats are supported for plankton data"))
        return HttpResponse(soup)

    # because this is an excel format, we now need to know what tab and line the header
    # appears on to figure out if this is zooplankton or phytoplankton
    tab = int(request.POST.get('tab', -1) or -1)
    header = -1 if request.htmx.trigger == 'id_tab' else int(request.POST.get('header', -1) or -1)

    dict_vals = request.POST.copy()
    dict_vals['tab'] = tab
    dict_vals['header'] = header

    try:
        mission = core_models.Mission.objects.get(pk=mission_id)
        dict_vals['tab'], dataframe = get_excel_dataframe(stream=data, sheet_number=tab, header_row=(header - 1))
    except Exception as e:
        logger.exception(e)

        soup = core_forms.AlertSoup("div_id_plankton_form")
        soup.set_status("danger")
        soup.add_message(_("Could not read file") + " : " + str(e))
        return HttpResponse(soup)

    soup = BeautifulSoup("", "html.parser")
    soup.append(form_div:=soup.new_tag("div"))

    start = dataframe.index.start if hasattr(dataframe.index, 'start') else 0
    dict_vals['header'] = max(start + 1, header)

    # If the file contains a 'What_was_it' column, then this is a zooplankton file.
    # problem is the column may be uppercase, lowercase, may be a mix, may contain spaces or
    # underscores and may or may not end with a question mark. It very typically is the last column,
    # unless a 'comment' column is present.

    table_html = dataframe.head(10).to_html()
    table_soup = BeautifulSoup(table_html, 'html.parser')
    table = table_soup.find('table')
    table.attrs['class'] = "table table-striped"

    table_div = soup.new_tag('div', attrs={"id": "plankton_data_table"})
    table_div.attrs['class'] = 'vertical-scrollbar'
    table_div.append(table)

    # if request.htmx.target == "plankton_data_table":
    #     return HttpResponse(table_div)

    form = PlanktonForm(mission=mission, data=dict_vals, file_data=data)
    form_html = render_crispy_form(form)

    form_soup = BeautifulSoup(form_html, 'html.parser')
    form_soup.append(table_div)

    form_div.append(form_soup)

    response = HttpResponse(soup)

    return response


def import_plankton(request, mission_id):
    mission = core_models.Mission.objects.get(pk=mission_id)

    if request.method == 'GET':
        # you can only get the file though a POST request
        url = request.path
        component_id = "div_id_plankton_message"
        attrs = {
            'alert_area_id': component_id,
            'message': _("Loading"),
            'logger': user_logger.name,
            'hx-swap': 'outerHTML',
            'alert_type': 'info',
            'hx-trigger': "load",
            'hx-post': url,
        }
        load_card = core_forms.websocket_post_request_alert(**attrs)
        # load_card = core_forms.save_load_component(**attrs)

        return HttpResponse(load_card)

    soup = BeautifulSoup('', 'html.parser')

    # message_div = soup.new_tag('div')
    # message_div.attrs['class'] = "mt-2"
    # message_div.attrs['id'] = "div_id_plankton_message"
    # message_div.attrs['hx-swap-oob'] = "true"
    # soup.append(message_div)

    # form_div = soup.new_tag('div')
    # form_div.attrs['class'] = "row"
    # form_div.attrs['id'] = "div_id_plankton_form"
    # form_div.attrs['hx-swap-oob'] = "true"
    # soup.append(form_div)

    attrs = {
        'component_id': 'div_id_plankton_message_alert',
        'message': _("Success"),
        'alert_type': 'success',
    }

    message_alert = None
    if 'plankton_file' not in request.FILES:
        attrs['message'] = 'No file chosen'
        attrs['alert_type'] = 'warning'
        soup.append(core_forms.blank_alert(**attrs))
        return HttpResponse(soup)

    file = request.FILES['plankton_file']

    # the file can only be read once per request
    data = file.read()

    # because this is an excel format, we now need to know what tab and line the header
    # appears on to figure out if this is zoo or phyto plankton
    tab = int(request.POST.get('tab', -1) or -1)
    header = int(request.POST.get('header', 1) or 1)

    try:
        tab, dataframe = get_excel_dataframe(stream=data, sheet_number=tab, header_row=(header - 1))
        dataframe.columns = map(str.upper, dataframe.columns)
    except Exception as ex:
        logger.exception(ex)
        attrs = {
            'component_id': "div_id_plankton_message_alert",
            'alert_type': "danger",
            'message': _("An unknown issue occurred (see ./logs/error.log).")
        }
        message_alert = core_forms.blank_alert(**attrs)
        soup.append(message_alert)

        response = HttpResponse(soup)
        response['HX-Trigger'] = 'update_samples'
        return response

    try:
        mission_file, created = core_models.MissionFile.objects.get_or_create(
            mission=mission, filename=file.name, type=core_models.MissionFileType.Plankton
        )
        if not created:
            mission.file_errors.filter(file_name__iexact=file.name).delete()
            mission.save() # updates the last loaded time.

        error_report = []
        if 'WHAT_WAS_IT' in dataframe.columns:
            dataframe = zp.prep_dataframe(dataframe)
            error_report = zv.validate_dataframe(dataframe)

            if not zv.has_fatal_errors(error_report):
                zp.create_samples(mission_file, dataframe, reporter)
        else:
            parse_phytoplankton(mission, mission_file, dataframe)

        if error_report:
            context = {
                "mission": mission,
                "blocking": [error for error in error_report if error.severity == zv.SEVERITY.BLOCKING],
                "fixable": [error for error in error_report if error.severity == zv.SEVERITY.FIXABLE],
                "warning": [error for error in error_report if error.severity == zv.SEVERITY.WARNING],
            }
            html = render_to_string('core/components/plankton_error_report.html', context=context)
            error_soup = BeautifulSoup(html, 'html.parser')
            soup.append(error_soup)
        elif (errs := mission.file_errors.filter(file_name__iexact=file.name)).exists():
            # might as well add the list of issues while loading the file to the response so the
            # user knows what went wrong.
            attrs['message'] = _("Completed with issues")
            attrs['alert_type'] = 'warning'
            message_alert = core_forms.blank_alert(**attrs)
            ul = soup.new_tag('ul')
            ul.attrs['class'] = 'vertical-scrollbar-sm'
            for err in errs:
                li = soup.new_tag('li')
                li.string = err.message
                ul.append(li)
            message_alert.find('div').find('div').append(ul)
        else:
            message_alert = core_forms.blank_alert(**attrs)
            html = render_to_string('core/partials/form_plankton_load.html', context={'mission': mission})
            form_soup = BeautifulSoup(html, 'html.parser')

            # upon success we clear the form elements
            file_input = form_soup.find(id="id_input_sample_file")
            file_input.attrs['hx-swap-oob'] = "true"
            soup.append(file_input)

            table = form_soup.find(id="div_id_plankton_form")
            table.attrs['hx-swap-oob'] = "true"
            soup.append(table)

    except KeyError as e:
        errs = mission.file_errors.filter(file_name__iexact=file.name)
        attrs['message'] = _("Could not load with issues")
        attrs['alert_type'] = 'danger'
        message_alert = core_forms.blank_alert(**attrs)
        ul = soup.new_tag('ul')
        ul.attrs['class'] = 'vertical-scrollbar-sm'
        for err in errs:
            li = soup.new_tag('li')
            li.string = err.message
            ul.append(li)
        message_alert.find('div').find('div').append(ul)

    except ValueError as e:
        logger.exception(e)
        attrs = {
            'component_id': "div_id_plankton_message_alert",
            'alert_type': "danger",
            'message': e.args[0]
        }
        message_alert = core_forms.blank_alert(**attrs)
    except Exception as ex:
        logger.exception(ex)
        attrs = {
            'component_id': "div_id_plankton_message_alert",
            'alert_type': "danger",
            'message': _("An unknown issue occurred (see ./logs/error.log).")
        }
        message_alert = core_forms.blank_alert(**attrs)
        soup.append(message_alert)

        response = HttpResponse(soup)
        response['HX-Trigger'] = 'update_samples'
        return response

    if message_alert:
        soup.append(message_alert)

    response = HttpResponse(soup)
    response['HX-Trigger'] = 'update_samples'
    return response


def list_plankton(request, mission_id):
    mission = core_models.Mission.objects.get(pk=mission_id)

    soup = BeautifulSoup('', "html.parser")
    div = soup.new_tag('div')
    div.attrs['id'] = "div_id_plankton_data_table"
    div.attrs['hx-trigger'] = 'update_samples from:body'
    div.attrs['hx-get'] = reverse_lazy('core:form_plankton_list_plankton', args=(mission.pk,))
    div.attrs['hx-swap-oob'] = 'true'
    soup.append(div)

    page = int(request.GET.get('page', 0) or 0)
    page_limit = 50
    page_start = page_limit * page

    samples = core_models.PlanktonSample.objects.filter(bottle__event__mission=mission).order_by(
        'bottle__event__instrument__type', 'bottle__bottle_id'
    )
    if samples.exists():
        data_columns = ["Sample", "Event", "Pressure", "Station", "Type", "Modifier", "Split",
                        "Count", "Wet", "Dry", "Volume", "Percent", "QC", "Comments", "Name", "Sex", "Stage"]

        samples = samples.annotate(
            taxa_name=Subquery(
                BCNatnlTaxonCode.objects.filter(pk=OuterRef('taxa')).values('taxonomic_name')[:1]
            ),
            sex_name = Subquery(
                BCSex.objects.filter(pk=OuterRef('sex')).values('name')[:1]
            ),
            stage_name=Subquery(
                BCLifeHistory.objects.filter(pk=OuterRef('stage')).values('name')[:1]
            )
        ).values("bottle__bottle_id", "bottle__event__event_id", "bottle__pressure",
                 'bottle__event__station__name', "bottle__event__instrument__type", "modifier", "split_fraction",
                 "count", "raw_wet_weight", "raw_dry_weight", "volume", "percent", "flag", "comments", "taxa_name",
                 "sex_name", "stage_name")

        samples = samples[page_start:(page_start + page_limit)]

        dataframe = read_frame(samples)
        dataframe.columns = data_columns

        columns = list(dataframe.columns)
        last_columns = columns[-3:]
        move_columns = columns[:-3]
        insert_position = len(move_columns) - 9
        new_order = (
            move_columns[:insert_position]
            + last_columns
            + move_columns[insert_position:]
        )
        dataframe = dataframe[new_order]
        dataframe = dataframe.fillna('---')
        dataframe['Type'] = dataframe['Type'].map({1: "phyto", 2: "zoo"}, na_action='ignore')

        table_html = dataframe.to_html(index=False)
        table_soup = BeautifulSoup(table_html, 'html.parser')

        table = table_soup.find('table')
        sample_tr = table.find('thead').find('tr')
        if 'style' in sample_tr.attrs:
            sample_tr.attrs.pop('style')

        sample_th = sample_tr.find('th')
        sample_th.string = ""

        database = settings.DATABASES[mission._state.db]['LOADED']
        button = soup.new_tag('A', attrs={'class': 'btn btn-sm btn-primary',
                                          'href': reverse_lazy("core:mission_gear_type_details",
                                                               args=(database, mission_id,
                                                                     core_models.InstrumentType.net.value))})
        button.string = _("Sample")
        sample_th.append(button)

        table.attrs['class'] = 'dataframe table table-striped table-sm tscroll horizontal-scrollbar'
        trs = table.find('tbody').find_all('tr')
        if len(trs) > 0:
            url = reverse_lazy('core:form_plankton_list_plankton', args=(mission.pk,))
            last_tr = trs[-1]
            last_tr.attrs['hx-trigger'] = 'intersect once'
            last_tr.attrs['hx-get'] = url + f"?page={page + 1}"
            last_tr.attrs['hx-swap'] = "afterend"

        div.append(table)
        if page > 0:
            return HttpResponse(table.find('tbody').find_all('tr'))

        return HttpResponse(soup)

    alert_attrs = {
        'component_id': 'div_id_plankton_data_table_alert',
        'alert_type': 'info',
        'message': _("No Plankton samples loaded")
    }
    alert_soup = core_forms.blank_alert(**alert_attrs)
    div.append(alert_soup)

    return HttpResponse(soup)


def upload_multinet(request, mission_id, **kwargs):
    mission = core_models.Mission.objects.get(pk=mission_id)

    app = settings.app if hasattr(settings, 'app') else None
    if not app:
        raise InterruptedError("App object has not been configured")

    start_dir = settings.dir if hasattr(settings, 'dir') else None

    # Create and configure the file dialog
    file_dialog = QFileDialog()
    file_dialog.setWindowTitle("Open multinet files")
    file_dialog.setNameFilter("Multinet File (*.T**)")
    file_dialog.setFileMode(QFileDialog.FileMode.ExistingFiles)
    file_dialog.setDirectory(start_dir)

    # Open the dialog and get the selected file
    if not file_dialog.exec():
        return HttpResponse()

    result = file_dialog.selectedFiles()[0]

    if result:
        for file in result:
            parse_bioness(mission, file)

    return HttpResponse()


url_prefix = "plankton_load"
plankton_urls = [
    path(f'{url_prefix}/multinet/<int:mission_id>/', upload_multinet, name="form_plankton_upload_multinet"),

    path(f'{url_prefix}/load/<int:mission_id>/', load_plankton_form, name="form_plankton_load_plankton"),
    path(f'{url_prefix}/import/<int:mission_id>/', import_plankton, name="form_plankton_import_plankton"),
    path(f'{url_prefix}/list/<int:mission_id>/', list_plankton, name="form_plankton_list_plankton"),

]
