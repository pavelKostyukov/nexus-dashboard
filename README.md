# NEXUS — Operations Hub

Личный дашборд: проекты, задачи, YouTube-студия, AI-агенты.

## Changelog

### v2.0.1 — Fix layout: двойная прокрутка и наложение sidebar
- Убрана двойная прокрутка (body + content)
- Sidebar: непрозрачный фон вместо backdrop-filter
- Topbar: position relative вместо sticky
- Фоновые градиенты: z-index -1 вместо 0
- Убран scroll-behavior smooth

### v2.0.0 — Initial release
- Полный дашборд: 9 разделов, 7 проектов, 8 AI-агентов
- Канбан с drag & drop
- YouTube Студия с пайплайном
- Графики на Canvas API
- localStorage persistence

## Запуск
Открыть index.html в браузере. Сборка не нужна.

## Деплой
Скопировать index.html в /var/www/html (nginx) или public_html (apache).
Или GitHub Pages: Settings → Pages → Deploy from branch → main.

## Данные
localStorage браузера. Бэкап: Настройки → Экспорт JSON.

## Импорт истории чатов

Скрипт `scripts/import_chats.py` превращает экспорт чатов (`conversations.json`,
ChatGPT или Claude) в маленькие JSON по сферам жизни для дашборда:
`finance`, `health`, `goals`, `other`. Нужен только Python 3.9+ и 7z для распаковки.

1. Положить тома архива в `chat-export/` (папка в `.gitignore`):
   `conversations.json.7z.001`, `.002`, ...
2. Установить распаковщик, если его нет: `sudo apt install p7zip-full`
   (macOS: `brew install p7zip`) или `pip install py7zr`.
3. Запустить:
   ```bash
   python3 scripts/import_chats.py chat-export/conversations.json.7z.001
   # или уже распакованный файл:
   python3 scripts/import_chats.py chat-export/conversations.json --since 2024-01-01
   ```

Результат в `data/life/`:
- `index.json`: сколько диалогов в каждой сфере и разбивка по месяцам;
- `finance.json`, `health.json`, `goals.json`, `other.json`: список диалогов
  (`date`, `title`, `messages`, `tags`, `facts`), новые сверху.

Как это работает: тома склеиваются и распаковываются во временную папку,
`conversations.json` читается потоково (на 260 МБ: ~15 секунд и ~100 МБ памяти),
сфера выбирается по ключевым словам в заголовке и сообщениях пользователя,
«факты» это до 3 коротких фраз пользователя с ключевыми словами или числами.
Email, телефоны, номера карт и API-ключи в фактах маскируются. Для `other`
сохраняются только заголовки (факты включает `--other-facts`).

Полезные опции: `--since YYYY-MM-DD`, `--max-items N` (лимит диалогов на сферу),
`--max-facts`, `--max-len`, `--out`. Ключевые слова в начале скрипта (`KEYWORDS`).

**Приватность.** Сырые данные и `data/life/` в `.gitignore`, потому что репозиторий
публичный и всё закоммиченное видно на GitHub Pages. Перед публикацией
просмотреть файлы и добавить явно: `git add -f data/life/`.

Тесты: `python3 -m unittest discover -s tests`

## AI-агенты
По умолчанию демо-режим. Реальный API: Настройки → Endpoint / Model.
Ключ Qwen на публичном сервере хранить только в backend-прокси, не в браузере.

## Модули
- Обзор: KPI, графики, AI-сводка дня
- Проекты: канбан с drag&drop (7 направлений)
- YouTube Студия: пайплайн выпусков, сценарий, чек-лист
- AI Агенты: 8 ролей, чат, демо-режим + настройка Qwen API
- Финансы: цели 60/40 млн, ИИС, ETF, ЖК Дюна
- Ozon: каталог SKU, маржа, остатки, готовность карточек
- Здоровье: метрики, дневник сна, план по апноэ
- Семья: мама и бабушка, лекарства, календарь заботы
- Настройки: API, экспорт/импорт JSON, автоскролл чата