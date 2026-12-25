"""Стан ПК."""

import asyncio
import subprocess
import time

import psutil

from jarvis.executor import Tool, ToolArgs

_GB = 1024**3


class SystemInfoArgs(ToolArgs):
    pass


def system_info_tool() -> Tool:
    async def run(_: SystemInfoArgs) -> str:
        return await asyncio.to_thread(_system_info)

    return Tool(
        name="system_info",
        title="Стан ПК",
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
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        name, load, used, total, temperature = result.stdout.splitlines()[0].split(", ")
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None
    return (
        f"Відеокарта {name}: завантажена на {load}%, "
        f"відеопам'ять {used} з {total} МБ, температура {temperature} °C"
    )
