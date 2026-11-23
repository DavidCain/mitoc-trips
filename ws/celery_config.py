import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ws.settings")

try:
    _broker_url = os.environ["CELERY_BROKER_URL"]
except KeyError:
    if os.environ.get("WS_DJANGO_LOCAL"):
        _broker_url = "sqs://"
    else:
        raise


app = Celery(
    "ws",
    broker="sqs://",
    broker_transport_options={
        "region": "us-east-1",
        "is_secure": True,  # Required if AWS has server-side encryption
        "predefined_queues": {"celery": {"url": _broker_url}},
    },
)
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "purge-old-medical-data": {
        "task": "ws.tasks.purge_old_medical_data",
        "schedule": crontab(minute=0, hour=2, day_of_week=2),
    },
    "send-trip-summaries-email": {
        "task": "ws.tasks.send_trip_summaries_email",
        # Tuesdays around noon (ignore DST)
        "schedule": crontab(minute=0, hour=17, day_of_week=2),
    },
    "remind-participants-to-renew": {
        "task": "ws.tasks.remind_participants_to_renew",
        # Every day at 5pm EST (ignore DST)
        "schedule": crontab(minute=0, hour=22),
    },
    "send-sole-itineraries": {
        "task": "ws.tasks.send_sole_itineraries",
        "schedule": crontab(minute=0, hour=4),
    },
    "run-ws-lottery": {
        "task": "ws.tasks.run_ws_lottery",
        "schedule": crontab(minute=0, hour=14, month_of_year=[1, 2], day_of_week=3),
    },
    "email-all-activity-chairs-about-unapproved-trips": {
        "task": "ws.tasks.email_all_activity_chairs_about_unapproved_trips",
        # 10 am and 7 pm daily
        "schedule": crontab(hour="14,23", minute="59"),
    },
}
