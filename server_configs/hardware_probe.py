from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import platform
import posixpath
import re
import shutil
import signal
import math

logger = logging.getLogger(__name__)

_SYSTEM = platform.system()

CANDIDATE_MODELS = [
    ("qwen2.5-coder:1.5b", 1.0),
    ("qwen2.5-coder:7b", 4.5),
    ("llama3.2:3b", 2.0),
    ("llama3.1:8b", 4.7),
    ("qwen2.5-coder:14b", 9.0),
    ("mistral:7b", 4.1),
    ("qwen2.5-coder:32b", 20.0),
    ("qwen3-coder:30b", 19.0),
    ("llama3.1:70b", 40.0),
]

_RAM_RESERVE_GB = 3.0
_VRAM_RESERVE_GB = 1.0

_GIB = 1024 ** 3
_GPU_QUERY_TIMEOUT_SECONDS = 20.0
_POWERSHELL_TIMEOUT_SECONDS = 30.0
_NO_CGROUP_LIMIT_BYTES = 1 << 60
_MAX_OUTPUT_BYTES = 1_000_000
_MAX_GPU_CARDS = 16
_REAP_GRACE_SECONDS = 1.0
_READ_CHUNK_BYTES = 65536
_UNIDENTIFIED_APU_MAX_RESERVE_GB = 0.5
_INTEL_INTEGRATED_SLOT = "0000:00:02.0"
_WSL_NVIDIA_SMI = "/usr/lib/wsl/lib/nvidia-smi"
_AMD_APU_DEVICE_IDS = frozenset({
    "0x15d8", "0x15dd", "0x15e7", "0x1636", "0x1638", "0x164c", "0x1681", "0x15bf", "0x15c8",
    "0x164e", "0x1506", "0x150e", "0x1586", "0x163f", "0x13fe", "0x1304", "0x131d", "0x1313",
    "0x1114", "0x13c0", "0x1435", "0x164d", "0x164f", "0x1900", "0x1901",
    "0x1309", "0x130a", "0x130b", "0x130c", "0x130d", "0x130e", "0x130f", "0x1315", "0x1316",
    "0x1318", "0x131b", "0x131c", "0x9874", "0x15ff",
    "0x9640", "0x9641", "0x9642", "0x9643", "0x9644", "0x9645", "0x9647", "0x9648", "0x9649",
    "0x964a", "0x964b", "0x964c", "0x964e", "0x964f",
})
_AMD_APU_NAME = re.compile(
    r"Phoenix|Rembrandt|Raphael|Granite Ridge|Krackan|Strix|Mendocino|Lucienne|Barcelo|Cezanne|Renoir|"
    r"Picasso|Raven|Kaveri|Carrizo|Stoney|Sephiroth|Cyan Skillfish|Wrestler|Kabini|Mullins|Llano|"
    r"Trinity|Richland|Van ?Gogh|Wani|Sumo|Fenghuang|Temash|Hawk Point|Radeon \d{3}M\b|Radeon Vega (?:Series|Mobile)",
    re.IGNORECASE,
)
_UNNAMED_AMD_CARD = re.compile(r"(?:\(device 0x[0-9a-f]+\)|\bDevice(?: [0-9a-f]{4})?)$")
_INTEL_ARC_CARD_NAME = re.compile(r"\bArc\b.*\b(?!B3\d{2}\b)[AB]\d{2,3}M?\b", re.IGNORECASE)
_CONTAINER_MARKER_FILES = ("run/systemd/container", ".dockerenv", "run/.containerenv", "dev/.lxc", "dev/lxc")
_LXCFS_PROC_MOUNT = re.compile(r"^\d+ \d+ \S+ \S+ /proc/\S+ .* - fuse\.lxcfs ", re.MULTILINE)
_LXC_CGROUP_PATH = re.compile(r"/lxc[./]")
_REMAPPED_ROOT_UID = re.compile(r"^\s*0\s+(?!0\s)\d+\s+\d+\s*$", re.MULTILINE)
_INIT_ENVIRON = "proc/1/environ"
_LOW_FREE_VRAM_SHARE = 0.8
_SMALL_APPLE_GPU_SHARE = 2 / 3
_LARGE_APPLE_GPU_SHARE = 3 / 4
_LARGE_APPLE_RAM_GB = 32.0
_CGROUP_ROOT = "/sys/fs/cgroup"
_DRM_ROOT = "/sys/class/drm"
_DEV_ROOT = "/dev"
_DEV_DRI_ROOT = "/dev/dri"
_PCI_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
_WINDOWS_PCI_VENDORS = {"VEN_10DE": "NVIDIA", "VEN_1002": "AMD", "VEN_8086": "Intel"}

_SMBIOS_MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5"}

def _english_environment() -> dict:
    return {**os.environ, "LC_ALL": "C", "LANG": "C"}

def _read_file(path: str) -> str | None:
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return None

def _list_dir(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []

def _installed(command: str) -> bool:
    return shutil.which(command) is not None

def _own_session_options() -> dict:
    return {"start_new_session": True} if os.name == "posix" else {}

def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None and os.name != "posix":
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError) as error:
        logger.debug("could not stop process %s: %r", proc.pid, error)

async def _read_limited(stream: asyncio.StreamReader) -> tuple[bytes, bool]:
    chunks = []
    received = 0
    while received < _MAX_OUTPUT_BYTES:
        chunk = await stream.read(min(_READ_CHUNK_BYTES, _MAX_OUTPUT_BYTES - received))
        if not chunk:
            return b"".join(chunks), False
        chunks.append(chunk)
        received += len(chunk)
    return b"".join(chunks), True

async def _collect(proc: asyncio.subprocess.Process) -> tuple[int, bytes]:
    output, truncated = await _read_limited(proc.stdout)
    if truncated:
        _kill_process_tree(proc)
    await proc.wait()
    return (0 if truncated else proc.returncode), output

async def _run(cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=_english_environment(), **_own_session_options(),
        )
    except OSError as error:
        logger.debug("could not run %s: %r", cmd[0], error)
        return -1, ""
    try:
        code, stdout = await asyncio.wait_for(_collect(proc), timeout=timeout)
    except asyncio.TimeoutError:
        await _stop_process(proc)
        logger.warning("%s did not finish within %.0fs and was stopped", cmd[0], timeout)
        return -1, ""
    return code, stdout.decode("utf-8", errors="replace")

async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    _kill_process_tree(proc)
    try:
        await asyncio.wait_for(proc.wait(), timeout=_REAP_GRACE_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("process %s could not be reaped after being killed", proc.pid)

class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]

def _windows_total_ram_bytes() -> int | None:
    try:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.ullTotalPhys
    except (AttributeError, OSError) as error:
        logger.debug("could not read total RAM from the Windows memory API: %r", error)
        return None

def _gib_to_one_decimal(size_bytes: float) -> float:
    return round(size_bytes / _GIB, 1)

def _cgroup_directories(path: str):
    current = posixpath.normpath("/" + path.lstrip("/"))
    while True:
        yield current
        if current == "/":
            return
        current = posixpath.dirname(current)

def _cgroup_files(v1_controller: str, v1_filename: str, v2_filename: str) -> list[tuple[str, str, str]]:
    own = _read_file("/proc/self/cgroup")
    if own is None:
        return []
    files = []
    for line in own.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        _, controllers, path = parts
        if controllers == "":
            files.append((_CGROUP_ROOT, path.strip(), v2_filename))
        elif v1_controller in controllers.split(","):
            files.append((f"{_CGROUP_ROOT}/{v1_controller}", path.strip(), v1_filename))
    return files

def _cgroup_limit_files() -> list[tuple[str, str, str]]:
    return _cgroup_files("memory", "memory.limit_in_bytes", "memory.max")

def _cgroup_cpu_quota_cores() -> int | None:
    limits = []
    for root, path, filename in _cgroup_files("cpu", "cpu.cfs_quota_us", "cpu.max"):
        for directory in _cgroup_directories(path):
            base = f"{root}{'' if directory == '/' else directory}"
            quota, period = _read_cpu_quota(base, filename)
            if quota is not None and period:
                limits.append(math.ceil(quota / period))
    return min(limits) if limits else None

def _read_cpu_quota(base: str, filename: str) -> tuple[int | None, int | None]:
    text = (_read_file(f"{base}/{filename}") or "").split()
    if filename == "cpu.max":
        if len(text) == 2 and text[0].isdigit() and text[1].isdigit():
            return int(text[0]), int(text[1])
        return None, None
    period = (_read_file(f"{base}/cpu.cfs_period_us") or "").strip()
    if text and text[0].isdigit() and period.isdigit():
        return int(text[0]), int(period)
    return None, None

def _affinity_count() -> int | None:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return None

def _limit_cores(cores: int | None) -> int | None:
    if cores is None or _SYSTEM != "Linux":
        return cores
    limits = [limit for limit in (_cgroup_cpu_quota_cores(), _affinity_count()) if limit]
    return min([cores, *limits])

def _cgroup_memory_limit_bytes() -> int | None:
    limits = []
    for root, path, filename in _cgroup_limit_files():
        for directory in _cgroup_directories(path):
            text = _read_file(f"{root}{'' if directory == '/' else directory}/{filename}")
            value = text.strip() if text else ""
            if value.isdigit() and int(value) < _NO_CGROUP_LIMIT_BYTES:
                limits.append(int(value))
    return min(limits) if limits else None

def _read_meminfo_total_bytes() -> int | None:
    text = _read_file("/proc/meminfo")
    if text is None:
        logger.warning("could not read total RAM from /proc/meminfo")
        return None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            try:
                return int(line.split()[1]) * 1024
            except (ValueError, IndexError) as error:
                logger.warning("could not read total RAM from /proc/meminfo: %r", error)
    return None

def _read_linux_ram_gb() -> tuple[float | None, float | None]:
    machine_bytes = _read_meminfo_total_bytes()
    if machine_bytes is None:
        return None, None
    limit_bytes = _cgroup_memory_limit_bytes()
    if limit_bytes is None or limit_bytes >= machine_bytes:
        return _gib_to_one_decimal(machine_bytes), None
    return _gib_to_one_decimal(limit_bytes), _gib_to_one_decimal(machine_bytes)

async def _read_windows_ram_gb() -> float | None:
    system_call_bytes = _windows_total_ram_bytes()
    if system_call_bytes:
        return _gib_to_one_decimal(system_call_bytes)
    code, out = await _run(["powershell", "-NoProfile", "-Command",
                              "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"],
                             timeout=_POWERSHELL_TIMEOUT_SECONDS)
    return _gib_to_one_decimal(int(out.strip())) if code == 0 and out.strip().isdigit() else None

async def _read_total_ram_gb() -> tuple[float | None, float | None]:
    if _SYSTEM == "Linux":
        return _read_linux_ram_gb()
    if _SYSTEM == "Darwin":
        code, out = await _run(["sysctl", "-n", "hw.memsize"])
        return (_gib_to_one_decimal(int(out.strip())) if code == 0 and out.strip().isdigit() else None), None
    if _SYSTEM == "Windows":
        return await _read_windows_ram_gb(), None
    return None, None

def _gpu(name: str, vendor: str, vram_gb: float | None = None, vram_free_gb: float | None = None,
         integrated: bool = False, unified: bool = False) -> dict:
    return {"name": name, "vendor": vendor, "vram_gb": vram_gb, "vram_free_gb": vram_free_gb,
            "integrated": integrated, "unified": unified}

def _is_executable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)

def _nvidia_smi_command() -> str:
    if _installed("nvidia-smi") or not _is_executable(_WSL_NVIDIA_SMI):
        return "nvidia-smi"
    return _WSL_NVIDIA_SMI

def _nvidia_smi_available() -> bool:
    return _installed("nvidia-smi") or _is_executable(_WSL_NVIDIA_SMI)

def _is_sized(gpu: dict) -> bool:
    return bool(gpu["vram_gb"]) and not gpu["integrated"]

def _nvidia_smi_failed_message() -> str:
    return ("nvidia-smi is installed but did not answer (the NVIDIA driver may not be loaded, or the card "
            "was too slow to wake), so the GPU is not counted")

def _nvidia_smi_missing_message() -> str:
    return "an NVIDIA GPU is present but nvidia-smi is not installed, so its memory cannot be read"

def _nvidia_memory_gb(mebibytes: str | None) -> float | None:
    return round(int(mebibytes) / 1024, 1) if mebibytes else None

async def _read_nvidia_gpus() -> tuple[list[dict], str | None]:
    command = _nvidia_smi_command()
    (code, memory_text), (_, name_text) = await asyncio.gather(
        _run([command, "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
             timeout=_GPU_QUERY_TIMEOUT_SECONDS),
        _run([command, "--query-gpu=name", "--format=csv,noheader"], timeout=_GPU_QUERY_TIMEOUT_SECONDS),
    )
    if code != 0:
        return [], _nvidia_smi_failed_message() if _nvidia_smi_available() else None
    names = [line.strip() for line in name_text.splitlines() if line.strip()]
    rows = [line for line in memory_text.splitlines() if line.strip()][:_MAX_GPU_CARDS]
    cards = []
    for index, row in enumerate(rows):
        match = re.match(r"\s*(\d+)\s*(?:,\s*(\d+))?", row)
        total, free = match.groups() if match else (None, None)
        name = names[index] if index < len(names) else "NVIDIA GPU"
        cards.append(_gpu(name, "NVIDIA", _nvidia_memory_gb(total), _nvidia_memory_gb(free)))
    return cards, None

async def _read_pci_display_names() -> dict:
    code, text = await _run(["lspci", "-mm", "-nn"])
    if code != 0:
        return {}
    names = {}
    for line in text.splitlines():
        fields = re.findall(r'"([^"]*)"', line)
        if len(fields) < 3 or not re.search(r"\[03[0-9a-f]{2}\]", fields[0]):
            continue
        vendor_id = re.search(r"\[([0-9a-fA-F]{4})\]\s*$", fields[1])
        device_id = re.search(r"\[([0-9a-fA-F]{4})\]\s*$", fields[2])
        if vendor_id and device_id:
            names[(vendor_id.group(1).lower(), device_id.group(1).lower())] = (
                re.sub(r"\s*\[[0-9a-fA-F]{4}\]\s*$", "", fields[2]))
    return names

def _read_sysfs_bytes(path: str) -> int | None:
    text = _read_file(path)
    return int(text.strip()) if text and text.strip().isdigit() else None

def _amd_card_is_integrated(device_id: str, name: str, total_bytes: int) -> bool:
    if device_id in _AMD_APU_DEVICE_IDS:
        return True
    if not _UNNAMED_AMD_CARD.search(name):
        return bool(_AMD_APU_NAME.search(name))
    return total_bytes / _GIB <= _UNIDENTIFIED_APU_MAX_RESERVE_GB

def _amd_card_without_memory_size_is_integrated(device_id: str, name: str) -> bool:
    return device_id in _AMD_APU_DEVICE_IDS or bool(_AMD_APU_NAME.search(name))

def _amd_card(name: str, device_id: str, device_path: str) -> dict:
    total = _read_sysfs_bytes(f"{device_path}/mem_info_vram_total")
    if total is None:
        return _gpu(name, "AMD", integrated=_amd_card_without_memory_size_is_integrated(device_id, name))
    if _amd_card_is_integrated(device_id, name, total):
        return _gpu(name, "AMD", integrated=True)
    used = _read_sysfs_bytes(f"{device_path}/mem_info_vram_used")
    free = _gib_to_one_decimal(total - used) if used is not None else None
    return _gpu(name, "AMD", _gib_to_one_decimal(total), free)

def _pci_slot(device_path: str) -> str | None:
    match = re.search(r"^PCI_SLOT_NAME=(\S+)", _read_file(f"{device_path}/uevent") or "", re.MULTILINE)
    return match.group(1) if match else None

def _intel_is_integrated(device_path: str) -> bool:
    slot = _pci_slot(device_path)
    if slot is not None:
        return slot == _INTEL_INTEGRATED_SLOT
    card_path = posixpath.dirname(device_path)
    return _read_file(f"{card_path}/lmem_total_bytes") is None

def _drm_card(vendor: str, device_id: str, name: str, device_path: str) -> dict:
    if vendor == "AMD":
        return _amd_card(name, device_id, device_path)
    if vendor == "Intel":
        return _gpu(name, vendor, integrated=_intel_is_integrated(device_path))
    return _gpu(name, vendor)

def _device_nodes(directory: str, prefix: str) -> list[str]:
    return [entry for entry in _list_dir(directory) if entry.startswith(prefix)]

def _in_container(root: str = "/") -> bool:
    if any(os.path.exists(posixpath.join(root, marker)) for marker in _CONTAINER_MARKER_FILES):
        return True
    if "container=" in (_read_file(posixpath.join(root, _INIT_ENVIRON)) or ""):
        return True
    if _LXCFS_PROC_MOUNT.search(_read_file(posixpath.join(root, "proc/self/mountinfo")) or ""):
        return True
    if _LXC_CGROUP_PATH.search(_read_file(posixpath.join(root, "proc/1/cgroup")) or ""):
        return True
    return bool(_REMAPPED_ROOT_UID.search(_read_file(posixpath.join(root, "proc/self/uid_map")) or ""))

def _device_numbers(path: str) -> tuple[int, int] | None:
    try:
        number = os.stat(path).st_rdev
    except OSError:
        return None
    return os.major(number), os.minor(number)

def _visible_render_numbers() -> set[tuple[int, int]]:
    paths = (f"{_DEV_DRI_ROOT}/{node}" for node in _device_nodes(_DEV_DRI_ROOT, "renderD"))
    return {numbers for numbers in map(_device_numbers, paths) if numbers is not None}

def _sysfs_device_numbers(node_path: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"\s*(\d+):(\d+)\s*", _read_file(f"{node_path}/dev") or "")
    return (int(match.group(1)), int(match.group(2))) if match else None

def _render_node_is_visible(device_path: str) -> bool:
    visible_names = set(_device_nodes(_DEV_DRI_ROOT, "renderD"))
    visible_numbers = _visible_render_numbers()
    for node in _device_nodes(f"{device_path}/drm", "renderD"):
        if node in visible_names or _sysfs_device_numbers(f"{device_path}/drm/{node}") in visible_numbers:
            return True
    return False

def _drm_card_is_reachable(vendor: str, device_path: str) -> bool:
    if vendor == "NVIDIA":
        return bool(_device_nodes(_DEV_ROOT, "nvidia"))
    if vendor == "AMD":
        return _render_node_is_visible(device_path) and bool(_device_nodes(_DEV_ROOT, "kfd"))
    return _render_node_is_visible(device_path)

async def _read_drm_gpus() -> list[dict]:
    present = []
    for entry in sorted(_list_dir(_DRM_ROOT)):
        if not re.fullmatch(r"card\d+", entry):
            continue
        device_path = f"{_DRM_ROOT}/{entry}/device"
        vendor_id = (_read_file(f"{device_path}/vendor") or "").strip().lower()
        if vendor_id in _PCI_VENDORS:
            device_id = (_read_file(f"{device_path}/device") or "").strip().lower()
            present.append((_PCI_VENDORS[vendor_id], vendor_id, device_id, device_path))
    if _in_container():
        present = [card for card in present if _drm_card_is_reachable(card[0], card[3])]
    if not present:
        return []
    display_names = await _read_pci_display_names()
    cards = []
    for vendor, vendor_id, device_id, device_path in present:
        known = display_names.get((vendor_id[2:], device_id[2:]))
        name = f"{vendor} {known}" if known else f"{vendor} GPU (device {device_id})"
        cards.append(_drm_card(vendor, device_id, name, device_path))
    return cards

def _windows_adapter_vendor(adapter: dict) -> str | None:
    pnp_id = str(adapter.get("PNPDeviceID") or "").upper()
    return next((label for tag, label in _WINDOWS_PCI_VENDORS.items() if tag in pnp_id), None)

async def _read_windows_gpus() -> list[dict]:
    code, out = await _run(["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_VideoController | Select-Object Name,PNPDeviceID | ConvertTo-Json"],
        timeout=_POWERSHELL_TIMEOUT_SECONDS)
    if code != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    adapters = data if isinstance(data, list) else [data]
    cards = []
    for adapter in adapters:
        vendor = _windows_adapter_vendor(adapter) if isinstance(adapter, dict) else None
        if vendor is None:
            continue
        name = str(adapter.get("Name") or "").strip() or f"{vendor} GPU"
        cards.append(_gpu(name, vendor, integrated=vendor == "Intel" and not _INTEL_ARC_CARD_NAME.search(name)))
    return cards

async def _read_apple_silicon_gpus() -> list[dict]:
    code, out = await _run(["sysctl", "-n", "hw.optional.arm64"])
    if code != 0 or out.strip() != "1":
        return []
    code, brand = await _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    chip = brand.strip() if code == 0 and brand.strip() else "Apple Silicon"
    return [_gpu(f"{chip} GPU", "Apple", integrated=True, unified=True)]

async def _read_platform_gpus() -> list[dict]:
    if _SYSTEM == "Linux":
        return await _read_drm_gpus()
    if _SYSTEM == "Windows":
        return await _read_windows_gpus()
    if _SYSTEM == "Darwin":
        return await _read_apple_silicon_gpus()
    return []

async def _read_gpus() -> tuple[list[dict], str | None]:
    (nvidia_cards, issue), platform_cards = await asyncio.gather(_read_nvidia_gpus(), _read_platform_gpus())
    unseen_nvidia = [g for g in platform_cards if g["vendor"] == "NVIDIA"]
    others = [g for g in platform_cards if g["vendor"] != "NVIDIA"]
    if nvidia_cards:
        return (nvidia_cards + others)[:_MAX_GPU_CARDS], None
    if unseen_nvidia and issue is None:
        issue = _nvidia_smi_missing_message()
    return (unseen_nvidia + others)[:_MAX_GPU_CARDS], issue

async def _read_cpu_info() -> dict:
    info = {"model": None, "cores": None, "max_mhz": None}
    if _SYSTEM == "Linux":
        info = await _read_cpu_info_linux(info)
    elif _SYSTEM == "Darwin":
        info = await _read_cpu_info_macos(info)
    elif _SYSTEM == "Windows":
        info = await _read_cpu_info_windows(info)
    if info["cores"] is None:
        info["cores"] = os.cpu_count()
    info["cores"] = _limit_cores(info["cores"])
    return info

async def _read_cpu_info_linux(info: dict) -> dict:
    code, text = await _run(["lscpu"])
    if code == 0:
        for line in text.splitlines():
            if line.startswith("Model name:"):
                info["model"] = line.split(":", 1)[1].strip()
            elif line.startswith("CPU(s):"):
                try:
                    info["cores"] = int(line.split(":", 1)[1].strip())
                except ValueError:
                    logger.debug("lscpu gave a CPU count that is not a number: %s", line)
            elif line.startswith("CPU max MHz:"):
                try:
                    info["max_mhz"] = round(float(line.split(":", 1)[1].strip()))
                except ValueError:
                    logger.debug("lscpu gave a max speed that is not a number: %s", line)
        if info["model"]:
            return info

    try:
        with open("/proc/cpuinfo") as f:
            text = f.read()
        names = re.findall(r"^model name\s*:\s*(.+)$", text, re.MULTILINE)
        if names:
            info["model"] = names[0].strip()
            info["cores"] = len(names)
        speeds = re.findall(r"^cpu MHz\s*:\s*([\d.]+)$", text, re.MULTILINE)
        if speeds:
            info["max_mhz"] = round(max(float(s) for s in speeds))
    except OSError as error:
        logger.warning("could not read CPU details from /proc/cpuinfo: %s", error)
    return info

async def _read_cpu_info_macos(info: dict) -> dict:
    code, out = await _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    if code == 0 and out.strip():
        info["model"] = out.strip()

    code, out = await _run(["sysctl", "-n", "hw.logicalcpu"])
    if code == 0 and out.strip().isdigit():
        info["cores"] = int(out.strip())

    code, out = await _run(["sysctl", "-n", "hw.cpufrequency_max"])
    if code == 0 and out.strip().isdigit():
        info["max_mhz"] = round(int(out.strip()) / 1_000_000)
    return info

async def _read_cpu_info_windows(info: dict) -> dict:
    code, out = await _run(["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Processor | Select-Object -First 1 Name,MaxClockSpeed,NumberOfLogicalProcessors | ConvertTo-Json"],
        timeout=_POWERSHELL_TIMEOUT_SECONDS)
    if code != 0 or not out.strip():
        return info
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return info
    info["model"] = (data.get("Name") or "").strip() or None
    info["cores"] = data.get("NumberOfLogicalProcessors")
    info["max_mhz"] = data.get("MaxClockSpeed")
    return info

async def _read_ram_info() -> dict:
    info = {"type": None, "speed_mts": None}
    if _SYSTEM == "Linux":
        return await _read_ram_info_linux(info)
    if _SYSTEM == "Darwin":
        return await _read_ram_info_macos(info)
    if _SYSTEM == "Windows":
        return await _read_ram_info_windows(info)
    return info

async def _read_ram_info_linux(info: dict) -> dict:
    code, text = await _run(["dmidecode", "-t", "memory"])
    if code != 0:
        return info
    for block in text.split("Memory Device"):
        type_match = re.search(r"^\s*Type:\s*(\S+)", block, re.MULTILINE)
        speed_match = (re.search(r"^\s*Configured (?:Memory|Clock) Speed:\s*(\d+)\s*(?:MT/s|MHz)", block, re.MULTILINE)
                       or re.search(r"^\s*Speed:\s*(\d+)\s*(?:MT/s|MHz)", block, re.MULTILINE))
        if type_match and speed_match and type_match.group(1) not in ("Unknown", "None"):
            info["type"] = type_match.group(1)
            info["speed_mts"] = int(speed_match.group(1))
            break
    return info

async def _read_ram_info_macos(info: dict) -> dict:
    code, text = await _run(["system_profiler", "SPMemoryDataType"], timeout=10.0)
    if code != 0:
        return info
    type_match = re.search(r"^\s*Type:\s*(\S+)", text, re.MULTILINE)
    speed_match = re.search(r"^\s*Speed:\s*([\d.]+)\s*MHz", text, re.MULTILINE)
    if type_match:
        info["type"] = type_match.group(1)
    if speed_match:
        info["speed_mts"] = round(float(speed_match.group(1)))
    return info

async def _read_ram_info_windows(info: dict) -> dict:
    code, out = await _run(["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_PhysicalMemory | Select-Object -First 1 Speed,SMBIOSMemoryType | ConvertTo-Json"],
        timeout=_POWERSHELL_TIMEOUT_SECONDS)
    if code != 0 or not out.strip():
        return info
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return info
    info["speed_mts"] = data.get("Speed")
    info["type"] = _SMBIOS_MEMORY_TYPES.get(data.get("SMBIOSMemoryType"))
    return info

def _ram_speed_unavailable_hint() -> str:
    if _SYSTEM == "Linux" and _installed("dmidecode"):
        return ("dmidecode is installed but could not read the memory details: it needs root, and a "
                "container or virtual machine usually cannot reach the hardware tables")
    if _SYSTEM == "Linux":
        return ("install dmidecode - `sudo apt install dmidecode` (Debian/Ubuntu) or "
                "`sudo dnf install dmidecode` (Fedora) - and note the app itself would need to run "
                "as root to actually read it, which this doesn't do automatically")
    if _SYSTEM == "Darwin":
        return "unexpected on macOS - this doesn't normally need elevated permissions; system_profiler may have returned an unfamiliar format"
    if _SYSTEM == "Windows":
        return "unexpected on Windows - this doesn't normally need admin rights; the WMI query may have returned an unfamiliar format"
    return "not supported on this OS"

def _card_summary(cards: list[dict]) -> str:
    names = [card["name"] for card in cards]
    unique = list(dict.fromkeys(names))
    if len(unique) == 1 and len(names) > 1:
        return f"{len(names)} x {unique[0]}"
    return ", ".join(unique)

def _model_pool(gpus: list[dict]) -> list[dict]:
    pools: dict[str, list[dict]] = {}
    for gpu in gpus:
        if _is_sized(gpu):
            pools.setdefault(gpu["vendor"], []).append(gpu)
    if not pools:
        return []
    return max(pools.values(), key=lambda cards: sum(card["vram_gb"] for card in cards))

def _gpu_inference_note(cards: list[dict], vram_gb: float, vram_free_gb: float | None) -> str:
    note = (f"GPU inference ({_card_summary(cards)}) - a model that fits comfortably in VRAM should run smoothly; "
            f"exact speed depends on your GPU's own compute throughput, which isn't estimated here.")
    if len(cards) > 1:
        note += (" A model larger than one card is split across the cards, which is slower than the same "
                 "model on a single card with enough VRAM.")
    if vram_free_gb is not None and vram_free_gb < vram_gb * _LOW_FREE_VRAM_SHARE:
        note += (f" Only {vram_free_gb} GB of the {vram_gb} GB of VRAM is free right now because other programs "
                 f"are using it; a model larger than the free part will not stay on the GPU.")
    return note

def _unified_memory_note(chip: str, ram_info: dict) -> str:
    memory = f" Memory: {ram_info['type']}." if ram_info["type"] else ""
    return (f"Apple Silicon ({chip}) - the GPU runs models through Metal from the same unified memory as the "
            f"CPU, so the budget is the share of that memory macOS lets the GPU use, not all of it. Speed is set "
            f"by the chip's memory bandwidth, which isn't read here.{memory}")

def _cpu_inference_note(ram_info: dict) -> str:
    if ram_info["speed_mts"]:
        return (f"CPU/unified-memory inference - throughput is largely RAM-bandwidth-bound. "
                f"{ram_info['type'] or 'RAM'} at {ram_info['speed_mts']} MT/s gives a rough sense of that ceiling; "
                f"a discrete GPU would be meaningfully faster for any of these model sizes.")
    return (f"CPU/unified-memory inference - throughput is largely RAM-bandwidth-bound (couldn't detect your "
            f"RAM speed here: {_ram_speed_unavailable_hint()}); a discrete GPU would be meaningfully faster "
            f"for any of these model sizes.")

def _unused_gpu_notes(gpus: list[dict], pool: list[dict]) -> str:
    integrated = [g for g in gpus if g["integrated"]]
    unsized = [g for g in gpus if not g["integrated"] and not g["vram_gb"]]
    other_vendors = [g for g in gpus if _is_sized(g) and g not in pool]
    notes = ""
    if other_vendors:
        notes += (f" Not counted: {_card_summary(other_vendors)}. A model runs on one vendor's cards only, so "
                  f"the budget uses the largest pool ({pool[0]['vendor']}), and memory is not added across vendors.")
    if integrated:
        notes += (f" The integrated GPU ({_card_summary(integrated)}) shares system RAM and Ollama does not "
                  f"normally use it, so models run on the CPU.")
    if unsized:
        notes += (f" A GPU was found ({_card_summary(unsized)}) but its memory size could not be read, so models "
                  f"are sized by system RAM and the real limit may differ.")
    return notes

def _speed_note(gpus: list[dict], vram_gb: float | None, vram_free_gb: float | None,
                ram_info: dict, gpu_issue: str | None) -> str:
    pool = _model_pool(gpus)
    unified = next((g for g in gpus if g["unified"]), None)
    if vram_gb:
        note = _gpu_inference_note(pool, vram_gb, vram_free_gb) + _unused_gpu_notes(gpus, pool)
    elif unified:
        note = _unified_memory_note(unified["name"].removesuffix(" GPU"), ram_info)
    else:
        note = _cpu_inference_note(ram_info) + _unused_gpu_notes(gpus, pool)
    return f"{note} {gpu_issue}." if gpu_issue else note

def _apple_gpu_budget_gb(ram_gb: float) -> float:
    share = _LARGE_APPLE_GPU_SHARE if ram_gb > _LARGE_APPLE_RAM_GB else _SMALL_APPLE_GPU_SHARE
    return max(ram_gb * share - _VRAM_RESERVE_GB, 0)

def _sized_budget(ram_gb: float | None, vram_gb: float | None, unified: bool) -> tuple[float, str]:
    if vram_gb:
        return max(vram_gb - _VRAM_RESERVE_GB, 0), "gpu"
    if ram_gb and unified:
        return _apple_gpu_budget_gb(ram_gb), "unified"
    if ram_gb:
        return max(ram_gb - _RAM_RESERVE_GB, 0), "cpu"
    return 0, "unknown"

def _total_free_vram_gb(sized: list[dict]) -> float | None:
    if not sized or any(g["vram_free_gb"] is None for g in sized):
        return None
    return round(sum(g["vram_free_gb"] for g in sized), 1)

async def probe() -> dict:
    (ram_gb, machine_ram_gb), (gpus, gpu_issue), cpu_info, ram_info = await asyncio.gather(
        _read_total_ram_gb(), _read_gpus(), _read_cpu_info(), _read_ram_info())

    sized = _model_pool(gpus)
    vram_gb = round(sum(g["vram_gb"] for g in sized), 1) if sized else None
    vram_free_gb = _total_free_vram_gb(sized)
    unified = any(g["unified"] for g in gpus)
    budget, basis = _sized_budget(ram_gb, vram_gb, unified)

    recommended = [name for name, size_gb in CANDIDATE_MODELS if size_gb <= budget]
    if not recommended and CANDIDATE_MODELS:
        recommended = [CANDIDATE_MODELS[0][0]]

    return {
        "ram_gb": ram_gb,
        "machine_ram_gb": machine_ram_gb,
        "vram_gb": vram_gb,
        "vram_free_gb": vram_free_gb,
        "gpu_name": ", ".join(dict.fromkeys(g["name"] for g in gpus)) or None,
        "gpus": gpus,
        "gpu_count": len(gpus),
        "gpu_issue": gpu_issue,
        "unified_memory": unified,
        "cpu_model": cpu_info["model"],
        "cpu_cores": cpu_info["cores"],
        "cpu_max_mhz": cpu_info["max_mhz"],
        "ram_type": ram_info["type"],
        "ram_speed_mts": ram_info["speed_mts"],
        "basis": basis,
        "budget_gb": round(budget, 1),
        "speed_note": _speed_note(gpus, vram_gb, vram_free_gb, ram_info, gpu_issue),
        "recommended": recommended,
        "all_candidates": [{"name": n, "size_gb": s, "fits": s <= budget} for n, s in CANDIDATE_MODELS],
    }
