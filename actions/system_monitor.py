"""
System Monitor — background metric checks with voice alert support.
Zero subprocess calls on all platforms — uses ctypes/pynvml/psutil/wmi only.
"""
import ctypes
import os
import platform
import time
from dataclasses import dataclass

import psutil

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

# ── NVML DLL cache (Windows: nvml.dll, Linux: libnvidia-ml.so.1) ─────────────
_nvml_lib: object = None
_nvml_ok:  object = None   # None=untested  True=works  False=unavailable


def _nvml():
    """The graphics card's own library, opened once. None without an NVIDIA card. Zero subprocess on all platforms."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is None:
        _nvml_ok = False
        names, load = ((("nvml", r"C:\Windows\System32\nvml.dll"), getattr(ctypes, "WinDLL", None)) if _OS == "Windows"
                       else (("libnvidia-ml.so.1", "libnvidia-ml.so", "libnvidia-ml.dylib"), ctypes.CDLL))
        for name in names:
            try:
                lib = load(name)
                if lib.nvmlInit_v2() == 0:
                    _nvml_lib, _nvml_ok = lib, True
                    break
            except Exception:
                continue
    return _nvml_lib if _nvml_ok else None


def _gpu() -> dict:
    """{"load", "temp", "vram", "vram_gb"} of the first NVIDIA card, with only what it would tell."""
    class _Util(ctypes.Structure):
        _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

    class _Mem(ctypes.Structure):
        _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]

    lib, out = _nvml(), {}
    if lib is None:
        return out
    try:
        dev, u, t, m = ctypes.c_void_p(), _Util(), ctypes.c_uint(), _Mem()
        if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) != 0:
            return out
        if lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u)) == 0:
            out["load"] = float(u.gpu)
        if lib.nvmlDeviceGetTemperature(dev, 0, ctypes.byref(t)) == 0:
            out["temp"] = float(t.value)
        if lib.nvmlDeviceGetMemoryInfo(dev, ctypes.byref(m)) == 0 and m.total:
            out["vram"], out["vram_gb"] = 100.0 * m.used / m.total, round(m.used / 1024 ** 3, 1)
    except Exception as exc:
        print(f"[Monitor] graphics card: {exc}")
    return out


def _disk() -> tuple[float, float]:
    """(free GB, free percent) of the drive the system is on."""
    try:
        d = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if _OS == "Windows" else "/")
        return d.free / 1024 ** 3, 100.0 - d.percent
    except OSError:
        return 999.0, 100.0


def _get_cpu_temp() -> float:
    # psutil — works on Linux; occasionally Windows with proper drivers
    try:
        temps = psutil.sensors_temperatures()
        for name in ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                     "cpu-thermal", "zenpower", "it8688"]:
            if name in temps and temps[name]:
                return temps[name][0].current
        for entries in temps.values():
            if entries:
                return entries[0].current
    except Exception:
        pass

    # Windows: wmi module (pure Python COM, zero subprocess)
    if _OS == "Windows":
        try:
            import wmi  # type: ignore
            w = wmi.WMI(namespace="root/wmi")
            tz = w.MSAcpi_ThermalZoneTemperature()
            if tz:
                return (tz[0].CurrentTemperature / 10.0) - 273.15
        except Exception:
            pass

    return -1.0


def get_system_status() -> dict:
    """Snapshot of current system metrics for the system_status tool."""
    cpu  = psutil.cpu_percent(interval=0.2)
    ram  = psutil.virtual_memory()
    temp = _get_cpu_temp()
    gpu  = _gpu()

    boot_time   = psutil.boot_time()
    uptime_secs = time.time() - boot_time
    uptime_h    = int(uptime_secs // 3600)
    uptime_m    = int((uptime_secs % 3600) // 60)

    from core.turn_timing import TIMER
    return {
        **TIMER.summary(),
        "cpu_percent":   round(cpu, 1),
        "ram_percent":   round(ram.percent, 1),
        "ram_used_gb":   round(ram.used   / 1024 ** 3, 1),
        "ram_total_gb":  round(ram.total  / 1024 ** 3, 1),
        "cpu_temp_c":    round(temp, 1) if temp > 0 else None,
        "gpu_percent":   round(gpu["load"], 1) if "load" in gpu else None,
        "gpu_temp_c":    gpu.get("temp"),
        "gpu_memory_percent": round(gpu["vram"], 1) if "vram" in gpu else None,
        "disk_free_gb":  round(_disk()[0], 1),
        "uptime":        f"{uptime_h}h {uptime_m}m",
        "process_count": len(psutil.pids()),
    }


@dataclass(frozen=True)
class Rule:
    """When something is worth a word, and when it is over."""
    what: str                        # the reading
    high: float
    low: float                       # under this it is over, and may be spoken of again
    looks: int                       # readings in a row, one every ten seconds
    title: str
    body: str                        # {v} is the reading
    unit: str = "%"
    clear: str = ""                  # said when it is over
    again_s: float = 1200.0          # still going on: a reminder after this long; 0 for none
    who: str = ""                    # name the program that uses most: "cpu" or "ram"


RULES = {
    "ram.critical": Rule("ram", 96, 88, 1, "Memory critical", "{v} in use. Save your work.", who="ram", again_s=600),
    "ram.high": Rule("ram", 90, 82, 2, "Memory almost full", "{v} in use.", clear="ram.clear", who="ram"),
    "gpu.hot": Rule("gpu_temp", 84, 76, 3, "Graphics card running hot", "{v}.", "°C", clear="hot.clear"),
    "cpu.hot": Rule("cpu_temp", 90, 78, 3, "Processor running hot", "{v}.", "°C", clear="hot.clear"),
    "cpu.high": Rule("cpu", 90, 60, 3, "Processor at the limit", "{v} for half a minute.", who="cpu"),
    "vram.high": Rule("vram", 94, 82, 3, "Video memory almost full", "{v} in use.", again_s=0),
    "gpu.high": Rule("gpu", 97, 50, 6, "Graphics card at full power", "{v} for a minute.", again_s=0),      # a game does this for hours
    "disk.low": Rule("disk_used", 97, 94, 1, "Storage almost full", "{v} used.", again_s=86400),
}


@dataclass(frozen=True)
class Notice:
    key: str                         # a line in core/crew.py
    title: str
    body: str
    who: str = ""                    # the line that names the program behind it
    for_model: str = ""              # for when a model has to say it, in another language


def readings() -> dict:
    g = _gpu()
    out = {"cpu": psutil.cpu_percent(interval=None), "ram": psutil.virtual_memory().percent, "cpu_temp": _get_cpu_temp(),
           "disk_used": 100.0 - _disk()[1]}
    return {**out, **{k: g[n] for k, n in (("gpu", "load"), ("gpu_temp", "temp"), ("vram", "vram")) if n in g}}


def top(by: str) -> tuple[str, str]:
    """(program, how much) of what uses most memory or processor, all of its processes together."""
    use: dict[str, float] = {}
    procs = list(psutil.process_iter(["name", "memory_info"]))
    if by == "cpu":
        for p in procs:
            try:
                p.cpu_percent(None)
            except psutil.Error:
                pass
        time.sleep(.4)
    for p in procs:
        try:
            name = p.info["name"] or ""
            if name.lower() in ("", "system idle process", "idle"):
                continue
            v = p.cpu_percent(None) / (psutil.cpu_count() or 1) if by == "cpu" else p.info["memory_info"].rss / 1024 ** 3
            use[name] = use.get(name, 0.0) + v
        except (psutil.Error, AttributeError, TypeError):
            continue
    if not use:
        return "", ""
    name = max(use, key=use.get)
    return name, f"{use[name]:.0f}%" if by == "cpu" else f"{use[name]:.1f} GB"


class SystemMonitor:
    """Look every ten seconds. Each thing is mentioned once while it lasts, not again and again."""

    def __init__(self, rules: dict[str, Rule] | None = None, read=readings, who=top, clock=time.monotonic):
        self.rules, self._read, self._who, self._clock = rules or RULES, read, who, clock
        self._streak: dict[str, int] = {}
        self._told: dict[str, float] = {}               # going on, and when it was last mentioned

    def look(self) -> list[Notice]:
        try:
            now, got = self._clock(), self._read()
        except Exception as exc:
            print(f"[Monitor] {type(exc).__name__}: {exc}")
            return []
        out, over = [], []
        for key, r in self.rules.items():
            v = got.get(r.what, -1.0)
            if v < r.low:
                self._streak[key] = 0
                if self._told.pop(key, None) is not None and r.clear and v >= 0:
                    over.append(Notice(r.clear, "", "", for_model=f"[SYSTEM_ALERT] {r.title}: that is over. Tell the user in a few words, in their language."))
                continue
            if v < r.high:
                self._streak[key] = 0
                continue
            self._streak[key] = self._streak.get(key, 0) + 1
            if self._streak[key] < r.looks:
                continue
            told = self._told.get(key)
            if told is not None and (not r.again_s or now - told < r.again_s):
                continue
            self._told[key] = now
            if key == "ram.high" and "ram.critical" in self._told:
                continue                                 # the worse one has been said
            out.append(self._notice(key, r, v))
        if out:
            return out[:2]
        still = {"ram.clear": "ram.critical", "hot.clear": "gpu.hot" if "gpu.hot" in self._told else "cpu.hot"}
        return [n for n in over if still.get(n.key) not in self._told][:1]

    def _notice(self, key: str, r: Rule, v: float) -> Notice:
        from core import crew
        n = f"{v:.0f}{r.unit}"
        body, who = r.body.format(v=n), ""
        if r.who:
            try:
                name, much = self._who(r.who)
            except Exception as exc:
                print(f"[Monitor] who: {exc}")
                name = ""
            if name:
                body += f" Most of it is {name.removesuffix('.exe')}, {much}."
                who = crew.culprit(name)
        return Notice(key, r.title, body, who, f"[SYSTEM_ALERT] {r.title}: {body} Warn the user in one short sentence, in their language, "
                                               "and say what would help.")
