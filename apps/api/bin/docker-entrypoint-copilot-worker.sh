#!/bin/bash
set -e

python manage.py wait_for_db
# Wait for migrations
python manage.py wait_for_migrations
# Consume only the copilot queue: a long model turn must never stall the
# ordinary background queue (email, webhooks, exports, …).
celery -A plane worker -Q copilot -l info