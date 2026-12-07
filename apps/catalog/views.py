from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.access import permissions as perms
from apps.access import services
from apps.access.decorators import config_required

from .attributes import DataType
from .forms import AssetForm, AttributeFormSet, ChildTypeForm, ObjectTypeForm, allowed_child_types
from .models import Asset, ObjectType


@login_required
def asset_list(request):
    query = request.GET.get("q", "").strip()
    accessible, ancestors = services.visible_tree(request.user, perms.ASSET_VIEW)
    accessible = accessible.filter(is_active=True).select_related("object_type")
    can_create_root = services.has_global_perm(request.user, perms.ASSET_CREATE)

    if query:
        # Wyszukiwanie: płaska lista wyników, tylko obiekty dostępne.
        results = accessible.filter(Q(name__icontains=query) | Q(code__icontains=query))[:200]
        return render(request, "catalog/asset_list.html", {"query": query, "results": results})

    accessible_ids = set(accessible.values_list("pk", flat=True))
    nodes = sorted(
        list(accessible) + list(ancestors.exclude(pk__in=accessible_ids).select_related("object_type")),
        key=lambda a: a.path,
    )
    for node in nodes:
        node.can_open = node.pk in accessible_ids
    return render(
        request, "catalog/asset_list.html", {"query": query, "nodes": nodes, "can_create_root": can_create_root}
    )


def _display_value(definition, value):
    if value is None:
        return ""
    if definition.data_type == DataType.BOOLEAN:
        return "tak" if value else "nie"
    if definition.data_type in DataType.WITH_OPTIONS:
        labels = {str(o["value"]): o["label"] for o in definition.options}
        values = value if isinstance(value, list) else [value]
        return ", ".join(labels.get(str(v), str(v)) for v in values)
    if definition.data_type == DataType.ASSET:
        target = Asset.objects.filter(pk=value).first()
        return str(target) if target else value
    if definition.data_type == DataType.USER:
        from django.contrib.auth import get_user_model

        target = get_user_model().objects.filter(pk=value).first()
        return str(target) if target else value
    if definition.unit:
        return f"{value} {definition.unit}"
    return str(value)


def _get_asset(request, pk, code):
    asset = get_object_or_404(Asset.objects.select_related("object_type", "parent"), pk=pk)
    if not services.has_perm(request.user, code, asset):
        raise PermissionDenied
    return asset


@login_required
def asset_detail(request, pk):
    asset = _get_asset(request, pk, perms.ASSET_VIEW)
    user = request.user

    sections = {}
    for definition in asset.object_type.attribute_definitions.filter(is_active=True):
        value = asset.attributes.get(definition.code)
        sections.setdefault(definition.section or "Atrybuty", []).append(
            {"label": definition.label, "value": _display_value(definition, value), "help": definition.help_text}
        )

    breadcrumbs = [{"asset": a, "can_open": services.has_perm(user, perms.ASSET_VIEW, a)} for a in asset.ancestors()]
    children = services.assets_for(user, perms.ASSET_VIEW, asset.children.filter(is_active=True))

    from apps.activity.views import activity_context
    from apps.tickets.services import tickets_for

    tickets = tickets_for(user).filter(asset__path__startswith=asset.path).select_related("state", "asset")
    return render(
        request,
        "catalog/asset_detail.html",
        {
            "asset": asset,
            "sections": sections,
            "breadcrumbs": breadcrumbs,
            "children": children.select_related("object_type"),
            "can_edit": services.has_perm(user, perms.ASSET_EDIT, asset),
            "can_create_child": services.has_perm(user, perms.ASSET_CREATE, asset),
            "can_create_ticket": services.has_perm(user, perms.TICKET_CREATE, asset),
            "open_tickets": tickets.exclude(state__category="closed").order_by("-created_at")[:20],
            **activity_context(request, asset),
        },
    )


@login_required
def asset_create(request):
    parent = None
    if request.GET.get("parent"):
        parent = _get_asset(request, request.GET["parent"], perms.ASSET_CREATE)
    elif not services.has_global_perm(request.user, perms.ASSET_CREATE):
        raise PermissionDenied

    type_form = ChildTypeForm(request.GET or None, parent=parent)
    if "object_type" not in request.GET or not type_form.is_valid():
        if not allowed_child_types(parent).exists():
            messages.warning(request, "W tym miejscu nie można dodać żadnego typu obiektu.")
            return redirect(parent or "catalog:asset_list")
        return render(request, "catalog/asset_type_choice.html", {"form": type_form, "parent": parent})

    object_type = type_form.cleaned_data["object_type"]
    form = AssetForm(request.POST or None, user=request.user, object_type=object_type, parent=parent)
    if request.method == "POST" and form.is_valid():
        asset = form.save()
        messages.success(request, f"Dodano obiekt „{asset}”.")
        return redirect(asset)
    return render(
        request, "catalog/asset_form.html", {"form": form, "parent": parent, "object_type": object_type, "asset": None}
    )


@login_required
def asset_edit(request, pk):
    asset = _get_asset(request, pk, perms.ASSET_EDIT)
    form = AssetForm(request.POST or None, instance=asset, user=request.user, object_type=asset.object_type)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Zapisano zmiany.")
        return redirect(asset)
    return render(
        request,
        "catalog/asset_form.html",
        {"form": form, "parent": asset.parent, "object_type": asset.object_type, "asset": asset},
    )


# --- konfiguracja: typy obiektów ---------------------------------------------------------


@config_required
def type_list(request):
    types = ObjectType.objects.annotate(
        asset_count=Count("assets", distinct=True), attribute_count=Count("attribute_definitions", distinct=True)
    )
    return render(request, "catalog/type_list.html", {"types": types})


@config_required
def type_edit(request, pk=None):
    object_type = get_object_or_404(ObjectType, pk=pk) if pk else ObjectType()
    form = ObjectTypeForm(request.POST or None, instance=object_type)
    formset = AttributeFormSet(request.POST or None, instance=object_type, prefix="attrs")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        deleted_in_use = [
            f.instance.label
            for f in formset.deleted_forms
            if f.instance.pk
            and Asset.objects.filter(object_type=object_type, attributes__has_key=f.instance.code).exists()
        ]
        if deleted_in_use:
            messages.error(
                request,
                "Nie można usunąć atrybutów, które mają już wartości w obiektach: "
                + ", ".join(deleted_in_use)
                + ". Odznacz pole „aktywny”, aby je ukryć.",
            )
        else:
            with transaction.atomic():
                object_type = form.save()
                formset.instance = object_type
                formset.save()
            messages.success(request, f"Zapisano typ „{object_type}”.")
            return redirect("catalog:type_edit", pk=object_type.pk)
    return render(request, "catalog/type_form.html", {"form": form, "formset": formset, "object_type": object_type})


@config_required
def asset_import(request):
    from .importer import import_assets

    result = None
    if request.method == "POST" and request.FILES.get("plik"):
        upload = request.FILES["plik"]
        if upload.size > 10 * 1024 * 1024:
            messages.error(request, "Plik jest za duży (limit 10 MB).")
        else:
            result = import_assets(
                upload.read(), update=bool(request.POST.get("aktualizuj")), dry_run=bool(request.POST.get("sprawdz"))
            )
            if result.ok and not result.dry_run:
                messages.success(request, f"Zaimportowano: nowe {result.created}, zaktualizowane {result.updated}.")
    return render(request, "catalog/import.html", {"result": result, "types": ObjectType.objects.filter(is_active=True)})


# --- kody QR i etykiety --------------------------------------------------------------------


def qr_redirect(request, code):
    """Adres z etykiety QR: /q/<id obiektu bez myślników> → karta obiektu."""
    import uuid

    from django.contrib.auth.views import redirect_to_login
    from django.http import Http404

    try:
        pk = uuid.UUID(hex=code.strip("/"))
    except ValueError:
        raise Http404
    target = reverse("catalog:asset_detail", args=[pk])
    if not request.user.is_authenticated:
        return redirect_to_login(target)
    return redirect(target)


@login_required
def asset_qr(request, pk):
    from django.http import Http404, HttpResponse

    from . import qr

    asset = _get_asset(request, pk, perms.ASSET_VIEW)
    image = qr.svg(qr.asset_url(asset), scale=8)
    if image is None:
        raise Http404("Brak biblioteki segno.")
    response = HttpResponse(image, content_type="image/svg+xml")
    response["Content-Disposition"] = f'inline; filename="qr-{asset.code or asset.pk}.svg"'
    return response


@login_required
def asset_labels(request, pk):
    """Arkusz etykiet z kodami QR do wydruku: obiekt i (opcjonalnie) jego podobiekty."""
    from django.utils.safestring import mark_safe

    from . import qr

    asset = _get_asset(request, pk, perms.ASSET_VIEW)
    with_children = request.GET.get("podobiekty") == "1"
    assets = Asset.objects.subtree_of(asset) if with_children else Asset.objects.filter(pk=asset.pk)
    assets = services.assets_for(request.user, perms.ASSET_VIEW, assets.filter(is_active=True))
    assets = assets.select_related("object_type", "parent").order_by("path")[:500]
    labels = []
    for item in assets:
        url = qr.asset_url(item)
        image = qr.svg(url, scale=3)
        labels.append({"asset": item, "url": url, "svg": mark_safe(image) if image else None})  # noqa: S308 (SVG z segno)
    return render(
        request,
        "catalog/labels.html",
        {"asset": asset, "labels": labels, "with_children": with_children, "qr_available": qr.available()},
    )
