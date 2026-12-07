from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, render

from apps.access import permissions as perms
from apps.access import services

from .attributes import DataType


@login_required
def asset_list(request):
    query = request.GET.get("q", "").strip()
    accessible, ancestors = services.visible_tree(request.user, perms.ASSET_VIEW)
    accessible = accessible.filter(is_active=True).select_related("object_type")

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
    return render(request, "catalog/asset_list.html", {"query": query, "nodes": nodes})


def _display_value(definition, value):
    if value is None:
        return ""
    if definition.data_type == DataType.BOOLEAN:
        return "tak" if value else "nie"
    if definition.data_type in DataType.WITH_OPTIONS:
        labels = {str(o["value"]): o["label"] for o in definition.options}
        values = value if isinstance(value, list) else [value]
        return ", ".join(labels.get(str(v), str(v)) for v in values)
    if definition.unit:
        return f"{value} {definition.unit}"
    return str(value)


@login_required
def asset_detail(request, pk):
    from .models import Asset

    asset = get_object_or_404(Asset.objects.select_related("object_type", "parent"), pk=pk)
    if not services.has_perm(request.user, perms.ASSET_VIEW, asset):
        raise PermissionDenied

    sections = {}
    for definition in asset.object_type.attribute_definitions.filter(is_active=True):
        value = asset.attributes.get(definition.code)
        sections.setdefault(definition.section or "Atrybuty", []).append(
            {"label": definition.label, "value": _display_value(definition, value), "help": definition.help_text}
        )

    breadcrumbs = [
        {"asset": a, "can_open": services.has_perm(request.user, perms.ASSET_VIEW, a)} for a in asset.ancestors()
    ]
    children = services.assets_for(request.user, perms.ASSET_VIEW, asset.children.filter(is_active=True))
    return render(
        request,
        "catalog/asset_detail.html",
        {
            "asset": asset,
            "sections": sections,
            "breadcrumbs": breadcrumbs,
            "children": children.select_related("object_type"),
            "can_edit": services.has_perm(request.user, perms.ASSET_EDIT, asset),
        },
    )
