#!/usr/bin/env bash
set -e
DATABASE_URL="${DATABASE_URL_UNPOOLED:-$DATABASE_URL}" python manage.py migrate --noinput
python manage.py seed_learn
python manage.py populate_categories
python manage.py populate_filters
python manage.py seed_official_papers
python create_admin.py
exec gunicorn core.wsgi:application --bind 0.0.0.0:$PORT
