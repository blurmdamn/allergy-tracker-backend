"""
Тексты Telegram-бота на поддерживаемых языках.

Чтобы добавить язык: добавить код в SUPPORTED_LANGUAGES и словарь в TEXTS
с теми же ключами (тест test_bot_texts_have_same_keys это проверяет).
"""
from __future__ import annotations

DEFAULT_LANGUAGE = "ru"
SUPPORTED_LANGUAGES = ("ru", "en")

LANGUAGE_NAMES = {
    "ru": "Русский",
    "en": "English",
}

TEXTS: dict[str, dict[str, str]] = {
    "ru": {
        # --- кнопки ---
        "btn_open_app": "Открыть Allergy Tracker",
        "btn_what_get": "Что я буду получать?",
        "btn_how_unlink": "Как отключить Telegram?",
        "btn_language": "🌐 Язык / Language",
        "btn_taken": "✅ Принял(а)",
        "btn_snooze": "⏰ Через 1 час",
        "btn_open_diary": "Открыть дневник",
        "btn_my_meds": "Мои лекарства",
        "btn_asit": "Открыть график АСИТ",
        "btn_monitoring": "Открыть мониторинг",
        "btn_stats": "Моя статистика",
        # --- типы напоминаний ---
        "type_daily_checkin": "Дневник симптомов",
        "type_medication": "Приём лекарства",
        "type_asit_visit": "АСИТ",
        "type_questionnaire": "Контрольный опрос",
        "type_custom": "Напоминание",
        "reminder_default_message": "Пора выполнить запланированное действие.",
        "reminder_drug": "Препарат: {name}",
        "reminder_scheduled": "Запланировано: {when}",
        # --- сообщения, которые сохраняются в напоминаниях ---
        "auto_checkin_message": "Заполните дневник симптомов за сегодня — это займёт пару минут.",
        "auto_medication_message": "Пора принять: {name}",
        "auto_medication_message_generic": "Пора принять лекарство",
        # --- привязка ---
        "start_success": (
            "✅ Telegram успешно подключён к Allergy Tracker.\n\n"
            "Теперь вы сможете получать напоминания:\n"
            "• заполнить дневник симптомов;\n"
            "• принять лекарство;\n"
            "• запланировать визит по АСИТ;\n"
            "• пройти контрольный опрос.\n\n"
        ),
        "start_checkin_reminder": (
            "📝 Я буду напоминать о дневнике каждый день в {time}.\n"
            "Если дневник уже заполнен, напоминание не придёт.\n\n"
        ),
        "start_settings_hint": "Настроить напоминания можно на странице «Настройка напоминаний».",
        "start_failed": (
            "Не удалось привязать Telegram.\n\n"
            "Откройте страницу «Настройка напоминаний» в Allergy Tracker "
            "и отсканируйте QR-код ещё раз."
        ),
        "help": (
            "ℹ️ Какие напоминания можно получать?\n\n"
            "1. Дневник симптомов — напоминание заполнить ежедневный мониторинг.\n"
            "2. Лекарства — напоминание принять препарат; кнопка «Принял(а)» "
            "сразу отмечает приём в журнале.\n"
            "3. АСИТ — напоминание о следующем визите или инъекции.\n"
            "4. Контрольный опрос — напоминание пройти оценку состояния.\n\n"
            "Кнопка «Через 1 час» откладывает напоминание.\n"
            "Если дневник за сегодня уже заполнен, напоминание о нём не придёт.\n\n"
            "Каждое напоминание создаётся в веб-приложении Allergy Tracker."
        ),
        "unlink_info": (
            "Отключить Telegram можно в веб-приложении на странице "
            "«Настройка напоминаний».\n\n"
            "Это сделано для безопасности: отключение выполняется только "
            "из авторизованного аккаунта."
        ),
        "choose_language": "Выберите язык бота:",
        "language_changed": "Язык бота: русский ✅",
        "language_not_linked": "Сначала привяжите Telegram в приложении",
        # --- ответы на кнопки ---
        "cb_taken": "Приём записан ✅",
        "cb_taken_already": "Приём уже отмечен ✅",
        "cb_not_medication": "Это напоминание не связано с лекарством",
        "cb_snoozed": "Напомню в {time} ⏰",
        "cb_not_found": "Напоминание не найдено",
        "intake_note": "Отмечено в Telegram",
    },
    "en": {
        "btn_open_app": "Open Allergy Tracker",
        "btn_what_get": "What will I receive?",
        "btn_how_unlink": "How to disconnect Telegram?",
        "btn_language": "🌐 Язык / Language",
        "btn_taken": "✅ Taken",
        "btn_snooze": "⏰ In 1 hour",
        "btn_open_diary": "Open diary",
        "btn_my_meds": "My medications",
        "btn_asit": "Open AIT schedule",
        "btn_monitoring": "Open monitoring",
        "btn_stats": "My statistics",
        "type_daily_checkin": "Symptom diary",
        "type_medication": "Medication",
        "type_asit_visit": "AIT",
        "type_questionnaire": "Check-up questionnaire",
        "type_custom": "Reminder",
        "reminder_default_message": "Time for your planned action.",
        "reminder_drug": "Medication: {name}",
        "reminder_scheduled": "Scheduled: {when}",
        "auto_checkin_message": "Fill in today's symptom diary — it takes a couple of minutes.",
        "auto_medication_message": "Time to take: {name}",
        "auto_medication_message_generic": "Time to take your medication",
        "start_success": (
            "✅ Telegram is now connected to Allergy Tracker.\n\n"
            "You will receive reminders to:\n"
            "• fill in the symptom diary;\n"
            "• take your medication;\n"
            "• plan an AIT visit;\n"
            "• complete a check-up questionnaire.\n\n"
        ),
        "start_checkin_reminder": (
            "📝 I will remind you about the diary every day at {time}.\n"
            "If the diary is already filled in, no reminder is sent.\n\n"
        ),
        "start_settings_hint": "You can set up reminders on the “Reminder settings” page.",
        "start_failed": (
            "Could not connect Telegram.\n\n"
            "Open the “Reminder settings” page in Allergy Tracker "
            "and scan the QR code again."
        ),
        "help": (
            "ℹ️ Which reminders can I get?\n\n"
            "1. Symptom diary — a reminder to fill in daily monitoring.\n"
            "2. Medications — a reminder to take a drug; the “Taken” button "
            "logs the intake right away.\n"
            "3. AIT — a reminder about the next visit or injection.\n"
            "4. Check-up questionnaire — a reminder to assess your condition.\n\n"
            "The “In 1 hour” button postpones a reminder.\n"
            "If today's diary is already filled in, no diary reminder is sent.\n\n"
            "All reminders are created in the Allergy Tracker web app."
        ),
        "unlink_info": (
            "You can disconnect Telegram in the web app on the "
            "“Reminder settings” page.\n\n"
            "This is for security: disconnecting is only possible "
            "from a signed-in account."
        ),
        "choose_language": "Choose the bot language:",
        "language_changed": "Bot language: English ✅",
        "language_not_linked": "Connect Telegram in the app first",
        "cb_taken": "Intake logged ✅",
        "cb_taken_already": "Intake already logged ✅",
        "cb_not_medication": "This reminder is not linked to a medication",
        "cb_snoozed": "I'll remind you at {time} ⏰",
        "cb_not_found": "Reminder not found",
        "intake_note": "Logged in Telegram",
    },
}


def normalize_language(code: str | None) -> str:
    """Код языка пользователя или Telegram ("en-US") -> поддерживаемый язык."""
    if not code:
        return DEFAULT_LANGUAGE
    base = code.split("-", 1)[0].lower()
    return base if base in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def t(lang: str | None, key: str, **params: str) -> str:
    texts = TEXTS.get(normalize_language(lang), TEXTS[DEFAULT_LANGUAGE])
    template = texts.get(key) or TEXTS[DEFAULT_LANGUAGE][key]
    return template.format(**params) if params else template
