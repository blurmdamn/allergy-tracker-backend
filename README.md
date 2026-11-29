# allergy-tracker-backend

FastAPI + PostgreSQL бэкенд для дневника аллергических симптомов и АСИТ.

## Запуск

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # заполнить DATABASE_URL и SECRET_KEY
alembic upgrade head
PYTHONPATH=. python scripts/seed_dicts.py
PYTHONPATH=. python scripts/seed_checkin_questions.py
uvicorn main:app --reload
```

Документация API: http://localhost:8000/docs

## Тесты

Unit-тесты работают без БД. Интеграционные нужны отдельная PostgreSQL-база
с применёнными миграциями и справочниками:

```bash
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/allergy_test
DATABASE_URL=$TEST_DATABASE_URL alembic upgrade head
DATABASE_URL=$TEST_DATABASE_URL PYTHONPATH=. python scripts/seed_dicts.py
DATABASE_URL=$TEST_DATABASE_URL PYTHONPATH=. python scripts/seed_checkin_questions.py
pytest
```
