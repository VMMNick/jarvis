# Jarvis

Локальний помічник для Windows. Зараз готовий крок 1: текстовий чат, який вміє відкривати програми з білого списку, показувати стан ПК і перевіряти сайти. Модель працює на вашому комп'ютері через Ollama.

## Встановлення

Потрібні Windows 10 22H2 або 11, [Python 3.13+](https://www.python.org/downloads/) і [Ollama](https://ollama.com/download/windows). Команди виконуйте в PowerShell.

```powershell
ollama pull qwen3.5:4b

git clone https://github.com/VMMNick/jarvis.git
cd jarvis
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

## Запуск

```powershell
.venv\Scripts\python -m jarvis
```

Спробуйте: «Відкрий VS Code», «Скільки вільної пам'яті?», «Чи працює github.com?». `/нова` починає розмову спочатку, `/вихід` закриває програму.

## Перевірка

```powershell
# Автоматичні тести, Ollama не потрібна
.venv\Scripts\python -m pytest

# 30 українських команд на справжній моделі; функції не виконуються
.venv\Scripts\python -m jarvis.evaluate

# Порівняння з більшою моделлю
ollama pull qwen3.5:9b
.venv\Scripts\python -m jarvis.evaluate --model qwen3.5:9b
```

Ціль кроку 1: щонайменше 27 правильних відповідей із 30. Команда `ollama ps` показує, чи модель повністю на відеокарті (`100% GPU`).

## Налаштування

Усе в `config.toml`: модель, список програм, локальні адреси, які можна перевіряти. Щоб додати програму, допишіть розділ `[apps.назва]` із повним шляхом до `.exe`.

## Безпека

- Модель лише просить викликати функцію. Дозвіл і аргументи перевіряє `jarvis/executor.py`.
- Довільних команд PowerShell чи `cmd` немає.
- `check_url` не звертається до адрес локальної мережі, якщо їх немає в `allow_local`, і не переходить за переспрямуваннями.
- Функція з позначкою `dangerous` виконується лише після підтвердження. На кроці 1 таких функцій немає.
- Розмови й журнал викликів зберігаються у `data/jarvis.db`, ця папка не потрапляє в git.
