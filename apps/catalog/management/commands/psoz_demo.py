from django.core.management.base import BaseCommand, CommandError

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, User
from apps.catalog.attributes import DataType
from apps.catalog.models import Asset, AttributeDefinition, ObjectType


class Command(BaseCommand):
    help = "Tworzy przykładowe dane do pokazu (tylko na pustej bazie, nie używaj na produkcji)."

    def handle(self, *args, **options):
        if Asset.objects.exists():
            raise CommandError("W bazie są już obiekty, nie dodaję danych przykładowych.")

        site = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja", order=1)
        building = ObjectType.objects.create(code="budynek", name="Budynek", order=2)
        room = ObjectType.objects.create(code="pomieszczenie", name="Pomieszczenie", order=3)
        ac = ObjectType.objects.create(code="klimatyzator", name="Klimatyzator", order=4)
        building.allowed_parent_types.add(site)
        room.allowed_parent_types.add(building)
        ac.allowed_parent_types.add(room, building)

        AttributeDefinition.objects.create(object_type=building, code="adres", label="Adres", data_type=DataType.TEXT)
        AttributeDefinition.objects.create(
            object_type=building, code="powierzchnia", label="Powierzchnia", data_type=DataType.DECIMAL, unit="m²"
        )
        for order, (code, label, data_type, extra) in enumerate(
            [
                ("producent", "Producent", DataType.TEXT, {"section": "Dane techniczne"}),
                ("moc", "Moc chłodnicza", DataType.DECIMAL, {"unit": "kW", "section": "Dane techniczne"}),
                ("ostatni_przeglad", "Ostatni przegląd", DataType.DATE, {"section": "Serwis", "required": True}),
                ("okres_przegladu", "Okres przeglądu", DataType.INTEGER, {"unit": "dni", "section": "Serwis"}),
                (
                    "stan",
                    "Stan",
                    DataType.CHOICE,
                    {
                        "section": "Serwis",
                        "options": [
                            {"value": "sprawny", "label": "Sprawny"},
                            {"value": "awaria", "label": "Awaria"},
                            {"value": "wylaczony", "label": "Wyłączony"},
                        ],
                    },
                ),
            ]
        ):
            AttributeDefinition.objects.create(
                object_type=ac, code=code, label=label, data_type=data_type, order=order, **extra
            )

        def create(object_type, name, parent=None, **kwargs):
            asset = Asset(object_type=object_type, name=name, parent=parent, **kwargs)
            asset.full_clean()
            asset.save()
            return asset

        warszawa = create(site, "Warszawa")
        hq = create(building, "Biurowiec A", warszawa, code="WA-A", attributes={"adres": "ul. Prosta 1", "powierzchnia": "2500"})
        server_room = create(room, "Serwerownia", hq, code="WA-A-S01")
        create(room, "Sala konferencyjna", hq, code="WA-A-101")
        create(
            ac,
            "Klimatyzator serwerowni 1",
            server_room,
            code="KL-0001",
            attributes={"producent": "Daikin", "moc": "7.1", "ostatni_przeglad": "2026-06-15", "okres_przegladu": 180, "stan": "sprawny"},
        )
        krakow = create(site, "Kraków")
        create(building, "Magazyn K1", krakow, code="KR-1", attributes={"adres": "ul. Długa 5"})

        viewer = Role.objects.create(code="podglad", name="Podgląd", permissions=[perms.ASSET_VIEW])
        technician = Role.objects.create(
            code="technik",
            name="Technik",
            permissions=[
                perms.ASSET_EDIT, perms.TICKET_CREATE, perms.TICKET_HANDLE, perms.INTERNAL_VIEW, perms.DOCUMENTS_LINK
            ],
        )
        Role.objects.create(
            code="serwis",
            name="Serwis zewnętrzny",
            permissions=[perms.ASSET_VIEW, perms.TICKET_HANDLE],
        )

        company = Company.objects.create(name="Klima-Serwis Sp. z o.o.")
        tech = User.objects.create_user("technik", password="demo-technik-123", first_name="Tomasz", last_name="Technik")
        guest = User.objects.create_user("serwis", password="demo-serwis-123", company=company, first_name="Sebastian", last_name="Serwisant")
        RoleAssignment.objects.create(role=technician, user=tech, scope=warszawa)
        RoleAssignment.objects.create(role=viewer, user=guest, scope=server_room)

        manager_role = Role.objects.create(
            code="kierownik",
            name="Kierownik utrzymania",
            permissions=[
                perms.ASSET_EDIT,
                perms.ASSET_CREATE,
                perms.TICKET_CREATE,
                perms.TICKET_HANDLE,
                perms.TICKET_APPROVE,
                perms.INTERNAL_VIEW,
                perms.DOCUMENTS_LINK,
                perms.CONFIG_MANAGE,
            ],
        )
        manager = User.objects.create_user(
            "kierownik", password="demo-kierownik-123", first_name="Krystyna", last_name="Kierownik"
        )
        RoleAssignment.objects.create(role=manager_role, user=manager, scope=None)

        from apps.tickets import services as tickets
        from apps.tickets.models import TicketType

        workflow = tickets.create_workflow("awarie", "Obsługa awarii")
        tickets.publish_workflow(workflow)
        failure = TicketType.objects.create(code="awaria", name="Awaria", workflow_code="awarie")
        TicketType.objects.create(code="przeglad", name="Przegląd okresowy", workflow_code="awarie")
        self._demo_rules(ac)
        tickets.create_ticket(
            tech,
            ticket_type=failure,
            asset=Asset.objects.get(code="KL-0001"),
            title="Klimatyzator głośno pracuje",
            description="Od rana słychać stukanie przy starcie sprężarki.",
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Dane przykładowe utworzone. Konta: kierownik / demo-kierownik-123 (wszystko + konfiguracja), "
                "technik / demo-technik-123 (Warszawa), serwis / demo-serwis-123 (tylko serwerownia)."
            )
        )

    def _demo_rules(self, ac_type):
        import datetime

        from django.utils import timezone

        from apps.automation.engine import next_run
        from apps.automation.models import Rule, default_calendar

        default_calendar()
        overdue = Rule.objects.create(
            name="Przegląd klimatyzatora po terminie",
            trigger=Rule.Trigger.SCHEDULE,
            target=Rule.Target.ASSET,
            frequency=Rule.Frequency.DAILY,
            at_time=datetime.time(6, 0),
            condition_rows=[
                {
                    "field": "asset.attributes.ostatni_przeglad",
                    "op": "days_since_ge",
                    "value": "@asset.attributes.okres_przegladu",
                }
            ],
            condition={
                ">=": [
                    {"days_since": [{"var": "asset.attributes.ostatni_przeglad"}]},
                    {"var": "asset.attributes.okres_przegladu"},
                ]
            },
            actions=[
                {
                    "type": "create_ticket",
                    "ticket_type": "przeglad",
                    "title": "Przegląd: {{ asset.name }}",
                    "description": "Ostatni przegląd: {{ asset.attributes.ostatni_przeglad }}.",
                    "skip_if_open": True,
                }
            ],
        )
        overdue.object_types.add(ac_type)
        overdue.next_run_at = next_run(overdue, timezone.now())
        overdue.save()
        Rule.objects.create(
            name="Eskalacja: nowe zgłoszenie bez reakcji przez 4 godziny robocze",
            trigger=Rule.Trigger.TIMER,
            target=Rule.Target.TICKET,
            timer_basis=Rule.TimerBasis.STATE,
            timer_minutes=240,
            business_time=True,
            condition_rows=[{"field": "ticket.state_category", "op": "eq", "value": "new"}],
            condition={"==": [{"var": "ticket.state_category"}, "new"]},
            actions=[
                {
                    "type": "notify",
                    "recipients": "rola:kierownik",
                    "subject": "Eskalacja: {{ ticket.number }} {{ ticket.title }}",
                    "message": "Zgłoszenie czeka bez reakcji od {{ ticket.hours_in_state }} h.",
                },
                {"type": "set_priority", "priority": 3},
            ],
        )
