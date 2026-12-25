"""Відкриття програм і стан ПК."""

import asyncio
import os
import subprocess
import time
from pathlib import Path
from typing import Annotated

import psutil
from pydantic import AfterValidator, Field, create_model

from jarvis.config import AppConfig
from jarvis.executor import Tool, ToolArgs, ToolError

_GB = 1024**3


def open_app_tool(apps: dict[str, AppConfig]) -> Tool:
    def known(name: str) -> str:
        if name not in apps:
            raise ValueError(f"дозволені лише: {', '.join(apps)}")
        return name

    name_type = Annotated[str, AfterValidator(known), Field(json_schema_extra={"enum": list(apps)})]
    args_type = create_model("OpenAppArgs", __base__=ToolArgs, name=(name_type, ...))

    async def run(args) -> str:
        app = apps[args.name]
        path = Path(os.path.expandvars(app.path))
        if not path.is_absolute() or not path.is_file():
            raise ToolError(
                f"Не знайдено файл програми «{app.title}»: {path}. Виправте config.toml."
            )
        try:
            # Список аргументів без shell: рядок ніколи не потрапляє в cmd чи PowerShell.
            subprocess.Popen(  # noqa: ASYNC220
                [str(path), *app.args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            raise ToolError(f"Не вдалося запустити «{app.title}»: {error}") from error
        return f"Відкриваю {app.title.split(',')[0]}."

    titles = "; ".join(f"{name}: {app.title}" for name, app in apps.items())
    return Tool(
        name="open_app",
        description=f"Відкриває програму на цьому ПК. Доступні програми: {titles}. Інших немає.",
        args=args_type,
        run=run,
        direct=True,
    )


class SystemInfoArgs(ToolArgs):
    pass


def system_info_tool() -> Tool:
    async def run(_: SystemInfoArgs) -> str:
        return await asyncio.to_thread(_system_info)

    return Tool(
        name="system_info",
        description=(
            "Повертає поточний стан цього ПК: процесор, оперативна пам'ять, місце на дисках, "
            "відеокарта, батарея, час роботи."
        ),
        args=SystemInfoArgs,
        run=run,
    )


def _system_info() -> str:
    memory = psutil.virtual_memory()
    hours, minutes = divmod(int(time.time() - psutil.boot_time()) // 60, 60)
    lines = [
        f"Процесор: завантажений на {psutil.cpu_percent(interval=0.5):.0f}%",
        (
            f"Оперативна пам'ять: зайнято {memory.percent:.0f}%, "
            f"вільно {memory.available / _GB:.1f} з {memory.total / _GB:.1f} ГБ"
        ),
    ]
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:  # порожній привід або заблокований диск
            continue
        lines.append(
            f"Диск {part.mountpoint}: вільно {usage.free / _GB:.0f} з {usage.total / _GB:.0f} ГБ"
        )
    if gpu := _gpu_info():
        lines.append(gpu)
    if battery := psutil.sensors_battery():
        state = "заряджається або від мережі" if battery.power_plugged else "від батареї"
        lines.append(f"Батарея: {battery.percent:.0f}%, {state}")
    lines.append(f"Час роботи: {hours} год {minutes} хв")
    return "\n".join(lines)


def _gpu_info() -> str | None:
    fields = "name,utilization.gpu,memory.used,memory.total,temperature.gpu"
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        name, load, used, total, temperature = result.stdout.splitlines()[0].split(", ")
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None
    return (
        f"Відеокарта {name}: завантажена на {load}%, "
        f"відеопам'ять {used} з {total} МБ, температура {temperature} °C"
    )
