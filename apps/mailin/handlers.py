from apps.automation.jobs import handler


@handler("fetch_mail")
def fetch_mail():
    from . import imap, services

    if services.is_configured():
        imap.fetch()
