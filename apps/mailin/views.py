from django.shortcuts import render

from apps.access.decorators import config_required

from . import services
from .models import InboundMessage


@config_required
def inbox_log(request):
    result = request.GET.get("wynik", "")
    messages = InboundMessage.objects.select_related("ticket", "user")
    if result in InboundMessage.Result.values:
        messages = messages.filter(result=result)
    return render(
        request,
        "mailin/log.html",
        {
            "messages_log": messages[:200],
            "result": result,
            "results": InboundMessage.Result.choices,
            "configured": services.is_configured(),
            "section": "mail",
        },
    )
