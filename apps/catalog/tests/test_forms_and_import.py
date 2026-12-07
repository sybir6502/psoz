from django.test import TestCase
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import User
from apps.catalog.attributes import DataType
from apps.catalog.importer import import_assets
from apps.catalog.models import Asset, AttributeDefinition, ObjectType


class AssetFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site_type = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.device = ObjectType.objects.create(code="klimatyzator", name="Klimatyzator")
        cls.device.allowed_parent_types.add(cls.site_type)
        AttributeDefinition.objects.create(
            object_type=cls.device, code="moc", label="Moc", data_type=DataType.DECIMAL, unit="kW", max_value=50
        )
        AttributeDefinition.objects.create(
            object_type=cls.device, code="przeglad", label="Przegląd", data_type=DataType.DATE, required=True
        )
        AttributeDefinition.objects.create(
            object_type=cls.device,
            code="stan",
            label="Stan",
            data_type=DataType.CHOICE,
            options=[{"value": "ok", "label": "Sprawny"}, {"value": "awaria", "label": "Awaria"}],
        )
        cls.site = Asset.objects.create(object_type=cls.site_type, name="Biuro")
        cls.other_site = Asset.objects.create(object_type=cls.site_type, name="Magazyn")
        role = Role.objects.create(
            code="admin_obiektu", name="Admin obiektu", permissions=[perms.ASSET_CREATE, perms.ASSET_EDIT]
        )
        cls.user = User.objects.create_user("jan")
        RoleAssignment.objects.create(role=role, user=cls.user, scope=cls.site)

    def setUp(self):
        self.client.force_login(self.user)

    def create_url(self, parent, object_type=None):
        url = reverse("catalog:asset_create") + f"?parent={parent.pk}"
        return url + (f"&object_type={object_type.pk}" if object_type else "")

    def test_create_child_with_attributes(self):
        page = self.client.get(self.create_url(self.site))
        self.assertContains(page, "Klimatyzator")
        response = self.client.post(
            self.create_url(self.site, self.device),
            {"name": "KL-1", "code": "KL-1", "attr__moc": "3,5", "attr__przeglad": "2026-03-01", "attr__stan": "ok"},
        )
        asset = Asset.objects.get(code="KL-1")
        self.assertRedirects(response, asset.get_absolute_url())
        self.assertEqual(asset.parent, self.site)
        self.assertEqual(asset.attributes, {"moc": "3.5", "przeglad": "2026-03-01", "stan": "ok"})
        detail = self.client.get(asset.get_absolute_url()).content.decode()
        self.assertIn("3.5 kW", detail)
        self.assertIn("Sprawny", detail)

    def test_validation_errors_shown_on_fields(self):
        response = self.client.post(
            self.create_url(self.site, self.device), {"name": "KL-2", "attr__moc": "99", "attr__przeglad": ""}
        )
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertIn("attr__moc", form.errors)
        self.assertIn("attr__przeglad", form.errors)
        self.assertFalse(Asset.objects.filter(name="KL-2").exists())

    def test_cannot_create_outside_scope(self):
        self.assertEqual(self.client.get(self.create_url(self.other_site)).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalog:asset_create")).status_code, 403)  # najwyższy poziom

    def test_edit_preserves_unknown_attributes(self):
        asset = Asset.objects.create(
            object_type=self.device,
            name="KL-3",
            parent=self.site,
            attributes={"przeglad": "2026-01-01", "stary": "zostaje"},
        )
        response = self.client.post(
            reverse("catalog:asset_edit", args=[asset.pk]),
            {"name": "KL-3b", "code": "", "description": "", "is_active": "on", "attr__przeglad": "2026-02-02"},
        )
        self.assertEqual(response.status_code, 302)
        asset.refresh_from_db()
        self.assertEqual(asset.name, "KL-3b")
        self.assertEqual(asset.attributes, {"przeglad": "2026-02-02", "stary": "zostaje"})


class TypeEditorTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(self.admin)

    def formset_data(self, rows, initial=0):
        data = {
            "attrs-TOTAL_FORMS": str(len(rows)),
            "attrs-INITIAL_FORMS": str(initial),
            "attrs-MIN_NUM_FORMS": "0",
            "attrs-MAX_NUM_FORMS": "1000",
        }
        for i, row in enumerate(rows):
            for key, value in row.items():
                data[f"attrs-{i}-{key}"] = value
        return data

    def test_create_type_with_choice_attribute(self):
        data = {"name": "Gaśnica", "code": "gasnica", "order": 0, "is_active": "on"}
        data.update(
            self.formset_data(
                [
                    {
                        "label": "Rodzaj",
                        "code": "rodzaj",
                        "data_type": "choice",
                        "options": "proszkowa = Proszkowa\nCO2",
                        "order": 0,
                        "is_active": "on",
                    }
                ]
            )
        )
        response = self.client.post(reverse("catalog:type_create"), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["formset"].errors)
        definition = AttributeDefinition.objects.get(code="rodzaj")
        self.assertEqual(
            definition.options, [{"value": "proszkowa", "label": "Proszkowa"}, {"value": "CO2", "label": "CO2"}]
        )

    def test_cannot_delete_attribute_in_use(self):
        t = ObjectType.objects.create(code="pompa", name="Pompa")
        definition = AttributeDefinition.objects.create(object_type=t, code="moc", label="Moc", data_type="decimal")
        Asset.objects.create(object_type=t, name="P1", attributes={"moc": "1"})
        data = {"name": "Pompa", "order": 0, "is_active": "on"}
        data.update(
            self.formset_data(
                [{"id": definition.pk, "label": "Moc", "data_type": "decimal", "order": 0, "is_active": "on", "DELETE": "on"}],
                initial=1,
            )
        )
        self.client.post(reverse("catalog:type_edit", args=[t.pk]), data)
        self.assertTrue(AttributeDefinition.objects.filter(pk=definition.pk).exists())

    def test_requires_config_permission(self):
        self.client.force_login(User.objects.create_user("zwykly"))
        self.assertEqual(self.client.get(reverse("catalog:type_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalog:import")).status_code, 403)


class ImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.device = ObjectType.objects.create(code="klimatyzator", name="Klimatyzator")
        AttributeDefinition.objects.create(object_type=cls.device, code="moc", label="Moc", data_type="decimal")
        AttributeDefinition.objects.create(
            object_type=cls.device,
            code="funkcje",
            label="Funkcje",
            data_type="multichoice",
            options=[{"value": "chl", "label": "Chłodzenie"}, {"value": "grz", "label": "Grzanie"}],
        )

    CSV = (
        "typ;nazwa;oznaczenie;nadrzedny;moc;funkcje\n"
        "lokalizacja;Biuro;B1;;;\n"
        "klimatyzator;Klima 1;K1;B1;3,5;chl|grz\n"
    )

    def test_dry_run_writes_nothing(self):
        result = import_assets(self.CSV.encode("utf-8"), dry_run=True)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.created, 2)
        self.assertFalse(Asset.objects.exists())

    def test_import_builds_tree(self):
        result = import_assets(self.CSV.encode("cp1250"))
        self.assertTrue(result.ok, result.errors)
        klima = Asset.objects.get(code="K1")
        self.assertEqual(klima.parent.code, "B1")
        self.assertEqual(klima.attributes, {"moc": "3.5", "funkcje": ["chl", "grz"]})

    def test_any_error_rolls_back_everything(self):
        csv_data = self.CSV + "klimatyzator;Klima 2;K2;NIEMA;abc;\n"
        result = import_assets(csv_data)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0][0], 4)
        self.assertFalse(Asset.objects.exists())

    def test_update_mode(self):
        import_assets(self.CSV)
        result = import_assets("typ,nazwa,oznaczenie,moc\nklimatyzator,Klima 1 nowa,K1,7\n")
        self.assertFalse(result.ok)  # bez trybu aktualizacji duplikat oznaczenia to błąd
        result = import_assets("typ,nazwa,oznaczenie,nadrzedny,moc\nklimatyzator,Klima 1 nowa,K1,B1,7\n", update=True)
        self.assertTrue(result.ok, result.errors)
        klima = Asset.objects.get(code="K1")
        self.assertEqual((klima.name, klima.attributes["moc"], klima.attributes["funkcje"]), ("Klima 1 nowa", "7", ["chl", "grz"]))

    def test_unknown_column(self):
        result = import_assets("typ;nazwa;kolor\nlokalizacja;X;czerwony\n")
        self.assertFalse(result.ok)
        self.assertIn("kolor", result.errors[0][1])
