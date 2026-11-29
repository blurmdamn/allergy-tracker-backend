# allergy-tracker-backend

Памятка разработчика (где что лежит, настройки, выкладка, что делать при сбоях): [docs/DEVELOPER.md](docs/DEVELOPER.md).

FastAPI + PostgreSQL бэкенд для дневника аллергических симптомов:
ежедневный чекап, курсы лекарств, АСИТ, отчёты и напоминания в Telegram.

## Запуск через Docker (проще всего)

Docker запускает сервер и базу данных в изолированных «контейнерах»:
не нужно ставить Python, PostgreSQL и зависимости вручную.

1. Установите [Docker Desktop](https://www.docker.com/products/docker-desktop/) и запустите его
   (иконка кита в строке меню должна перестать мигать).
2. Создайте файл настроек и при желании впишите в него `SECRET_KEY`, токен Telegram-бота и т.п.:
   ```bash
   cp .env.example .env
   ```
3. В папке проекта выполните:
   ```bash
   docker compose up --build
   ```
   Первый запуск займёт пару минут. Миграции и справочники применяются автоматически.
4. Откройте http://localhost:8000/docs — это документация API, там же можно отправлять запросы.

Остановить — `Ctrl+C` в терминале (или `docker compose down`).
Данные базы сохраняются между запусками. Удалить их полностью — `docker compose down -v`.
После изменения кода снова запустите `docker compose up --build`.

## Запуск без Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # заполнить DATABASE_URL и SECRET_KEY
alembic upgrade head
python scripts/seed_dicts.py
python scripts/seed_checkin_questions.py
uvicorn main:app --reload
```

Создать администратора: `python scripts/create_admin.py admin@example.com` (пароль спросит в терминале).

## Напоминания

Фоновый процесс раз в минуту отправляет в Telegram наступившие напоминания
(нужно `TELEGRAM_ENABLED=true` и токен бота).

- Время напоминаний — **местное время пользователя**. Часовой пояс хранится
  в `users.timezone` (по умолчанию `Asia/Almaty`), меняется через `PUT /me/profile`
  полем `timezone`.
- `type: "medication"` — напоминание о лекарстве, требует `patient_medication_id`
  (курс из `/me/medications`). В Telegram под ним кнопка «✅ Принял(а)»: она записывает
  приём в журнал курса. Если курс неактивен или закончился, напоминание не отправляется.
- `type: "daily_checkin"` не отправляется, если дневник за сегодня уже заполнен.
- Кнопка «⏰ Через 1 час» откладывает любое напоминание, не сбивая его расписание.
- `repeat_type`: `none | daily | weekly | monthly`, `active_months` — сезон (номера месяцев).

## Почта (сброс пароля)

`EMAIL_PROVIDER=console` — письма печатаются в терминал бэкенда (удобно при разработке).
`EMAIL_PROVIDER=smtp` — настоящая отправка через любой почтовый сервис. Для Gmail:

```
EMAIL_PROVIDER=smtp
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=your.address@gmail.com
SMTP_PASSWORD=пароль приложения (16 букв)
EMAIL_FROM=Allergy Tracker <your.address@gmail.com>
```

Пароль приложения создаётся на https://myaccount.google.com/apppasswords
(нужна включённая двухэтапная аутентификация). Проверить настройки:
`python scripts/send_test_email.py you@example.com`.

## Вход и регистрация

- Email + пароль: `POST /auth/register` сразу возвращает токены.
- **Telegram** (`POST /auth/telegram`, данные Telegram Login Widget): новый аккаунт создаётся
  с уже привязанным ботом. Нужны `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` и домен сайта,
  указанный боту в @BotFather командой `/setdomain`.
- **Google** (`POST /auth/google`, ID token из Google Identity Services): нужен `GOOGLE_CLIENT_ID`
  (Google Cloud Console → APIs & Services → Credentials → OAuth client ID, тип «Web application»,
  в «Authorized JavaScript origins» — адрес фронтенда). Аккаунт с тем же подтверждённым email
  связывается с Google.
- `GET /auth/providers` — какие кнопки входа показывать.
- `POST /me/onboarding/complete` — отметка о пройденном онбординге (`onboarding_completed` в `/auth/me`).

## Push-уведомления (PWA)

Для пользователей без Telegram. Ключи генерируются один раз:

```bash
python scripts/generate_vapid_keys.py >> .env
```

Фронтенд берёт публичный ключ из `GET /push/config`, подписывает устройство через
`POST /me/push-subscriptions`. Напоминания уходят во все каналы пользователя (Telegram и
все устройства). Кнопки «Принял(а)» и «Через 1 час» в уведомлении вызывают
`POST /push/action` с подписанным токеном из уведомления. Push работает только на HTTPS
(и на `localhost`); на iPhone — после «На экран Домой» (iOS 16.4+).

## Аккаунт и настройки

- `POST /auth/change-password` — смена пароля; возвращает новые токены, старые refresh-токены
  (другие устройства) перестают работать. То же после сброса пароля по почте.
- `GET/PUT /me/notification-settings` — пауза всех напоминаний (`notifications_enabled`),
  язык бота (`language`: `ru` | `en` | `kk`), время ежедневного напоминания о дневнике
  (`checkin_reminder_time`, `null` — выключить).
- `GET /me/export` — все свои данные одним JSON-файлом.
- `POST /me/delete` с `{"password": "..."}` — безвозвратное удаление аккаунта и всех данных.
- `DELETE` для курсов лекарств, планов и событий АСИТ, дневников за день.
- `POST /me/medications/{id}/reminders` — напоминания о приёме по схеме курса
  (2 раза в день → 09:00 и 21:00) или на указанное время; при создании курса можно сразу
  передать `reminder_times`.
- После привязки Telegram автоматически включается напоминание о дневнике в 21:00.
- Команды бота: `/help`, `/language`.

Вход, регистрация и сброс пароля ограничены по частоте (после 5 неверных паролей аккаунт
блокируется на 15 минут). Счётчики хранятся в памяти процесса — при нескольких
экземплярах приложения их нужно переносить в Redis.

## Выкладка: Railway (бэкенд + база) и Vercel (сайт)

Бэкенд работает круглосуточно (напоминания уходят раз в минуту), поэтому он на Railway,
а статический сайт — на бесплатном Vercel. После настройки каждое слияние в `master`
выкладывается автоматически.

### 1. Railway: база и бэкенд
1. Зарегистрируйтесь на https://railway.com через GitHub, оформите тариф Hobby.
2. **New Project → Deploy from GitHub repo →** `allergy-tracker-backend`.
   Railway найдёт `Dockerfile` и `railway.json` сам.
3. В проекте: **+ Create → Database → PostgreSQL**.
4. Откройте сервис бэкенда → **Variables** и добавьте:
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (ссылка на базу, Railway подставит адрес сам);
   - всё остальное из своего `.env`, кроме `DATABASE_URL`: `SECRET_KEY`, `EMAIL_*`, `SMTP_*`,
     `TELEGRAM_*`, `VAPID_*`, `GOOGLE_CLIENT_ID` (удобно через **Raw Editor** — вставить
     содержимое `.env` целиком, затем поправить `DATABASE_URL`);
   - `FRONTEND_BASE_URL` и `BACKEND_CORS_ORIGINS` — пока пропустите, заполните на шаге 3.
5. **Settings → Networking → Generate Domain** — получится адрес вида
   `https://allergy-tracker-backend-production.up.railway.app`.
   Проверка: `<адрес>/api/v1/health` должен ответить `{"status":"ok"}`.

Миграции и справочники применяются сами при каждом запуске.
Важно: бот Telegram опрашивает обновления сам, поэтому, пока бэкенд запущен на Railway,
**не запускайте локальный бэкенд с тем же `TELEGRAM_BOT_TOKEN`** (или поставьте у себя
`TELEGRAM_ENABLED=false`), иначе два сервера будут мешать друг другу.

### 2. Vercel: сайт
1. Зарегистрируйтесь на https://vercel.com через GitHub.
2. **Add New → Project →** `allergy-tracker-frontend`. Настройки сборки подхватятся из `vercel.json`.
3. **Environment Variables:** `VITE_API_BASE_URL` = `https://<адрес бэкенда>/api/v1`.
4. **Deploy** — получится адрес вида `https://allergy-tracker-frontend.vercel.app`.

### 3. Связать бэкенд и сайт
В Railway → Variables бэкенда:
- `FRONTEND_BASE_URL` = `https://allergy-tracker-frontend.vercel.app` (ссылки в письмах и в боте);
- `BACKEND_CORS_ORIGINS` = `https://allergy-tracker-frontend.vercel.app` (можно несколько через запятую).

Railway перезапустит бэкенд сам. Откройте сайт, зарегистрируйтесь — готово.

### 4. Telegram и Google
- Telegram-вход: @BotFather → `/setdomain` → выбрать бота → `allergy-tracker-frontend.vercel.app`.
- Google-вход: в Google Cloud Console в OAuth Client ID добавьте адрес сайта в
  «Authorized JavaScript origins», а Client ID — в `GOOGLE_CLIENT_ID` на Railway.

### Перенос старых данных (необязательно)
```bash
pg_dump --data-only --exclude-table=alembic_version "postgresql://user:pass@localhost/tracker" > data.sql
psql "<DATABASE_PUBLIC_URL из Railway>" -f data.sql
```

## Тесты

Unit-тесты работают без БД. Для интеграционных нужна отдельная PostgreSQL-база
с применёнными миграциями и справочниками:

```bash
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/allergy_test
DATABASE_URL=$TEST_DATABASE_URL alembic upgrade head
DATABASE_URL=$TEST_DATABASE_URL python scripts/seed_dicts.py
DATABASE_URL=$TEST_DATABASE_URL python scripts/seed_checkin_questions.py
pytest
```

На GitHub тесты запускаются автоматически на каждый push в `master` и на каждый PR
(`.github/workflows/tests.yml`).
