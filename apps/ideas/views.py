from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.activity.views import activity_context

from . import access
from .forms import DecisionForm, FilterForm, IdeaForm
from .models import Idea


@login_required
def idea_list(request):
    form = FilterForm(request.GET or {"status": "open", "sort": "support"})
    ideas = access.visible(request.user, Idea.objects.all()).select_related("author")
    ideas = ideas.annotate(support_count=Count("supporters", distinct=True))
    status, sort, q = "open", "support", ""
    if form.is_valid():
        status, sort, q = form.cleaned_data["status"], form.cleaned_data["sort"], form.cleaned_data["q"]
    if status == "open":
        ideas = ideas.filter(status__in=Idea.OPEN_STATUSES)
    elif status:
        ideas = ideas.filter(status=status)
    if q:
        ideas = ideas.filter(Q(title__icontains=q) | Q(description__icontains=q))
    order = ["-created_at"] if sort == "new" else ["-support_count", "-created_at"]
    supported = set(request.user.supported_ideas.values_list("pk", flat=True))
    return render(
        request,
        "ideas/idea_list.html",
        {"ideas": ideas.order_by(*order), "form": form, "supported": supported},
    )


@login_required
def idea_create(request):
    form = IdeaForm(request.POST or None)
    if form.is_valid():
        idea = form.save(commit=False)
        idea.author = request.user
        idea.save()
        idea.supporters.add(request.user)
        messages.success(request, "Dziękujemy! Propozycja została zapisana. Zespół ją przejrzy.")
        return redirect(idea)
    return render(request, "ideas/idea_form.html", {"form": form})


def _get(request, pk):
    idea = get_object_or_404(Idea.objects.select_related("author", "decided_by"), pk=pk)
    if not access.can_view(request.user, idea):
        raise PermissionDenied
    return idea


@login_required
def idea_detail(request, pk):
    idea = _get(request, pk)
    can_manage = access.can_manage(request.user)
    can_edit = access.can_edit(request.user, idea)
    edit_form = decision_form = None
    if can_edit:
        edit_form = IdeaForm(request.POST if "edit" in request.POST else None, instance=idea, prefix="edit")
    if can_manage:
        decision_form = DecisionForm(
            request.POST if "decide" in request.POST else None, instance=idea, prefix="decide"
        )
    if request.method == "POST":
        if "edit" in request.POST and edit_form is not None and edit_form.is_valid():
            edit_form.save()
            messages.success(request, "Zapisano zmiany.")
            return redirect(idea)
        if "decide" in request.POST and decision_form is not None and decision_form.is_valid():
            idea = decision_form.save(commit=False)
            idea.decided_by = request.user
            idea.decided_at = timezone.now()
            idea.save()
            messages.success(request, f"Zapisano decyzję: {idea.get_status_display()}.")
            return redirect(idea)
        if edit_form is None and decision_form is None:
            raise PermissionDenied
    context = {
        "idea": idea,
        "edit_form": edit_form,
        "decision_form": decision_form,
        "supported": idea.supporters.filter(pk=request.user.pk).exists(),
        "support_count": idea.supporters.count(),
        **activity_context(request, idea),
    }
    return render(request, "ideas/idea_detail.html", context)


@login_required
@require_POST
def idea_support(request, pk):
    idea = _get(request, pk)
    if idea.supporters.filter(pk=request.user.pk).exists():
        idea.supporters.remove(request.user)
    else:
        idea.supporters.add(request.user)
    if request.POST.get("next") == "list":
        return redirect("ideas:idea_list")
    return redirect(idea)
