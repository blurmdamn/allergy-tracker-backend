#!/bin/sh
# При каждом старте контейнера: применить миграции и обновить справочники
# (оба шага идемпотентны), затем запустить сервер.
set -e

echo "Applying migrations..."
alembic upgrade head

echo "Seeding dictionaries..."
python scripts/seed_dicts.py
python scripts/seed_checkin_questions.py

exec "$@"
