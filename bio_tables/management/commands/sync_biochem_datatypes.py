import logging

from django.core.management.base import BaseCommand

from bio_tables import sync_tables

logger = logging.getLogger('dart')


class Command(BaseCommand):

    help = "Connect to Biochem database to download and synchronize biochem lookup values"

    def add_arguments(self, parser):
        parser.add_argument('tns', type=str, help='Biochem server TNS name')
        parser.add_argument('user', type=str, help='Biochem loader account name')
        parser.add_argument('password', type=str, help='Biochem loader password')

    def handle(self, *args, **options):
        tns = options['tns']
        user = options['user']
        password = options['password']

        sync_tables.connect_tns(user, password, tns)
        sync_tables.sync_all(force_create_fixture=False)