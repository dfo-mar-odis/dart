
from django.urls import reverse_lazy, path
from django.utils.translation import gettext as _


from core.views import MissionMixin, reports

from config.views import GenericDetailView


class FileDetails(MissionMixin, GenericDetailView):
    page_title = _("File Details")
    help_text = _("The files details page shows what files were loaded for a mission and when they were last loaded."
                  "The page also lists sensors and samples loaded and what datatypes were assigned to them.")
    template_name = "core/mission_files.html"

    def get_page_title(self):
        return self.page_title + " : " + self.object.name

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        database = context['database']

        context['mission_id'] = self.object.pk
        context['reports'] = {key: reverse_lazy(reports[key], args=(self.object.pk,))
                              for key in reports.keys()}

        return context


path_prefix = '<str:database>/mission'
url_patterns = [
    path(f'{path_prefix}/files/<int:pk>/', FileDetails.as_view(), name="mission_file_details"),
]
