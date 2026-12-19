"""Phase 6a: Migrationen 0088 (buchhaltung) / 0035 (personen) / 0028 (objekte) - Rueckweg und erneutes Vorwaerts inkl. Seed."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

VOR_6A = [('buchhaltung', '0087_miet_autobuchung'), ('personen', '0034_mietvertrag_autobuchung_ausgeschlossen'),
          ('objekte', '0027_objekt_miet_autobuchung')]


class BKMigrationRoundtripTest(TransactionTestCase):

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_rueckweg_entfernt_tabellen_und_spalten_vorwaerts_seedet_neu(self):
        executor = MigrationExecutor(connection)
        executor.migrate(VOR_6A)
        tabellen = connection.introspection.table_names()
        for name in ('buchhaltung_bkkostenart', 'buchhaltung_bkkostenzuordnung', 'personen_mietvertragpersonen'):
            self.assertNotIn(name, tabellen)
        spalten = {c.name for c in connection.introspection.get_table_description(connection.cursor(), 'objekte_objekt')}
        self.assertNotIn('bk_faelligkeit_tage', spalten)

        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        apps = MigrationExecutor(connection).loader.project_state(executor.loader.graph.leaf_nodes()).apps
        self.assertEqual(apps.get_model('buchhaltung', 'BKKostenart').objects.count(), 19)
        spalten = {c.name for c in connection.introspection.get_table_description(connection.cursor(), 'objekte_objekt')}
        self.assertLessEqual({'bk_kostenquelle', 'bk_faelligkeit_tage', 'bk_leerstand_personen'}, spalten)
