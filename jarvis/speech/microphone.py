"""Запис із мікрофона, лише поки утримується гаряча клавіша."""

import numpy as np

from jarvis.speech.stt import SAMPLE_RATE


class MicrophoneError(Exception):
    """Мікрофон недоступний, зайнятий або заборонений у налаштуваннях Windows."""


class Microphone:
    def __init__(self, device: str = "") -> None:
        self._device = device
        self._stream = None
        self._blocks: list[np.ndarray] = []

    def start(self) -> None:
        import sounddevice

        from jarvis.speech.devices import find

        blocks: list[np.ndarray] = []

        def collect(data, frames, time, status) -> None:
            blocks.append(data[:, 0].copy())

        try:
            stream = sounddevice.InputStream(
                device=find(self._device, "input"),
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                callback=collect,
            )
            stream.start()
        except sounddevice.PortAudioError as error:
            raise MicrophoneError(str(error)) from error
        self._blocks, self._stream = blocks, stream

    def stop(self) -> np.ndarray:
        if self._stream is None:
            return np.zeros(0, dtype=np.float32)
        self._stream.stop()
        self._stream.close()
        self._stream = None
        return np.concatenate(self._blocks) if self._blocks else np.zeros(0, dtype=np.float32)
