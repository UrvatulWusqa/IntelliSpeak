"""Peak GPU memory, sampled with NVML.

NVML sees memory used by CTranslate2 as well as by PyTorch (torch.cuda's
counters only see PyTorch). It reports the whole device, so the reading is
taken against a baseline from before the model loads.
"""

from __future__ import annotations

import threading


class GpuMemorySampler:
    """``with GpuMemorySampler() as gpu: ...`` then ``gpu.peak_mib``. A no-op without NVML."""

    def __init__(self, interval_s: float = 0.1, device_index: int = 0):
        self.interval_s = interval_s
        self.device_index = device_index
        self.available = False
        self.name: str | None = None
        self.total_mib: int | None = None
        self.baseline_mib: int | None = None
        self.peak_mib: int | None = None
        self._nvml = None
        self._handle = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _used_mib(self) -> int:
        return int(self._nvml.nvmlDeviceGetMemoryInfo(self._handle).used // (1024 * 1024))

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.peak_mib = max(self.peak_mib or 0, self._used_mib())
            except Exception:  # noqa: BLE001 - sampling must never break a run
                return

    def __enter__(self) -> GpuMemorySampler:
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nvml = pynvml
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(self.device_index)
            name = pynvml.nvmlDeviceGetName(self._handle)
            self.name = name.decode() if isinstance(name, bytes) else str(name)
            self.total_mib = int(pynvml.nvmlDeviceGetMemoryInfo(self._handle).total // (1024 * 1024))
            self.baseline_mib = self.peak_mib = self._used_mib()
            self.available = True
        except Exception:  # noqa: BLE001 - no NVIDIA driver or no nvidia-ml-py
            return self
        self._thread = threading.Thread(target=self._loop, name="gpu-memory", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if self.available:
            try:
                self.peak_mib = max(self.peak_mib or 0, self._used_mib())
                self._nvml.nvmlShutdown()
            except Exception:  # noqa: BLE001
                pass
