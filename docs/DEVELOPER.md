# Памятка разработчика Allergy Tracker

Всё, о чём легко забыть. **Секретов здесь нет** — только где они лежат.
Сами пароли и ключи храните в менеджере паролей (Связка ключей, 1Password, Bitwarden),
в Git они не попадают (`.env` в `.gitignore`).

---

## 1. Где что находится

| Что | Где |
|---|---|
| Бэкенд (FastAPI, Python) | GitHub `blurmdamn/allergy-tracker-backend` → Railway |
| Сайт (React, Vite) | GitHub `blurmdamn/allergy-tracker-frontend` → Vercel |
| Сайт в интернете | https://allergy-tracker-frontend.vercel.app |
| API в интернете | https://allergy-tracker-backend-production.up.railway.app/api/v1 |
| Проверка API | `…/api/v1/health` → `{"status":"ok"}` |
| Документация API | `…/docs` (Swagger) |
| База данных | PostgreSQL на Railway (сервис **Postgres** в том же проекте) |
| Telegram-бот | @allergytracker_bot, настройки — @BotFather |
| Почта | Gmail allergy.tracker.dev@gmail.com, SMTP с паролем приложения |
| Вход через Google | Google Cloud Console → проект «Allergy Tracker» → Google Auth Platform |

**Выкладка автоматическая:** слили PR в `master` → Railway и Vercel сами пересобирают
и выкладывают новую версию (1–3 минуты). Миграции базы применяются при старте бэкенда сами.

---

## 2. Секреты и настройки: где задаются

Список переменных бэкенда — в `.env.example`. Локально — файл `.env` в папке бэкенда,
на сервере — Railway → сервис бэкенда → **Variables**.

| Переменная | Откуда берётся | Если сменить |
|---|---|---|
| `SECRET_KEY` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` | все пользователи выйдут из аккаунтов |
| `DATABASE_URL` | Railway: `${{Postgres.DATABASE_URL}}`; локально — своя база | — |
| `SMTP_*`, `EMAIL_FROM` | Google-аккаунт → Безопасность → Пароли приложений | — |
| `TELEGRAM_BOT_TOKEN` | @BotFather → `/revoke` (новый) или `/token` | вставить в Railway и локальный `.env` |
| `TELEGRAM_BOT_USERNAME` | имя бота без `@` | — |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | `python scripts/generate_vapid_keys.py` (один раз!) | всем придётся заново включить push |
| `GOOGLE_CLIENT_ID` | Google Cloud → Clients | — |
| `FRONTEND_BASE_URL` | адрес сайта (ссылки в письмах и в боте) | — |
| `BACKEND_CORS_ORIGINS` | адреса сайта через запятую | без него сайт не достучится до API |

Сайт (Vercel → Settings → Environment Variables): только `VITE_API_BASE_URL`
(адрес API). После изменения — **Deployments → … → Redeploy**.

**Если секрет утёк** (попал в чат, скриншот, GitHub): сразу перевыпустить
(для бота — `/revoke`, для Gmail — удалить пароль приложения и создать новый),
обновить в Railway и в локальном `.env`.

---

## 3. Запуск на компьютере

Бэкенд (папка `allergy-tracker-backend`):
```bash
source venv/bin/activate          # в начале строки должно появиться (venv)
pip install -r requirements.txt   # после git pull, если менялись зависимости
alembic upgrade head              # после git pull, если были миграции
uvicorn main:app --reload
```

Сайт (папка `allergy-tracker-frontend`):
```bash
npm install                       # после git pull, если менялся package.json
npm run dev                       # http://localhost:5173
```

⚠️ **Пока бэкенд работает на Railway, локально ставьте `TELEGRAM_ENABLED=false`** —
иначе два сервера будут перехватывать сообщения бота друг у друга.

На `localhost` не работают: вход через Telegram (кнопка скрыта — Telegram пускает только
с домена из `/setdomain`). Вход через Google работает, если `http://localhost:5173`
есть в Authorized JavaScript origins.

---

## 4. Как вносить изменения

1. Новая ветка или ветка Claude → правки → PR в `master`.
2. На GitHub у бэкенда автоматически запускаются тесты и сборка Docker (CI) — должно быть зелёным.
3. Слить PR → Railway/Vercel выложат сами.
4. Локально: `git checkout master && git pull`.

Если `git pull` ругается на `package-lock.json`: `git restore package-lock.json`, потом `git pull`.

Тесты бэкенда локально — см. раздел «Тесты» в `README.md`.

---

## 5. Доступ к базе данных на сервере

> Это настоящие данные пользователей. Перед ручными правками — резервная копия
> (Railway → Postgres → **Backups** или `pg_dump`, см. ниже).
> Структуру таблиц меняйте **только миграциями** (`alembic`), не руками.

Важно: база на сервере — отдельная. Аккаунты и записи с компьютера туда не попадают
(и наоборот), пока их не перенести вручную.

**В браузере (проще всего):** Railway → карточка **Postgres** → вкладка **Database**
(или **Data**): таблицы, просмотр и правка строк, SQL-запросы, например:
```sql
SELECT id, email, created_at FROM users ORDER BY id DESC;
```

**Программой на компьютере** (TablePlus, Postico, DBeaver, pgAdmin):
Railway → **Postgres** → **Connect** (или **Variables**) → скопировать
**`DATABASE_PUBLIC_URL`** (`postgresql://postgres:…@….proxy.rlwy.net:PORT/railway`) →
в программе **New connection → PostgreSQL** → вставить адрес.
`DATABASE_URL` (внутренний) снаружи не работает. В адресе есть пароль — храните как секрет.

**Командной строкой:**
```bash
psql "<DATABASE_PUBLIC_URL>"
pg_dump "<DATABASE_PUBLIC_URL>" > backup-$(date +%F).sql     # резервная копия
psql "<DATABASE_PUBLIC_URL>" -f backup-YYYY-MM-DD.sql          # восстановление в пустую базу
```

**Перенести данные с компьютера на сервер** (если нужно; на сервере должна быть
та же версия миграций — она применяется сама при запуске):
```bash
pg_dump --data-only --exclude-table=alembic_version "postgresql://user:pass@localhost/tracker" > data.sql
psql "<DATABASE_PUBLIC_URL>" -f data.sql
```
Если на сервере уже есть пользователи с теми же id/email, будут конфликты —
переносить лучше в пустую базу.

Полезные запросы:
```sql
-- сколько пользователей и чекапов
SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM daily_checkins) AS checkins;
-- активные напоминания пользователя
SELECT id, type, repeat_type, scheduled_at, is_active FROM reminders WHERE user_id = 1;
-- кто подключил Telegram
SELECT user_id, username, linked_at FROM telegram_accounts WHERE chat_id IS NOT NULL;
```

---

## 6. Если что-то сломалось

| Симптом | Где смотреть / что делать |
|---|---|
| Не могу войти на сайте, хотя локально вхожу | база на сервере отдельная — зарегистрируйтесь на сайте заново (или перенесите данные, раздел 5) |
| Сайт пишет «Нет связи с сервером» | открыть `…/api/v1/health`; Railway → бэкенд → Deployments → View Logs |
| Ошибка CORS в консоли браузера | `BACKEND_CORS_ORIGINS` в Railway = точный адрес сайта, без `/` в конце |
| Напоминания не приходят | у пользователя подключён Telegram или push? не на паузе? бэкенд Online? в логах `[reminders]` |
| Бот не отвечает | `TELEGRAM_ENABLED=true` на Railway, токен актуален, локальный бэкенд не опрашивает того же бота |
| Telegram-вход: «Bot domain invalid» | @BotFather → `/setdomain` → адрес сайта без `https://` |
| Google-вход: `origin_mismatch` | Google Cloud → Clients → Authorized JavaScript origins → адрес сайта |
| Google-вход: «приложение не проверено» | Google Auth Platform → Audience → Test users, или опубликовать приложение |
| Письма не доходят | `python scripts/send_test_email.py адрес`; папка «Спам»; пароль приложения Gmail |
| `CERTIFICATE_VERIFY_FAILED` на Mac | `open "/Applications/Python 3.12/Install Certificates.command"` |
| `ModuleNotFoundError` | не включён venv или не сделан `pip install -r requirements.txt` |
| `Address already in use` | бэкенд уже запущен в другом окне: `lsof -ti :8000 \| xargs kill` |
| Push не включается | `…/api/v1/push/config` → `enabled: true`? ключи VAPID разные? сайт по HTTPS? на iPhone — с экрана «Домой» |

---

## 7. Регулярно

- **Railway:** до конца пробного периода оформить тариф **Hobby** (иначе бэкенд остановится).
  Раз в месяц смотреть Usage.
- **Резервная копия базы** (раз в неделю/месяц): Railway → Postgres → Backups,
  или вручную `pg_dump "<DATABASE_PUBLIC_URL>" > backup.sql`.
- **Зависимости:** раз в пару месяцев `npm audit` (сайт) и обновление `requirements.txt`.
- **Сертификаты, HTTPS** — делают Railway и Vercel сами.

---

## 8. Устройство проекта (кратко)

Бэкенд:
- `app/api/v1/` — эндпоинты (auth, me/*, push, dashboard, reports…)
- `app/services/reminder_sender.py` — раз в минуту отправляет напоминания (Telegram + push)
- `app/services/telegram_service.py`, `reminder_actions.py`, `bot_texts.py` — бот, кнопки, тексты ru/en/kk
- `app/core/` — настройки, безопасность, часовые пояса, лимиты, почта
- `migrations/` — Alembic; новая миграция: `alembic revision --autogenerate -m "..."`
- `scripts/` — справочники, админ, ключи VAPID, тестовое письмо

Сайт:
- `src/App.jsx` — маршруты; `src/pages/` — страницы; `src/components/` — общие компоненты
- `src/index.css` — две темы (переменные цветов)
- `src/lib/i18n.js` + `i18n-app.js` — тексты ru/en/kk
- `public/sw.js` — service worker (push-уведомления и кнопки в них)
