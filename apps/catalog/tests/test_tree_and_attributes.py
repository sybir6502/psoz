from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.catalog.attributes import DataType
from apps.catalog.models import Asset, AttributeDefinition, ObjectType


class TreeTests(TestCase):
    def setUp(self):
        self.type = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        self.b1 = Asset.objects.create(object_type=self.type, name="Budynek 1")
        self.floor = Asset.objects.create(object_type=self.type, name="Piętro 1", parent=self.b1)
        self.room = Asset.objects.create(object_type=self.type, name="Pokój 101", parent=self.floor)
        self.b2 = Asset.objects.create(object_type=self.type, name="Budynek 2")

    def test_paths_and_depth(self):
        self.assertEqual(self.b1.depth, 0)
        self.assertEqual(self.room.depth, 2)
        self.assertTrue(self.room.path.startswith(self.floor.path))
        self.assertEqual(list(self.room.ancestors()), [self.b1, self.floor])
        self.assertEqual(set(self.b1.descendants()), {self.floor, self.room})

    def test_move_subtree_rewrites_paths(self):
        self.floor.parent = self.b2
        self.floor.save()
        self.room.refresh_from_db()
        self.assertTrue(self.room.path.startswith(self.b2.path))
        self.assertEqual(self.room.depth, 2)
        self.assertEqual(set(self.b2.descendants()), {self.floor, self.room})
        self.assertFalse(self.b1.descendants().exists())

    def test_move_to_root_changes_depth(self):
        self.floor.parent = None
        self.floor.save()
        self.room.refresh_from_db()
        self.assertEqual((self.floor.depth, self.room.depth), (0, 1))

    def test_cannot_move_into_own_subtree(self):
        self.b1.parent = self.room
        with self.assertRaises(ValidationError):
            self.b1.full_clean()
        with self.assertRaises(ValidationError):
            self.b1.save()

    def test_allowed_parent_types(self):
        device = ObjectType.objects.create(code="urzadzenie", name="Urządzenie")
        device.allowed_parent_types.add(self.type)
        orphan = Asset(object_type=device, name="Klimatyzator")
        with self.assertRaises(ValidationError):
            orphan.full_clean()
        orphan.parent = self.room
        orphan.full_clean()

    def test_code_unique_only_when_filled(self):
        Asset.objects.create(object_type=self.type, name="A")
        Asset.objects.create(object_type=self.type, name="B")  # dwa puste oznaczenia są dozwolone
        Asset.objects.create(object_type=self.type, name="C", code="INV-1")
        with self.assertRaises(ValidationError):
            Asset(object_type=self.type, name="D", code="INV-1").full_clean()


class AttributeTests(TestCase):
    def setUp(self):
        self.type = ObjectType.objects.create(code="klimatyzator", name="Klimatyzator")

        def define(code, data_type, **extra):
            return AttributeDefinition.objects.create(
                object_type=self.type, code=code, label=code, data_type=data_type, **extra
            )

        define("moc", DataType.DECIMAL, unit="kW", min_value=0, max_value=100)
        define("sztuk", DataType.INTEGER)
        define("przeglad", DataType.DATE, required=True)
        define("czynny", DataType.BOOLEAN)
        define(
            "stan",
            DataType.CHOICE,
            options=[{"value": "ok", "label": "Sprawny"}, {"value": "awaria", "label": "Awaria"}],
        )
        define(
            "funkcje",
            DataType.MULTICHOICE,
            options=[{"value": "chl", "label": "Chłodzenie"}, {"value": "grz", "label": "Grzanie"}],
        )

    def make(self, **attributes):
        asset = Asset(object_type=self.type, name="K-1", attributes=attributes)
        asset.full_clean()
        return asset

    def test_values_are_normalized(self):
        asset = self.make(
            moc="3,5", sztuk="2", przeglad="2026-05-01", czynny="tak", stan="ok", funkcje=["grz", "chl", "grz"]
        )
        self.assertEqual(
            asset.attributes,
            {
                "moc": "3.5",
                "sztuk": 2,
                "przeglad": "2026-05-01",
                "czynny": True,
                "stan": "ok",
                "funkcje": ["chl", "grz"],
            },
        )

    def test_required_attribute(self):
        with self.assertRaises(ValidationError) as ctx:
            self.make(moc="1")
        self.assertIn("przeglad", str(ctx.exception))

    def test_invalid_values(self):
        for attrs in (
            {"moc": "dużo"},
            {"moc": "150"},
            {"sztuk": "1.5"},
            {"przeglad": "1 maja"},
            {"czynny": "może"},
            {"stan": "inny"},
            {"funkcje": ["chl", "xxx"]},
        ):
            with self.subTest(attrs=attrs), self.assertRaises(ValidationError):
                self.make(**{"przeglad": "2026-01-01", **attrs})

    def test_empty_values_are_dropped_and_unknown_kept(self):
        asset = self.make(przeglad="2026-01-01", moc="", stary_atrybut="zachowaj")
        self.assertNotIn("moc", asset.attributes)
        self.assertEqual(asset.attributes["stary_atrybut"], "zachowaj")

    def test_choice_definition_requires_options(self):
        definition = AttributeDefinition(object_type=self.type, code="x", label="X", data_type=DataType.CHOICE)
        with self.assertRaises(ValidationError):
            definition.full_clean()

    def test_asset_reference(self):
        AttributeDefinition.objects.create(object_type=self.type, code="zasila", label="Zasila", data_type=DataType.ASSET)
        other = Asset.objects.create(object_type=self.type, name="Inny", attributes={"przeglad": "2026-01-01"})
        asset = self.make(przeglad="2026-01-01", zasila=str(other.pk))
        self.assertEqual(asset.attributes["zasila"], str(other.pk))
        with self.assertRaises(ValidationError):
            self.make(przeglad="2026-01-01", zasila="nie-uuid")
