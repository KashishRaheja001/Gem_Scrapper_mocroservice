import os
from celery import Celery

# Redis configuration from environment or default to localhost
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Initialize Celery app
app = Celery(
    "scraper_microservice",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["tasks"]
)

# Celery settings
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Kolkata",
    enable_utc=True,
    # Restart worker after 10 tasks to prevent memory leaks from Playwright/browsers
    worker_max_tasks_per_child=10, 
)
