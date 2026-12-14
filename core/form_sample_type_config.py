import dataclasses
from typing import Any

from bs4 import BeautifulSoup
from crispy_forms.bootstrap import StrictButton
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Field, Column, Row, Div
from crispy_forms.utils import render_crispy_form
from django.core.exceptions import ValidationError
from django.db import transaction

from django.forms import model_to_dict
from django.utils.translation import gettext as _
from django.http import HttpResponse, QueryDict
from django.urls import path, reverse
from django import forms

from bio_tables.models import BCDataType
from core.parsers.samples.samplefile_config import FileConfig, parse_file, FileConfigColumns
from core import forms as core_forms

from settingsdb.models import SampleFileConfig, SampleFileConfigColumns

import logging
notification_logger = logging.getLogger("dart.user")

def _get_dict_val(dictionary, key):
    return dictionary.getlist(key, []) if isinstance(dictionary, QueryDict) else dictionary.get(key, [])


class NewConfigForm(forms.Form):
    config_name = forms.CharField(label=_("Name"))
    config_description = forms.CharField(label=_("Description"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Row(
                    Column(Field('config_name', css_class="form-control form-control-sm")),
                    Column(Field('config_description', css_class="form-control form-control-sm")),
                ),
            )
        )

class ConfigDetailsForm(forms.Form):

    file_type = forms.ChoiceField()
    tab_names = forms.MultipleChoiceField()
    column_names = forms.MultipleChoiceField()
    selected_config = forms.ChoiceField(label=_("Configuration"), required=False)

    def __init__(self, *args, **kwargs):
        initial = kwargs.get("initial", {})
        tab_choices = initial.get("tab_names", [])
        column_choices = initial.get("column_names", [])

        super().__init__(*args, **kwargs)

        self.fields['tab_names'].choices = [(idx, tab) for idx, tab in enumerate(tab_choices)]
        self.fields['column_names'].choices = [(idx, tab) for idx, tab in enumerate(column_choices)]

        sfc_query = SampleFileConfig.objects.all()
        self.fields['selected_config'].choices = [(0, "------")] + [(sfc.pk, f"{sfc.name} - {sfc.description if sfc.description else _("No Description")}") for sfc in sfc_query]

        sfc_field = Field('selected_config', css_class='form-select form-select-sm')

        save_attrs = {
            'hx-trigger': "click",
            'hx-post': reverse("core:form_sample_type_config_name"),
            'hx-target': '#div_id_config_name',
        }
        save_btn = StrictButton(_("Save"), **save_attrs, css_class="btn btn-sm btn-primary")
        load_attrs = {
            'hx-trigger': "click, load_samples_from_config from:body",
            'hx-post': reverse("core:form_sample_type_config_load"),
            'hx-target': '#div_id_config_message_area',
        }
        load_btn = StrictButton(_("Load"), **load_attrs, css_class="btn btn-sm btn-secondary")
        delete_btn = StrictButton(_("Delete"), css_class="btn btn-sm btn-danger")

        self.helper = FormHelper(self)
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Field('file_type', type='hidden'),
            Field('tab_names', type='hidden'),
            Field('column_names', type='hidden'),
            Div(
                Row(Column(sfc_field)),
                Row(
                    Column(load_btn, css_class="col"),
                    Column(save_btn, delete_btn, css_class="col-auto")
                ),
            )
        )

class ConfigSettingsForm(forms.Form):
    tab = forms.ChoiceField(label=_("Selected Tab"), required=False)
    header_line = forms.IntegerField(label=_("Header Line"))
    sample_id_column_name = forms.ChoiceField(label=_("Sample ID Column"))
    comment_column_name = forms.ChoiceField(label=_("Comment Column"), required=False)

    allow_replicates = forms.BooleanField(label=_("Allow Replicates"), required=False)
    allow_blank_sample_ids = forms.BooleanField(label=_("Blank IDs are Replicates"), required=False)

    def __init__(self, *args, **kwargs):
        initial = kwargs.get("initial", {})
        tab_choices = _get_dict_val(initial, 'tab_names')
        column_choices = _get_dict_val(initial, 'column_names')

        super().__init__(*args, **kwargs)

        column_names = [('', "------")] + [(col.upper(), col) for col in column_choices]

        self.fields['sample_id_column_name'].choices = column_names
        sample_column_field = Field('sample_id_column_name', css_class='form-select form-select-sm')

        self.fields['comment_column_name'].choices = column_names
        comment_column_field = Field('comment_column_name', css_class='form-select form-select-sm')

        self.fields['tab'].choices = [(idx, tab) for idx, tab in enumerate(tab_choices)]
        selected_tab_field = Field('tab', css_class='form-select form-select-sm')
        if len(tab_choices) <= 0:
            selected_tab_field.attrs['disabled'] = 'disabled'

        header_line_field = Field('header_line', css_class='form-control form-control-sm')

        self.helper = FormHelper(self)
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Row(
                Column(selected_tab_field),
                Column(header_line_field),
                Column(sample_column_field),
                Column(comment_column_field),
                Column(
                    Field('allow_replicates', title=_("If yes, replicates are allowed\nIf no, duplicat sample IDs will cause errors"), css_class='input-control input-control-sm'),
                    Field('allow_blank_sample_ids', title=_("If yes, empty sample ID rows will count as replicates\nIf no, empty sample ID rows will be ignored"), css_class='input-control input-control-sm'),
                )
            )
        )

class ConfigColumnsForm(forms.Form):
    column_alias = forms.CharField(label=_("Alias"), required=False)
    value_column_name = forms.ChoiceField(label=_("Value Column"))
    quality_control_column_name = forms.ChoiceField(label=_("QC Flag"), required=False)
    detection_limit_column_name = forms.ChoiceField(label=_("Detection Limit"), required=False)
    datatype_id = forms.IntegerField(label=_("Biochem Data Type Seq."), required=False)

    def clean_column_alias(self):
        alias = self.cleaned_data['column_alias']
        if alias.strip() != "":
            return alias

        datatype_id = int(self.cleaned_data.get('datatype_id', '-1'))
        if datatype_id > 0:
            datatype = BCDataType.objects.get(pk=datatype_id)
            return datatype.method

        self.add_error('datatype_id', "Data Type or Alias is required")
        raise ValidationError("Data Type or Alias is required")

    def __init__(self, *args, **kwargs):
        initial = kwargs.get("initial", {})
        column_choices = _get_dict_val(initial, 'column_names')

        super().__init__(*args, **kwargs)

        columns = [("", "------") ] + [(col.upper(), col) for col in column_choices]
        self.fields['value_column_name'].choices = columns
        value_column_field = Field("value_column_name", css_class="form-select form-select-sm")

        self.fields['quality_control_column_name'].choices = columns
        self.fields['detection_limit_column_name'].choices = columns

        self.helper = FormHelper(self)
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Row(
                Column(value_column_field),
                Column(Field("quality_control_column_name", css_class="form-select form-select-sm")),
                Column(Field("detection_limit_column_name", css_class="form-select form-select-sm")),
                Column(Field("datatype_id", css_class="form-control form-control-sm")),
                Column(Field("column_alias", css_class="form-control form-control-sm")),
            )
        )

def _to_soup(crispy_form):
    html = render_crispy_form(crispy_form)
    return BeautifulSoup(html, 'html.parser')

def _post_to_file_config(config_dict: QueryDict) -> FileConfig:
    fc_list = [
        config_dict.get("file_type", None),
        config_dict.getlist("tab_names", []),
        config_dict.getlist("column_names", []),
        config_dict.get("sample_id_column_name", None),
        config_dict.get("comment_column_name", None),
        config_dict.get("tab", None),
        config_dict.get("header_line", None),
        config_dict.get("allow_replicates", None),
        config_dict.get("allow_blank_sample_ids", None)
    ]

    file_config = FileConfig(*fc_list)
    file_column_list = zip(
        config_dict.getlist("column_alias"),
        config_dict.getlist("value_column_name"),
        config_dict.getlist("detection_limit_column_name"),
        config_dict.getlist("quality_control_column_name"),
        config_dict.getlist("datatype_id"),
    )

    value_columns = []
    for z in file_column_list:
        col = [val if val else None for val in z]
        if col.count(None) == len(col):
            continue

        col_config = FileConfigColumns(*col)
        if not col_config.column_alias and col_config.datatype_id:
            datatype = BCDataType.objects.get(pk=col_config.datatype_id)
            col_config.column_alias = datatype.method
        value_columns.append(col_config)

    file_config.value_columns = value_columns
    return file_config

def init_forms(request) -> HttpResponse:
    file = request.FILES.get("sample_file")
    config: FileConfig = parse_file(file.name, file)

    config_dict = dataclasses.asdict(config)

    soup = BeautifulSoup("", "html.parser")

    soup.append(soup.new_tag("div", attrs={"id": "div_id_config_message_area"}))
    soup.append(config_row:=soup.new_tag("div", attrs={"class": "row mb-2"}))

    config_row.append(existing_config:=soup.new_tag("div", attrs={"class": "col-auto brdr"}))
    existing_config.append(_to_soup(ConfigDetailsForm(initial=config_dict)))

    config_name_attrs = {
        'id': "div_id_config_name",
        'class': "col",
        'hx-get': reverse("core:form_sample_type_config_name"),
        'hx-trigger': "change from:#id_selected_config",
        'hx-include': "#id_form_load_samples"
    }
    config_row.append(existing_config:=soup.new_tag("div", attrs=config_name_attrs))
    existing_config.append(_to_soup(NewConfigForm()))

    config_form_attrs = {
        'id': "div_id_config_settings",
        'class': "card card-body mb-2",
        'hx-get': reverse("core:form_sample_type_config_form"),
        'hx-trigger': "change from:#id_selected_config",
        'hx-include': "#id_form_load_samples"
    }
    soup.append(config_form:=soup.new_tag("div", attrs=config_form_attrs))
    config_form.append(_to_soup(ConfigSettingsForm(initial=config_dict)))

    config_column_form = ConfigColumnsForm(initial=config_dict)
    soup.append(col_config:=soup.new_tag("div", attrs={"class": "card card-body"}))
    config_col_attrs = {
        'id': "div_id_config_columns",
        'hx-get': reverse("core:form_sample_type_config_columns_form"),
        'hx-trigger': "change from:#id_selected_config",
        'hx-include': "#id_form_load_samples"
    }
    col_config.append(columns_form:=soup.new_tag("div", attrs=config_col_attrs))
    columns_form.append(_to_soup(config_column_form))
    return HttpResponse(soup)

def _get_config_name(config_dict: QueryDict) -> NewConfigForm:
    sample_config_id = int(config_dict.get("selected_config", "-1"))
    initial = {}
    if sample_config_id > 0:
        sfc = SampleFileConfig.objects.get(pk=sample_config_id)
        initial = {
            "config_name": sfc.name,
            "config_description": sfc.description
        }

    return NewConfigForm(data=initial, initial=initial)

def config_name_form(request):
    if request.method == "POST":
        config = _get_config_name(request.POST)
        if config.is_valid():
            soup = _to_soup(config)
            div = soup.find("div")
            div.attrs['hx-trigger'] = "load"
            div.attrs['hx-post'] = reverse("core:form_sample_type_config_form")
            div.attrs['hx-target'] = "#div_id_config_settings"
            response = HttpResponse(soup)
            return response
    else:
        config = _get_config_name(request.GET)

    soup = _to_soup(config)
    return HttpResponse(soup)

def _get_config_form(request_dict: QueryDict) -> ConfigSettingsForm:
    column_names = request_dict.getlist("column_names")
    tab_names = request_dict.getlist("tab_names")

    sample_config_id = int(request_dict.get("selected_config", "-1"))
    if sample_config_id > 0:
        sfc = SampleFileConfig.objects.get(pk=sample_config_id)
        cc_dict = model_to_dict(sfc)
        cc_dict['column_names'] = column_names
        cc_dict['tab_names'] = tab_names
        cc_dict['sample_id_column_name'] = cc_dict['sample_id_column_name'].upper()
        cc_dict['comment_column_name'] = cc_dict['comment_column_name'].upper()
        config_form = ConfigSettingsForm(data=request_dict, initial=cc_dict)
    else:
        config_form = ConfigSettingsForm(data=request_dict, initial=request_dict)

    return config_form

def config_settings(request):
    if request.method == "POST":
        config_form = _get_config_form(request.POST)
        if config_form.is_valid():
            soup = _to_soup(config_form)
            div = soup.find("div")
            div.attrs['hx-trigger'] = "load"
            div.attrs['hx-post'] = reverse("core:form_sample_type_config_columns_form")
            div.attrs['hx-target'] = "#div_id_config_columns"
            response = HttpResponse(soup)
            return response
    elif request.method == "GET":
        config_form = _get_config_form(request.GET)
    else:
        config_form = ConfigSettingsForm()

    soup = _to_soup(config_form)
    return HttpResponse(soup)

def _get_config_columns(cc_dict):
    cc_dict['value_column_name'] = cc_dict['value_column_name'].upper() if cc_dict['value_column_name'] else None
    cc_dict['detection_limit_column_name'] = cc_dict['detection_limit_column_name'].upper() if cc_dict[
        'detection_limit_column_name'] else None
    cc_dict['quality_control_column_name'] = cc_dict['quality_control_column_name'].upper() if cc_dict[
        'quality_control_column_name'] else None
    return ConfigColumnsForm(data=cc_dict, initial=cc_dict)

def config_column_forms(request):

    count = 0
    soup = BeautifulSoup("", "html.parser")

    if request.method == "POST":
        is_valid = True
        column_names = request.POST.getlist("column_names")
        sample_config_id = int(request.POST.get("selected_config", "-1"))
        file_config = _post_to_file_config(request.POST)
        if file_config.value_columns:
            for file_column in file_config.value_columns:
                cc_dict = dataclasses.asdict(file_column)
                cc_dict['column_names'] = column_names
                config_form = _get_config_columns(cc_dict)
                is_valid = is_valid and config_form.is_valid()
                config_form.helper.form_show_labels = count < 1
                soup.append(_to_soup(config_form))
                count += 1

        if is_valid:
            div = soup.find("div")
            div.attrs['hx-trigger'] = "load, save_samples_from_config from:body"
            div.attrs['hx-post'] = reverse("core:form_sample_type_config_save")
            div.attrs['hx-target'] = "#div_id_config_message_area"
    else:
        column_names = request.GET.getlist("column_names")
        sample_config_id = int(request.GET.get("selected_config", "-1"))
        if sample_config_id > 0:
            sfc = SampleFileConfig.objects.get(pk=sample_config_id)
            for config_column in sfc.config_columns.all():
                cc_dict = model_to_dict(config_column)
                cc_dict['column_names'] = column_names
                config_form = _get_config_columns(cc_dict)
                config_form.helper.form_show_labels = count < 1
                soup.append(_to_soup(config_form))
                count += 1

    config_form = ConfigColumnsForm(initial={"column_names": column_names})
    config_form.helper.form_show_labels = count < 1
    soup.append(_to_soup(config_form))
    return HttpResponse(soup)

def config_save(request):
    soup = core_forms.StatusAlert("div_id_content_load")
    if not soup.is_socket_connected(notification_logger.name):
        soup.set_socket(notification_logger.name)
        soup.set_message("Initializing")
        soup.include_progress_bar()
        response = HttpResponse(soup)
        response['HX-Trigger-After-Settle'] = "save_samples_from_config"
        return response

    selected_config = int(request.POST.get("selected_config", "-1"))

    file_config = _post_to_file_config(request.POST)

    config_name = request.POST.get("config_name")
    config_description = request.POST.get("config_description")
    with transaction.atomic():
        if selected_config > 0:
            sample_config = SampleFileConfig.objects.get(pk=selected_config)
            sample_config.name = config_name
            sample_config.description = config_description
        else:
            sample_config = SampleFileConfig.objects.create(name=config_name, description=config_description)

        sample_config.sample_id_column_name = file_config.sample_id_column_name
        sample_config.comment_column_name = file_config.comment_column_name
        sample_config.tab = file_config.tab
        sample_config.allow_blank_sample_ids = bool(file_config.allow_blank_sample_ids)
        sample_config.allow_replicates = bool(file_config.allow_replicates)
        sample_config.file_type = file_config.file_type
        sample_config.header_line = file_config.header_line
        sample_config.save()

        sample_config.config_columns.all().delete()
        if file_config.value_columns:
            new_columns = []
            for file_config_col in file_config.value_columns:
                new_columns.append(SampleFileConfigColumns(file_config_id=sample_config.pk, **dataclasses.asdict(file_config_col)))
            SampleFileConfigColumns.objects.bulk_create(new_columns)

    return HttpResponse()

def config_load(request):
    soup = core_forms.StatusAlert("div_id_content_load")
    if not soup.is_socket_connected(notification_logger.name):
        soup.set_socket(notification_logger.name)
        soup.set_message("Initializing")
        soup.include_progress_bar()
        response = HttpResponse(soup)
        response['HX-Trigger-After-Settle'] = "load_samples_from_config"
        return response

    file_config = _post_to_file_config(request.POST)

    return HttpResponse()

url_patterns = [
    path('sample_config/header/', init_forms, name='form_sample_type_init'),
    path('sample_config/header/config/name', config_name_form, name='form_sample_type_config_name'),
    path('sample_config/header/config/settings', config_settings, name='form_sample_type_config_form'),
    path('sample_config/header/config/columns', config_column_forms, name='form_sample_type_config_columns_form'),

    path('sample_config/config/load', config_load, name='form_sample_type_config_load'),
    path('sample_config/config/save', config_save, name='form_sample_type_config_save'),
]
