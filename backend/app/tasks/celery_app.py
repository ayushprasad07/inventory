"""Celery application and Beat schedule (Spec Phase I)."""
from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "inventory_tasks",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.tasks.jobs"],
)

celery_app.conf.update(
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "nightly-inventory-sync": {
            "task": "app.tasks.jobs.nightly_inventory_sync",
            "schedule": crontab(hour=2, minute=0),
        },
        "generate-daily-forecasts": {
            "task": "app.tasks.jobs.generate_daily_forecasts",
            "schedule": crontab(hour=2, minute=30),
        },
        "check-low-stock": {
            "task": "app.tasks.jobs.check_low_stock",
            "schedule": crontab(minute="*/30"),
        },
        "evaluate-forecast-accuracy": {
            "task": "app.tasks.jobs.evaluate_forecast_accuracy",
            "schedule": crontab(hour=3, minute=0),
        },
        "retrain-check": {
            "task": "app.tasks.jobs.retrain_check",
            "schedule": crontab(hour=4, minute=0, day_of_week="sun"),
        },
    },
)
