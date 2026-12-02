from django.apps import apps
from django.test.runner import DiscoverRunner


class UnmanagedTablesRunner(DiscoverRunner):
    """The live tables are managed = False; tests need them created in the throwaway test database"""

    def setup_databases(self, **kwargs):
        for model in apps.get_models():
            model._meta.managed = True
        return super().setup_databases(**kwargs)
