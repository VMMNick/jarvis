"""Доповнення до системної підказки зі сторінки «Характер»."""

from jarvis.config import AssistantConfig

_LENGTH = {
    "short": "Вклади відповідь в одне коротке речення. Якщо просять поради, дай одну конкретну.",
    "normal": "",
    "detailed": "Відповідай докладніше, ніж зазвичай: одним абзацом із чотирьох або п'яти речень.",
}


def describe(config: AssistantConfig) -> str:
    """Порожній рядок, якщо все типове: тоді підказка лишається перевіреною."""
    lines = [_LENGTH[config.length]]
    if not config.formal:
        lines.append("Звертайся до користувача на «ти», а не на «ви».")
    if name := config.name.strip():
        lines.append(f"Користувача звати {name}. Інколи звертайся на ім'я.")
    if instructions := config.instructions.strip():
        lines.append(f"Побажання користувача: {instructions}")
    lines = [line for line in lines if line]
    if not lines:
        return ""
    return "\n\nНалаштування користувача, вони важливіші за попередні вказівки про стиль:\n" + (
        "\n".join(f"- {line}" for line in lines)
    )
