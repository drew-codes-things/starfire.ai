import asyncio
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest

import hardware_probe
from measured_time import HELD_SECONDS, answers_within, slowness, starting_a_program

GIB_IN_KIB = 1024 * 1024
LSCPU = "Architecture: x86_64\nCPU(s): 16\nModel name: AMD Ryzen 7 5800X 8-Core Processor\nCPU max MHz: 4850.1953\n"
DMIDECODE = (
    "Memory Device\n\tSize: No Module Installed\n\tType: Unknown\n\tSpeed: Unknown\n"
    "Memory Device\n\tSize: 16 GB\n\tType: DDR4\n\tSpeed: 3200 MT/s\n"
)


LSPCI_TIGER_LAKE = (
    '00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" '
    '"Tiger Lake-LP GT2 [UHD Graphics G4] [9a78]" -r01 -p00 "ASUSTeK Computer Inc. [1043]" "Device [1c22]"\n'
)
LSPCI_NAVI_21 = (
    '0b:00.0 "VGA compatible controller [0300]" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" '
    '"Navi 21 [Radeon RX 6800/6800 XT / 6900 XT] [73bf]" -rc1 -p00 "Sapphire Technology Limited [1da2]" "Device [e438]"\n'
)
LSPCI_COFFEE_LAKE_AND_RTX = (
    '00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" "CoffeeLake-S GT2 [UHD Graphics 630] [3e92]" -p00 "" ""\n'
    '01:00.0 "VGA compatible controller [0300]" "NVIDIA Corporation [10de]" "GA106 [GeForce RTX 3060 Lite Hash Rate] [2504]" -ra1 -p00 "" ""\n'
)


def drm_card(files, number, vendor, device, **extra):
    base = f"/sys/class/drm/card{number}/device"
    files[f"{base}/vendor"] = f"{vendor}\n"
    files[f"{base}/device"] = f"{device}\n"
    for name, value in extra.items():
        files[f"{base}/{name}"] = f"{value}\n"


@pytest.fixture
def machine(monkeypatch):
    commands = {}
    files = {}

    async def fake_run(cmd, timeout=5.0):
        reply = commands.get(cmd[0])
        if reply is None:
            return -1, ""
        return reply(cmd) if callable(reply) else reply

    real_open = open

    def fake_open(path, *args, **kwargs):
        if path in files:
            return io.StringIO(files[path])
        if path.startswith(("/proc/", "/sys/")):
            raise FileNotFoundError(path)
        return real_open(path, *args, **kwargs)

    def fake_list_dir(path):
        prefix = path.rstrip("/") + "/"
        return sorted({name[len(prefix):].split("/")[0] for name in files if name.startswith(prefix)})

    def install(system):
        monkeypatch.setattr(hardware_probe, "_SYSTEM", system)
        monkeypatch.setattr(hardware_probe, "_run", fake_run)
        monkeypatch.setattr(hardware_probe, "_list_dir", fake_list_dir, raising=False)
        monkeypatch.setattr(hardware_probe, "_installed", lambda command: command in commands, raising=False)
        monkeypatch.setattr(hardware_probe, "_windows_total_ram_bytes", lambda: None, raising=False)
        monkeypatch.setattr(hardware_probe, "_in_container", lambda: False, raising=False)
        monkeypatch.setattr(hardware_probe, "_is_executable", lambda path: False, raising=False)
        monkeypatch.setattr(hardware_probe, "_affinity_count", lambda: None, raising=False)
        monkeypatch.setattr(hardware_probe, "open", fake_open, raising=False)
        return commands, files
    return install


def nvidia(memory_mib, names, free_mib=None):
    def answer(cmd):
        if cmd[1].startswith("--query-gpu=memory.total"):
            rows = [str(m) if free_mib is None else f"{m}, {f}" for m, f in zip(memory_mib, free_mib or memory_mib)]
            return 0, "\n".join(rows) + "\n"
        return 0, "\n".join(names) + "\n"
    return answer


def probe():
    return asyncio.run(hardware_probe.probe())


def fitting(budget):
    return [name for name, size in hardware_probe.CANDIDATE_MODELS if size <= budget]


def test_a_linux_box_with_an_nvidia_card_is_sized_by_its_vram(machine):
    commands, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {32 * GIB_IN_KIB} kB\nMemFree: 1 kB\n"
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"])
    commands["lscpu"] = (0, LSCPU)
    commands["dmidecode"] = (0, DMIDECODE)
    result = probe()
    assert (result["ram_gb"], result["vram_gb"], result["basis"], result["budget_gb"]) == (32.0, 12.0, "gpu", 11.0)
    assert result["gpu_name"] == "NVIDIA GeForce RTX 3060"
    assert (result["cpu_model"], result["cpu_cores"], result["cpu_max_mhz"]) == ("AMD Ryzen 7 5800X 8-Core Processor", 16, 4850)
    assert (result["ram_type"], result["ram_speed_mts"]) == ("DDR4", 3200)
    assert result["recommended"] == fitting(11.0)
    assert "qwen2.5-coder:32b" not in result["recommended"]
    assert "(NVIDIA GeForce RTX 3060)" in result["speed_note"]
    assert all(c["fits"] == (c["size_gb"] <= 11.0) for c in result["all_candidates"])


def test_two_cards_add_their_vram_and_a_repeated_name_is_shown_once(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([24576, 24576], ["NVIDIA RTX 3090", "NVIDIA RTX 3090"])
    result = probe()
    assert (result["vram_gb"], result["gpu_name"], result["budget_gb"]) == (48.0, "NVIDIA RTX 3090", 47.0)
    assert "llama3.1:70b" in result["recommended"]


def test_an_intel_mac_without_nvidia_is_sized_by_its_memory_and_says_it_is_bandwidth_bound(machine):
    commands, _ = machine("Darwin")
    sysctl = {"hw.memsize": str(16 * 1024 ** 3), "machdep.cpu.brand_string": "Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz",
              "hw.logicalcpu": "12", "hw.cpufrequency_max": "4500000000"}
    commands["sysctl"] = lambda cmd: (0, sysctl[cmd[2]] + "\n") if cmd[2] in sysctl else (1, "")
    commands["system_profiler"] = (0, "Memory:\n\n      Type: DDR4\n      Speed: 2667 MHz\n")
    result = probe()
    assert (result["ram_gb"], result["vram_gb"], result["basis"], result["budget_gb"]) == (16.0, None, "cpu", 13.0)
    assert (result["cpu_model"], result["cpu_cores"], result["cpu_max_mhz"]) == ("Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz", 12, 4500)
    assert "DDR4 at 2667 MT/s" in result["speed_note"]
    assert result["recommended"] == fitting(13.0)


def test_a_windows_pc_reads_its_cpu_and_memory_from_powershell(machine):
    commands, _ = machine("Windows")

    def powershell(cmd):
        script = cmd[-1]
        if "Win32_ComputerSystem" in script:
            return 0, str(64 * 1024 ** 3)
        if "Win32_Processor" in script:
            return 0, json.dumps({"Name": "Intel(R) Core(TM) i9-12900K ", "MaxClockSpeed": 3200, "NumberOfLogicalProcessors": 24})
        return 0, json.dumps({"Speed": 4800, "SMBIOSMemoryType": 34})

    commands["powershell"] = powershell
    result = probe()
    assert (result["ram_gb"], result["basis"]) == (64.0, "cpu")
    assert (result["cpu_model"], result["cpu_cores"], result["cpu_max_mhz"]) == ("Intel(R) Core(TM) i9-12900K", 24, 3200)
    assert (result["ram_type"], result["ram_speed_mts"]) == ("DDR5", 4800)


def test_a_windows_pc_whose_powershell_answers_garbage_still_gets_a_result(machine):
    commands, _ = machine("Windows")
    commands["powershell"] = lambda cmd: (0, "not json at all")
    result = probe()
    assert (result["ram_gb"], result["cpu_model"], result["ram_type"]) == (None, None, None)
    assert result["basis"] == "unknown"


def test_linux_without_lscpu_or_dmidecode_falls_back_to_proc_and_says_how_to_get_ram_speed(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {8 * GIB_IN_KIB} kB\n"
    files["/proc/cpuinfo"] = "".join(f"processor : {n}\nmodel name : Intel Celeron N4020\ncpu MHz : {1100 + n}.0\n\n" for n in range(2))
    result = probe()
    assert (result["cpu_model"], result["cpu_cores"], result["cpu_max_mhz"]) == ("Intel Celeron N4020", 2, 1101)
    assert (result["basis"], result["budget_gb"]) == ("cpu", 5.0)
    assert "install dmidecode" in result["speed_note"]


def test_a_machine_nothing_can_be_learned_about_still_gets_the_smallest_model(machine):
    machine("Plan 9")
    result = probe()
    assert (result["ram_gb"], result["vram_gb"], result["basis"], result["budget_gb"]) == (None, None, "unknown", 0)
    assert result["recommended"] == [hardware_probe.CANDIDATE_MODELS[0][0]]
    assert "not supported on this OS" in result["speed_note"]
    assert not any(c["fits"] for c in result["all_candidates"])


def test_a_command_that_is_not_installed_reads_as_unavailable():
    assert asyncio.run(hardware_probe._run(["starfire-no-such-command-here"])) == (-1, "")


def test_a_command_that_answers_is_read():
    code, out = asyncio.run(hardware_probe._run([sys.executable, "-c", "print('12288')"]))
    assert (code, out.strip()) == (0, "12288")


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="reads process state from /proc")
def test_a_command_that_hangs_is_stopped_at_the_time_limit(tmp_path):
    pid_file = tmp_path / "pid"
    hang = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
    assert asyncio.run(hardware_probe._run([sys.executable, "-c", hang], timeout=slowness(starting_a_program))) == (-1, "")
    pid = int(pid_file.read_text())
    time.sleep(0.2)
    try:
        os.kill(pid, 0)
        with open(f"/proc/{pid}/stat") as f:
            running = f.read().split(") ", 1)[1][0] != "Z"
    except ProcessLookupError:
        running = False
    if running:
        os.kill(pid, 9)
    assert not running, "the command kept running after the time limit"


def limited_by_cgroup(files, own_cgroup, limits):
    files["/proc/self/cgroup"] = own_cgroup
    for path, value in limits.items():
        files[path] = f"{value}\n"


def test_a_container_limited_to_4_gb_reports_4_gb_not_the_hosts_ram(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {32 * GIB_IN_KIB} kB\n"
    limited_by_cgroup(files, "0::/\n", {"/sys/fs/cgroup/memory.max": 4 * 1024 ** 3})
    result = probe()
    assert (result["ram_gb"], result["machine_ram_gb"], result["budget_gb"]) == (4.0, 32.0, 1.0)


def test_a_service_limit_on_a_parent_group_applies_to_the_service(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {32 * GIB_IN_KIB} kB\n"
    limited_by_cgroup(files, "0::/system.slice/starfire.service\n", {
        "/sys/fs/cgroup/system.slice/starfire.service/memory.max": "max",
        "/sys/fs/cgroup/system.slice/memory.max": 2 * 1024 ** 3,
        "/sys/fs/cgroup/memory.max": "max",
    })
    assert probe()["ram_gb"] == 2.0


def test_a_cgroup_v1_container_limit_is_read_and_an_unlimited_value_is_ignored(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {16 * GIB_IN_KIB} kB\n"
    limited_by_cgroup(files, "4:memory:/docker/abc\n1:name=systemd:/docker/abc\n", {
        "/sys/fs/cgroup/memory/docker/abc/memory.limit_in_bytes": 1024 ** 3,
        "/sys/fs/cgroup/memory/docker/memory.limit_in_bytes": 9223372036854771712,
    })
    assert probe()["ram_gb"] == 1.0
    limited_by_cgroup(files, "4:memory:/docker/abc\n", {
        "/sys/fs/cgroup/memory/docker/abc/memory.limit_in_bytes": 9223372036854771712,
    })
    result = probe()
    assert (result["ram_gb"], result["machine_ram_gb"]) == (16.0, None)


def test_a_cgroup_limit_above_the_machines_ram_changes_nothing(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {8 * GIB_IN_KIB} kB\n"
    limited_by_cgroup(files, "0::/\n", {"/sys/fs/cgroup/memory.max": 64 * 1024 ** 3})
    result = probe()
    assert (result["ram_gb"], result["machine_ram_gb"]) == (8.0, None)


def test_commands_are_run_with_the_english_locale_so_their_labels_can_be_parsed():
    code, out = asyncio.run(hardware_probe._run(
        [sys.executable, "-c", "import os; print(os.environ.get('LC_ALL'), os.environ.get('LANG'))"]))
    assert (code, out.split()) == (0, ["C", "C"])


def test_each_card_is_listed_with_its_own_memory_and_free_memory(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288, 8192], ["NVIDIA GeForce RTX 3060", "NVIDIA GeForce RTX 3070"], free_mib=[12000, 8000])
    result = probe()
    assert [(g["name"], g["vram_gb"]) for g in result["gpus"]] == [("NVIDIA GeForce RTX 3060", 12.0), ("NVIDIA GeForce RTX 3070", 8.0)]
    assert (result["gpu_count"], result["vram_gb"], result["vram_free_gb"]) == (2, 20.0, 19.5)
    assert "split across the cards" in result["speed_note"]


def test_two_identical_cards_are_counted_in_the_speed_note(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288, 12288], ["NVIDIA GeForce RTX 3060"] * 2)
    result = probe()
    assert result["gpu_count"] == 2
    assert "2 x NVIDIA GeForce RTX 3060" in result["speed_note"]


def test_a_card_mostly_used_by_other_programs_says_how_little_is_free(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"], free_mib=[2904])
    result = probe()
    assert (result["vram_gb"], result["vram_free_gb"]) == (12.0, 2.8)
    assert "2.8 GB of the 12.0 GB" in result["speed_note"]


def test_a_card_with_plenty_free_does_not_mention_free_memory(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"], free_mib=[11800])
    assert "free" not in probe()["speed_note"]


def test_nvidia_smi_that_is_installed_but_fails_is_reported_not_silently_ignored(machine):
    commands, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {16 * GIB_IN_KIB} kB\n"
    commands["nvidia-smi"] = (9, "")
    result = probe()
    assert (result["vram_gb"], result["basis"]) == (None, "cpu")
    assert "nvidia-smi is installed but did not answer" in result["gpu_issue"]
    assert result["gpu_issue"] in result["speed_note"]


def test_nvidia_smi_that_is_not_installed_is_not_an_issue(machine):
    machine("Linux")
    assert probe()["gpu_issue"] is None


def test_nvidia_smi_is_given_time_to_wake_a_sleeping_card(machine, monkeypatch):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"])
    timeouts = []
    inner = hardware_probe._run

    async def recording_run(cmd, timeout=5.0):
        timeouts.append((cmd[0], timeout))
        return await inner(cmd, timeout)

    monkeypatch.setattr(hardware_probe, "_run", recording_run)
    probe()
    assert all(timeout >= 15.0 for name, timeout in timeouts if name == "nvidia-smi")


COMMANDS_OF_A_LINUX_PROBE = 4


def test_slow_probes_run_side_by_side_not_one_after_another(machine, monkeypatch):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"])
    commands["lscpu"] = (0, LSCPU)
    commands["dmidecode"] = (0, DMIDECODE)
    inner = hardware_probe._run
    running, at_once = [], []

    async def slow_run(cmd, timeout=5.0):
        running.append(cmd)
        at_once.append(len(running))
        await asyncio.sleep(0.3)
        running.remove(cmd)
        return await inner(cmd, timeout)

    monkeypatch.setattr(hardware_probe, "_run", slow_run)
    probe()
    assert max(at_once) == len(at_once) == COMMANDS_OF_A_LINUX_PROBE


def test_an_amd_card_is_sized_by_the_video_memory_the_kernel_reports(machine):
    commands, files = machine("Linux")
    drm_card(files, 0, "0x1002", "0x73bf", mem_info_vram_total=17163091968, mem_info_vram_used=1073741824)
    commands["lspci"] = (0, LSPCI_NAVI_21)
    result = probe()
    assert (result["vram_gb"], result["vram_free_gb"], result["basis"]) == (16.0, 15.0, "gpu")
    assert result["gpu_name"] == "AMD Navi 21 [Radeon RX 6800/6800 XT / 6900 XT]"
    assert result["budget_gb"] == 15.0
    assert "GPU inference (AMD Navi 21" in result["speed_note"]


def test_an_amd_apu_with_a_small_video_carve_out_is_treated_as_sharing_system_ram(machine):
    commands, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {16 * GIB_IN_KIB} kB\n"
    drm_card(files, 0, "0x1002", "0x1638", mem_info_vram_total=536870912, mem_info_vram_used=1000)
    result = probe()
    assert (result["vram_gb"], result["basis"], result["budget_gb"]) == (None, "cpu", 13.0)
    assert result["gpus"][0]["integrated"] is True
    assert "integrated GPU" in result["speed_note"]


def test_an_intel_integrated_gpu_is_named_and_not_used_for_sizing(machine):
    commands, files = machine("Linux")
    files["/proc/meminfo"] = "MemTotal:       16066492 kB\n"
    drm_card(files, 0, "0x8086", "0x9a78")
    commands["lspci"] = (0, LSPCI_TIGER_LAKE)
    result = probe()
    assert result["gpu_name"] == "Intel Tiger Lake-LP GT2 [UHD Graphics G4]"
    assert (result["vram_gb"], result["basis"], result["gpu_count"]) == (None, "cpu", 1)
    assert result["gpus"][0]["integrated"] is True
    assert "Ollama does not normally use it" in result["speed_note"]


def test_a_gpu_without_lspci_is_named_from_its_ids(machine):
    _, files = machine("Linux")
    drm_card(files, 0, "0x8086", "0x3e92")
    assert probe()["gpu_name"] == "Intel GPU (device 0x3e92)"


def test_an_nvidia_card_the_driver_tools_cannot_see_is_listed_and_explained(machine):
    commands, files = machine("Linux")
    drm_card(files, 0, "0x10de", "0x2504")
    drm_card(files, 1, "0x8086", "0x3e92")
    commands["lspci"] = (0, LSPCI_COFFEE_LAKE_AND_RTX)
    result = probe()
    assert [g["name"] for g in result["gpus"]] == ["NVIDIA GA106 [GeForce RTX 3060 Lite Hash Rate]", "Intel CoffeeLake-S GT2 [UHD Graphics 630]"]
    assert result["vram_gb"] is None
    assert "nvidia-smi is not installed" in result["gpu_issue"]


def test_an_nvidia_card_seen_by_nvidia_smi_is_not_listed_twice_from_the_kernel(machine):
    commands, files = machine("Linux")
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"])
    drm_card(files, 0, "0x10de", "0x2504")
    drm_card(files, 1, "0x8086", "0x3e92")
    commands["lspci"] = (0, LSPCI_COFFEE_LAKE_AND_RTX)
    result = probe()
    assert [g["name"] for g in result["gpus"]] == ["NVIDIA GeForce RTX 3060", "Intel CoffeeLake-S GT2 [UHD Graphics 630]"]
    assert (result["vram_gb"], result["gpu_count"], result["gpu_issue"]) == (12.0, 2, None)


def test_display_hardware_that_cannot_run_models_is_ignored(machine):
    _, files = machine("Linux")
    drm_card(files, 0, "0x1af4", "0x1050")
    drm_card(files, 1, "0x1a03", "0x2000")
    files["/sys/class/drm/card0-Virtual-1/status"] = "connected\n"
    result = probe()
    assert (result["gpus"], result["gpu_name"], result["gpu_count"]) == ([], None, 0)


def test_a_machine_with_no_gpu_at_all_says_so_in_the_numbers(machine):
    _, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {8 * GIB_IN_KIB} kB\n"
    result = probe()
    assert (result["gpus"], result["gpu_name"], result["vram_gb"], result["basis"]) == ([], None, None, "cpu")


APPLE_SYSCTL = {"hw.memsize": str(16 * 1024 ** 3), "machdep.cpu.brand_string": "Apple M2 Pro", "hw.logicalcpu": "12",
                "hw.optional.arm64": "1"}


def apple_silicon_mac(machine, sysctl=None):
    commands, _ = machine("Darwin")
    table = sysctl or APPLE_SYSCTL
    commands["sysctl"] = lambda cmd: (0, table[cmd[2]] + "\n") if cmd[2] in table else (1, "")
    commands["system_profiler"] = (0, "Memory:\n\n      Memory: 16 GB\n      Type: LPDDR5\n      Manufacturer: Hynix\n")


def test_apple_silicon_is_sized_by_the_share_of_unified_memory_the_gpu_may_use(machine):
    apple_silicon_mac(machine)
    result = probe()
    assert (result["basis"], result["unified_memory"], result["vram_gb"]) == ("unified", True, None)
    assert result["budget_gb"] == 9.7
    assert result["recommended"] == fitting(9.7)
    assert result["gpu_name"] == "Apple M2 Pro GPU"
    assert result["gpus"][0]["integrated"] is True


def test_a_large_apple_silicon_mac_gets_a_larger_share(machine):
    apple_silicon_mac(machine, {**APPLE_SYSCTL, "hw.memsize": str(64 * 1024 ** 3)})
    assert probe()["budget_gb"] == 47.0


def test_apple_silicon_speed_note_does_not_ask_for_a_discrete_gpu_or_blame_permissions(machine):
    apple_silicon_mac(machine)
    note = probe()["speed_note"]
    assert "Metal" in note and "unified memory" in note and "LPDDR5" in note
    assert "discrete GPU" not in note
    assert "permissions" not in note


def test_an_intel_mac_is_not_taken_for_apple_silicon(machine):
    apple_silicon_mac(machine, {**APPLE_SYSCTL, "hw.optional.arm64": "0", "machdep.cpu.brand_string": "Intel(R) Core(TM) i5"})
    result = probe()
    assert (result["basis"], result["unified_memory"], result["gpus"]) == ("cpu", False, [])


def test_windows_reads_total_memory_without_starting_powershell_when_the_system_call_answers(machine, monkeypatch):
    commands, _ = machine("Windows")
    monkeypatch.setattr(hardware_probe, "_windows_total_ram_bytes", lambda: 16 * 1024 ** 3)
    asked = []

    def powershell(cmd):
        asked.append(cmd[-1])
        return -1, ""

    commands["powershell"] = powershell
    result = probe()
    assert (result["ram_gb"], result["basis"]) == (16.0, "cpu")
    assert not any("Win32_ComputerSystem" in script for script in asked)


def test_powershell_gets_time_to_start_on_a_slow_windows_pc(machine, monkeypatch):
    commands, _ = machine("Windows")
    timeouts = []
    inner = hardware_probe._run

    async def recording_run(cmd, timeout=5.0):
        timeouts.append((cmd[0], timeout))
        return await inner(cmd, timeout)

    monkeypatch.setattr(hardware_probe, "_run", recording_run)
    commands["powershell"] = (0, "{}")
    probe()
    assert timeouts and all(timeout >= 25.0 for name, timeout in timeouts if name == "powershell")


def test_a_windows_pc_with_an_amd_card_lists_it_without_a_memory_size_and_ignores_the_basic_adapter(machine):
    commands, _ = machine("Windows")
    adapters = [
        {"Name": "AMD Radeon RX 7800 XT", "PNPDeviceID": "PCI\\VEN_1002&DEV_747E&SUBSYS_0000"},
        {"Name": "Microsoft Basic Display Adapter", "PNPDeviceID": "ROOT\\BASICDISPLAY\\0000"},
    ]
    commands["powershell"] = lambda cmd: (0, json.dumps(adapters)) if "Win32_VideoController" in cmd[-1] else (-1, "")
    result = probe()
    assert [(g["name"], g["vram_gb"], g["integrated"]) for g in result["gpus"]] == [("AMD Radeon RX 7800 XT", None, False)]
    assert "memory size could not be read" in result["speed_note"]


def test_a_windows_pc_with_one_video_controller_answering_as_a_single_object_is_read(machine):
    commands, _ = machine("Windows")
    adapter = {"Name": "Intel(R) UHD Graphics 770", "PNPDeviceID": "PCI\\VEN_8086&DEV_4690"}
    commands["powershell"] = lambda cmd: (0, json.dumps(adapter)) if "Win32_VideoController" in cmd[-1] else (-1, "")
    result = probe()
    assert (result["gpu_name"], result["gpus"][0]["integrated"]) == ("Intel(R) UHD Graphics 770", True)


def test_a_windows_nvidia_card_is_taken_from_nvidia_smi_not_listed_again_from_wmi(machine):
    commands, _ = machine("Windows")
    commands["nvidia-smi"] = nvidia([8192], ["NVIDIA GeForce RTX 4060"])
    adapters = [{"Name": "NVIDIA GeForce RTX 4060", "PNPDeviceID": "PCI\\VEN_10DE&DEV_2882"}]
    commands["powershell"] = lambda cmd: (0, json.dumps(adapters)) if "Win32_VideoController" in cmd[-1] else (-1, "")
    result = probe()
    assert (result["gpu_count"], result["vram_gb"]) == (1, 8.0)


def test_dmidecode_installed_but_unreadable_is_not_told_to_install_dmidecode(machine):
    commands, _ = machine("Linux")
    commands["dmidecode"] = (1, "")
    note = probe()["speed_note"]
    assert "install dmidecode" not in note
    assert "needs root" in note


def test_the_speed_the_memory_runs_at_is_preferred_to_the_speed_it_is_rated_for(machine):
    commands, _ = machine("Linux")
    commands["dmidecode"] = (0, (
        "Memory Device\n\tSize: 16 GB\n\tType: DDR4\n\tSpeed: 3200 MT/s\n\tConfigured Memory Speed: 2666 MT/s\n"))
    result = probe()
    assert (result["ram_type"], result["ram_speed_mts"]) == ("DDR4", 2666)


def test_an_older_dmidecode_that_prints_the_speed_in_mhz_is_read(machine):
    commands, _ = machine("Linux")
    commands["dmidecode"] = (0, "Memory Device\n\tSize: 8192 MB\n\tType: DDR4\n\tSpeed: 2400 MHz\n\tConfigured Clock Speed: 2133 MHz\n")
    assert probe()["ram_speed_mts"] == 2133


def test_cores_come_from_the_os_when_neither_lscpu_nor_the_cpu_file_gives_them(machine, monkeypatch):
    _, files = machine("Linux")
    files["/proc/cpuinfo"] = "processor : 0\nBogoMIPS : 108.00\n"
    monkeypatch.setattr(hardware_probe.os, "cpu_count", lambda: 4)
    result = probe()
    assert (result["cpu_model"], result["cpu_cores"]) == (None, 4)


def test_the_windows_memory_status_structure_has_the_size_the_system_call_checks():
    import ctypes
    assert ctypes.sizeof(hardware_probe._MemoryStatusEx) == 64


def test_the_windows_memory_call_is_absent_off_windows_and_reads_as_unavailable():
    assert hardware_probe.__dict__["_windows_total_ram_bytes"]() is None


LSPCI_PHOENIX = (
    '65:00.0 "VGA compatible controller [0300]" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" '
    '"Phoenix1 [Radeon 780M] [15bf]" -rc1 -p00 "" ""\n'
)
GIB = 1024 ** 3


def machine_with_ram(machine, ram_gib):
    commands, files = machine("Linux")
    files["/proc/meminfo"] = f"MemTotal:       {ram_gib * GIB_IN_KIB} kB\n"
    return commands, files


@pytest.mark.parametrize("carve_out_gib", [0.5, 2, 4])
def test_a_780m_is_integrated_whatever_the_bios_reserves_for_it(machine, carve_out_gib):
    commands, files = machine_with_ram(machine, 32)
    drm_card(files, 0, "0x1002", "0x15bf", mem_info_vram_total=int(carve_out_gib * GIB), mem_info_vram_used=1000)
    commands["lspci"] = (0, LSPCI_PHOENIX)
    result = probe()
    assert result["gpus"][0]["integrated"] is True
    assert (result["vram_gb"], result["basis"], result["budget_gb"]) == (None, "cpu", 29.0)


def test_an_unidentified_amd_card_with_a_half_gib_reserve_is_integrated(machine):
    _, files = machine_with_ram(machine, 32)
    drm_card(files, 0, "0x1002", "0x9999", mem_info_vram_total=GIB // 2)
    result = probe()
    assert result["gpus"][0]["integrated"] is True
    assert result["basis"] == "cpu"


@pytest.mark.parametrize("device,vram_gib", [("0x73bf", 16), ("0x73ff", 8)])
def test_a_discrete_radeon_is_still_sized_as_a_gpu_on_a_32_gb_machine(machine, device, vram_gib):
    _, files = machine_with_ram(machine, 32)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=vram_gib * GIB, mem_info_vram_used=0)
    result = probe()
    assert result["gpus"][0]["integrated"] is False
    assert (result["vram_gb"], result["basis"], result["budget_gb"]) == (float(vram_gib), "gpu", vram_gib - 1.0)


def test_an_nvidia_card_and_an_apu_are_not_added_together(machine):
    commands, files = machine_with_ram(machine, 32)
    commands["nvidia-smi"] = nvidia([8192], ["NVIDIA GeForce RTX 4060 Laptop GPU"])
    drm_card(files, 0, "0x1002", "0x15bf", mem_info_vram_total=4 * GIB)
    commands["lspci"] = (0, LSPCI_PHOENIX)
    result = probe()
    assert (result["vram_gb"], result["budget_gb"], result["basis"]) == (8.0, 7.0, "gpu")
    assert result["gpu_count"] == 2
    assert "qwen2.5-coder:14b" not in result["recommended"]
    assert "integrated GPU" in result["speed_note"]


def test_cards_of_different_vendors_are_not_added_and_the_larger_pool_sizes_the_budget(machine):
    commands, files = machine_with_ram(machine, 64)
    commands["nvidia-smi"] = nvidia([12288], ["NVIDIA GeForce RTX 3060"])
    drm_card(files, 0, "0x1002", "0x73bf", mem_info_vram_total=16 * GIB, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_NAVI_21)
    result = probe()
    assert (result["vram_gb"], result["budget_gb"]) == (16.0, 15.0)
    assert [g["vendor"] for g in result["gpus"]] == ["NVIDIA", "AMD"]
    assert "qwen2.5-coder:32b" not in result["recommended"]
    assert "NVIDIA GeForce RTX 3060" in result["speed_note"]
    assert "Not counted" in result["speed_note"]


def test_two_cards_of_one_vendor_still_pool_when_another_vendor_is_present(machine):
    commands, files = machine_with_ram(machine, 64)
    commands["nvidia-smi"] = nvidia([12288, 12288], ["NVIDIA GeForce RTX 3060"] * 2)
    drm_card(files, 0, "0x1002", "0x73bf", mem_info_vram_total=16 * GIB, mem_info_vram_used=0)
    result = probe()
    assert (result["vram_gb"], result["budget_gb"]) == (24.0, 23.0)
    assert "split across the cards" in result["speed_note"]
    assert "2 x NVIDIA GeForce RTX 3060" in result["speed_note"]


def container_with_radeon(machine, device_nodes):
    commands, files = machine_with_ram(machine, 8)
    drm_card(files, 0, "0x1002", "0x73bf", mem_info_vram_total=16 * GIB, mem_info_vram_used=0)
    files["/sys/class/drm/card0/device/drm/renderD128/dev"] = "226:128\n"
    for node in device_nodes:
        files[node] = ""
    return commands, files


def test_a_container_without_the_gpu_device_nodes_does_not_count_the_hosts_card(machine, monkeypatch):
    container_with_radeon(machine, [])
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    result = probe()
    assert (result["gpus"], result["vram_gb"], result["basis"]) == ([], None, "cpu")


def test_a_container_given_the_render_node_and_kfd_counts_the_card(machine, monkeypatch):
    container_with_radeon(machine, ["/dev/dri/renderD128", "/dev/kfd"])
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    result = probe()
    assert (result["vram_gb"], result["basis"]) == (16.0, "gpu")


def test_a_container_with_the_render_node_but_no_kfd_does_not_count_an_amd_card(machine, monkeypatch):
    container_with_radeon(machine, ["/dev/dri/renderD128"])
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    assert probe()["gpus"] == []


def test_a_host_without_a_container_counts_cards_with_no_device_nodes_listed(machine):
    container_with_radeon(machine, [])
    assert probe()["vram_gb"] == 16.0


def test_a_container_without_nvidia_device_nodes_does_not_blame_a_missing_nvidia_smi(machine, monkeypatch):
    commands, files = machine("Linux")
    drm_card(files, 0, "0x10de", "0x2504")
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    result = probe()
    assert (result["gpus"], result["gpu_issue"]) == ([], None)


def test_a_container_with_nvidia_device_nodes_still_reports_a_missing_nvidia_smi(machine, monkeypatch):
    commands, files = machine("Linux")
    drm_card(files, 0, "0x10de", "0x2504")
    files["/dev/nvidiactl"] = ""
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    result = probe()
    assert result["gpu_count"] == 1
    assert "nvidia-smi is not installed" in result["gpu_issue"]


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="uses process groups")
def test_a_command_whose_child_outlives_it_is_still_bounded_by_the_time_limit():
    script = "import subprocess, time; subprocess.Popen(['sleep', '60']); time.sleep(60)"
    with answers_within(3.5, work=starting_a_program):
        result = asyncio.run(hardware_probe._run([sys.executable, "-c", script], timeout=slowness(starting_a_program)))
    assert result == (-1, "")


def test_a_command_that_prints_without_end_is_cut_at_the_output_limit(monkeypatch):
    monkeypatch.setattr(hardware_probe, "_MAX_OUTPUT_BYTES", 100_000)
    script = "import sys\nwhile True: sys.stdout.write('x' * 1000 + '\\n'); sys.stdout.flush()"
    with answers_within(15, instead_of=30, work=starting_a_program):
        code, out = asyncio.run(hardware_probe._run([sys.executable, "-c", script], timeout=30.0))
    assert len(out) <= 100_000
    assert 0 < len(out)


def test_a_flood_of_gpu_rows_lists_only_sixteen_cards(machine):
    commands, _ = machine("Linux")
    commands["nvidia-smi"] = nvidia([1024] * 40, ["NVIDIA Tesla"] * 40)
    result = probe()
    assert (result["gpu_count"], len(result["gpus"]), result["vram_gb"]) == (16, 16, 16.0)


def test_an_intel_igpu_at_the_fixed_slot_is_integrated_even_when_named_arc(machine):
    commands, files = machine("Linux")
    drm_card(files, 0, "0x8086", "0x7d55", uevent="PCI_SLOT_NAME=0000:00:02.0")
    commands["lspci"] = (0, '00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" '
                            '"Meteor Lake-P [Intel Arc Graphics] [7d55]" -p00 "" ""\n')
    gpu = probe()["gpus"][0]
    assert gpu["integrated"] is True


def test_an_intel_card_in_a_pcie_slot_is_discrete_without_arc_in_its_name(machine):
    _, files = machine("Linux")
    drm_card(files, 0, "0x8086", "0x56a0", uevent="PCI_SLOT_NAME=0000:03:00.0")
    gpu = probe()["gpus"][0]
    assert gpu["integrated"] is False


def test_an_intel_card_with_local_memory_is_discrete_when_the_slot_is_unknown(machine):
    _, files = machine("Linux")
    drm_card(files, 0, "0x8086", "0x56a0")
    files["/sys/class/drm/card0/lmem_total_bytes"] = f"{16 * GIB}\n"
    assert probe()["gpus"][0]["integrated"] is False


def test_windows_tells_arc_graphics_from_an_arc_a_series_card(machine):
    commands, _ = machine("Windows")
    commands["powershell"] = lambda cmd: (0, json.dumps([
        {"Name": "Intel(R) Arc(TM) Graphics", "PNPDeviceID": "PCI\\VEN_8086&DEV_7D55"},
        {"Name": "Intel(R) Arc(TM) A770 Graphics", "PNPDeviceID": "PCI\\VEN_8086&DEV_56A0"}])) \
        if "Win32_VideoController" in cmd[-1] else (1, "")
    gpus = probe()["gpus"]
    assert [g["integrated"] for g in gpus] == [True, False]


def cpu_machine(machine, own_cgroup="0::/job\n", **files_to_add):
    commands, files = machine("Linux")
    commands["lscpu"] = (0, LSCPU)
    files["/proc/self/cgroup"] = own_cgroup
    files.update(files_to_add)
    return commands, files


def test_a_cpu_quota_of_two_cores_limits_the_thread_count(machine):
    cpu_machine(machine, **{"/sys/fs/cgroup/job/cpu.max": "200000 100000\n"})
    assert probe()["cpu_cores"] == 2


def test_a_cpu_quota_that_is_not_a_whole_number_of_cores_rounds_up(machine):
    cpu_machine(machine, **{"/sys/fs/cgroup/job/cpu.max": "150000 100000\n"})
    assert probe()["cpu_cores"] == 2


def test_an_unlimited_cpu_quota_changes_nothing(machine):
    cpu_machine(machine, **{"/sys/fs/cgroup/job/cpu.max": "max 100000\n"})
    assert probe()["cpu_cores"] == 16


def test_a_cgroup_v1_cpu_quota_limits_the_thread_count(machine):
    cpu_machine(machine, own_cgroup="4:cpu,cpuacct:/docker/abc\n", **{
        "/sys/fs/cgroup/cpu/docker/abc/cpu.cfs_quota_us": "300000\n",
        "/sys/fs/cgroup/cpu/docker/abc/cpu.cfs_period_us": "100000\n"})
    assert probe()["cpu_cores"] == 3


def test_a_cgroup_v1_cpu_quota_of_minus_one_changes_nothing(machine):
    cpu_machine(machine, own_cgroup="4:cpu,cpuacct:/docker/abc\n", **{
        "/sys/fs/cgroup/cpu/docker/abc/cpu.cfs_quota_us": "-1\n",
        "/sys/fs/cgroup/cpu/docker/abc/cpu.cfs_period_us": "100000\n"})
    assert probe()["cpu_cores"] == 16


def test_a_cpu_affinity_mask_limits_the_thread_count(machine, monkeypatch):
    cpu_machine(machine)
    monkeypatch.setattr(hardware_probe, "_affinity_count", lambda: 4)
    assert probe()["cpu_cores"] == 4


WSL_NVIDIA_SMI = "/usr/lib/wsl/lib/nvidia-smi"


def test_nvidia_smi_outside_the_path_on_wsl2_is_still_found(machine, monkeypatch):
    commands, _ = machine("Linux")
    commands[WSL_NVIDIA_SMI] = nvidia([8192], ["NVIDIA GeForce RTX 4070"])
    monkeypatch.setattr(hardware_probe, "_is_executable", lambda path: path == WSL_NVIDIA_SMI)
    result = probe()
    assert (result["vram_gb"], result["gpu_name"]) == (8.0, "NVIDIA GeForce RTX 4070")


LSPCI_KRACKAN = (
    '65:00.0 "VGA compatible controller [0300]" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" '
    '"Krackan [Radeon 840M / 860M Graphics] [1114]" -rc1 -p00 "" ""\n'
)


@pytest.mark.parametrize("device", ["0x1114", "0x13c0", "0x1900", "0x1901", "0x164d", "0x164f", "0x1435"])
def test_every_current_amd_apu_id_is_integrated_whatever_the_bios_reserves(machine, device):
    _, files = machine_with_ram(machine, 24)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=8 * GIB, mem_info_vram_used=0)
    result = probe()
    assert result["gpus"][0]["integrated"] is True
    assert (result["vram_gb"], result["basis"]) == (None, "cpu")


def test_an_apu_with_an_unknown_id_is_integrated_by_its_pci_name_even_with_a_large_reserve(machine):
    commands, files = machine_with_ram(machine, 24)
    drm_card(files, 0, "0x1002", "0x9998", mem_info_vram_total=8 * GIB, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_KRACKAN.replace("[1114]", "[9998]"))
    assert probe()["gpus"][0]["integrated"] is True


@pytest.mark.parametrize("device,name,vram_gib,ram_gib", [
    ("0x743f", "Navi 24 [Radeon RX 6400/6500 XT/6500M]", 4, 16),
    ("0x67df", "Ellesmere [Radeon RX 470/480/570/580]", 4, 32),
    ("0x699f", "Lexa PRO [Radeon 540/540X/550/550X / RX 540X/550/550X]", 2, 8),
])
def test_a_small_discrete_radeon_is_not_called_integrated_when_its_pci_name_is_known(
        machine, device, name, vram_gib, ram_gib):
    commands, files = machine_with_ram(machine, ram_gib)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=vram_gib * GIB, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_NAVI_21.replace("Navi 21 [Radeon RX 6800/6800 XT / 6900 XT] [73bf]", f"{name} [{device[2:]}]"))
    result = probe()
    assert result["gpus"][0]["integrated"] is False
    assert (result["vram_gb"], result["basis"]) == (float(vram_gib), "gpu")


REAL_IN_CONTAINER = hardware_probe._in_container


def fake_root(tmp_path, files):
    for relative, content in files.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    return str(tmp_path)


def test_lxc_is_found_through_the_world_readable_systemd_marker(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"run/systemd/container": "lxc\n"})) is True


def test_a_docker_marker_file_is_found(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {".dockerenv": ""})) is True


def test_a_podman_marker_file_is_found(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"run/.containerenv": ""})) is True


def test_init_environment_is_the_last_resort(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"proc/1/environ": "PATH=/bin\0container=lxc\0"})) is True


def test_a_plain_host_is_not_a_container(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"proc/1/environ": "PATH=/bin\0"})) is False


def test_an_unreadable_init_environment_with_the_systemd_marker_still_counts(tmp_path):
    root = fake_root(tmp_path, {"run/systemd/container": "lxc\n"})
    (tmp_path / "proc/1").mkdir(parents=True)
    (tmp_path / "proc/1/environ").mkdir()
    assert REAL_IN_CONTAINER(root) is True


def test_a_render_node_mapped_to_another_name_is_matched_by_device_numbers(machine, monkeypatch):
    container_with_radeon(machine, ["/dev/dri/renderD200", "/dev/kfd"])
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    monkeypatch.setattr(hardware_probe, "_visible_render_numbers", lambda: {(226, 128)})
    assert probe()["vram_gb"] == 16.0


def test_a_render_node_with_other_device_numbers_and_another_name_is_not_visible(machine, monkeypatch):
    container_with_radeon(machine, ["/dev/dri/renderD200", "/dev/kfd"])
    monkeypatch.setattr(hardware_probe, "_in_container", lambda: True)
    monkeypatch.setattr(hardware_probe, "_visible_render_numbers", lambda: {(226, 130)})
    assert probe()["gpus"] == []


def pid_is_gone(pid):
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def wait_until_gone(pid, seconds=20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not pid_is_gone(pid):
        time.sleep(0.05)
    return pid_is_gone(pid)


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="uses process groups")
def test_a_grandchild_in_the_same_group_is_killed_after_the_command_has_exited(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    script = (f"import subprocess; p = subprocess.Popen(['sleep', '{HELD_SECONDS}']); "
              f"open({str(pidfile)!r}, 'w').write(str(p.pid))")
    asyncio.run(hardware_probe._run([sys.executable, "-c", script], timeout=slowness(starting_a_program)))
    pid = int(pidfile.read_text())
    try:
        assert wait_until_gone(pid)
    finally:
        if not pid_is_gone(pid):
            os.kill(pid, 9)


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="uses process groups")
def test_a_grandchild_is_killed_when_the_command_is_cut_by_the_time_limit(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    script = (f"import subprocess, time; p = subprocess.Popen(['sleep', '{HELD_SECONDS}']); "
              f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep({HELD_SECONDS})")
    asyncio.run(hardware_probe._run([sys.executable, "-c", script], timeout=slowness(starting_a_program)))
    pid = int(pidfile.read_text())
    try:
        assert wait_until_gone(pid)
    finally:
        if not pid_is_gone(pid):
            os.kill(pid, 9)


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="uses process groups")
def test_a_grandchild_in_its_own_session_holding_the_pipe_cannot_hold_the_probe_past_the_grace(tmp_path):
    pidfile = tmp_path / "escaped.pid"
    script = (f"import subprocess, time; p = subprocess.Popen(['sleep', '{HELD_SECONDS}'], start_new_session=True); "
              f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep({HELD_SECONDS})")
    with answers_within(1.0 + hardware_probe._REAP_GRACE_SECONDS + 1.5, work=starting_a_program):
        result = asyncio.run(hardware_probe._run([sys.executable, "-c", script], timeout=slowness(starting_a_program)))
    pid = int(pidfile.read_text())
    os.kill(pid, 9)
    assert result == (-1, "")


@pytest.mark.parametrize("name,integrated", [
    ("Intel(R) Arc(TM) A370M Graphics", False),
    ("Intel(R) Arc(TM) A550M Graphics", False),
    ("Intel(R) Arc(TM) A770M Graphics", False),
    ("Intel(R) Arc(TM) Pro A60 Graphics", False),
    ("Intel(R) Arc(TM) Pro A60M Graphics", False),
    ("Intel(R) Arc(TM) B580 Graphics", False),
    ("Intel(R) Arc(TM) 140V GPU (16GB)", True),
    ("Intel(R) UHD Graphics 630", True),
])
def test_windows_tells_mobile_and_pro_arc_cards_from_integrated_graphics(machine, name, integrated):
    commands, _ = machine("Windows")
    commands["powershell"] = lambda cmd: (0, json.dumps([{"Name": name, "PNPDeviceID": "PCI\\VEN_8086&DEV_56A0"}])) \
        if "Win32_VideoController" in cmd[-1] else (1, "")
    assert probe()["gpus"][0]["integrated"] is integrated


LSPCI_AMD_FORMAT = (
    '65:00.0 "VGA compatible controller [0300]" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" '
    '"{device} [{device_id}]" -rc1 -p00 "" ""\n'
)


@pytest.mark.parametrize("device,device_id", [
    ("Wani [Radeon R5/R6/R7 Graphics]", "9874"),
    ("Sumo [Radeon HD 6550D]", "9640"),
    ("SuperSumo [Radeon HD 6370D]", "9642"),
    ("Fenghuang [Zhongshan Subor Z+]", "15ff"),
    ("VanGogh [AMD Custom GPU 0405]", "9990"),
    ("Temash [Radeon HD 8250/8280G]", "983d"),
])
def test_older_apu_codenames_are_integrated_with_a_two_gib_carve_out(machine, device, device_id):
    commands, files = machine_with_ram(machine, 14)
    drm_card(files, 0, "0x1002", f"0x{device_id}", mem_info_vram_total=2 * GIB, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_AMD_FORMAT.format(device=device, device_id=device_id))
    result = probe()
    assert result["gpus"][0]["integrated"] is True
    assert (result["vram_gb"], result["basis"]) == (None, "cpu")


def test_an_lspci_name_of_plain_device_falls_back_to_the_id_and_the_size_rule(machine):
    commands, files = machine_with_ram(machine, 24)
    drm_card(files, 0, "0x1002", "0x9998", mem_info_vram_total=GIB // 4, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_AMD_FORMAT.format(device="Device", device_id="9998"))
    assert probe()["gpus"][0]["integrated"] is True


def test_a_plain_device_name_with_a_large_reserve_and_unknown_id_is_a_discrete_card(machine):
    commands, files = machine_with_ram(machine, 24)
    drm_card(files, 0, "0x1002", "0x9998", mem_info_vram_total=8 * GIB, mem_info_vram_used=0)
    commands["lspci"] = (0, LSPCI_AMD_FORMAT.format(device="Device", device_id="9998"))
    assert probe()["gpus"][0]["integrated"] is False


@pytest.mark.parametrize("device,vram_gib,ram_gib", [("0x743f", 4, 16), ("0x67df", 4, 32), ("0x699f", 2, 8)])
def test_a_small_discrete_radeon_is_discrete_when_lspci_is_missing(machine, device, vram_gib, ram_gib):
    _, files = machine_with_ram(machine, ram_gib)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=vram_gib * GIB, mem_info_vram_used=0)
    result = probe()
    assert result["gpus"][0]["integrated"] is False
    assert (result["vram_gb"], result["basis"]) == (float(vram_gib), "gpu")


@pytest.mark.parametrize("device", ["0x1114", "0x164d"])
def test_a_listed_apu_id_is_integrated_when_lspci_is_missing(machine, device):
    _, files = machine_with_ram(machine, 24)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=8 * GIB, mem_info_vram_used=0)
    assert probe()["gpus"][0]["integrated"] is True


def test_lxc_without_systemd_is_found_through_lxcfs_bind_mounts_over_proc(tmp_path):
    root = fake_root(tmp_path, {"proc/self/mountinfo":
                                "40 30 0:30 /proc/meminfo /proc/meminfo rw - fuse.lxcfs lxcfs rw\n"})
    assert REAL_IN_CONTAINER(root) is True


def test_a_host_running_lxcfs_under_var_lib_is_a_plain_host(tmp_path):
    root = fake_root(tmp_path, {"proc/self/mountinfo":
                                "41 30 0:31 / /var/lib/lxcfs rw,nosuid - fuse.lxcfs lxcfs rw\n"})
    assert REAL_IN_CONTAINER(root) is False


def test_a_host_with_a_container_rootfs_mounted_is_a_plain_host(tmp_path):
    root = fake_root(tmp_path, {"proc/self/mountinfo":
                                "42 30 8:2 /lxc/104 /var/lib/lxc/104/rootfs rw - ext4 /dev/sda2 rw\n"
                                "43 30 8:2 / /home/me/projects/lxc.notes rw - ext4 /dev/sda2 rw\n"})
    assert REAL_IN_CONTAINER(root) is False


def test_lxc_without_systemd_is_found_through_the_init_cgroup_path(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"proc/1/cgroup": "0::/lxc.payload.web/init.scope\n"})) is True


def test_lxc_is_found_through_its_dev_marker_directory(tmp_path):
    (tmp_path / "dev/.lxc").mkdir(parents=True)
    assert REAL_IN_CONTAINER(str(tmp_path)) is True


def test_a_remapped_root_user_id_means_an_unprivileged_container(tmp_path):
    assert REAL_IN_CONTAINER(fake_root(tmp_path, {"proc/self/uid_map": "         0     100000      65536\n"})) is True


def test_an_identity_user_id_map_is_a_plain_host(tmp_path):
    root = fake_root(tmp_path, {"proc/self/uid_map": "         0          0 4294967295\n",
                                "proc/self/mountinfo": "25 1 8:2 / / rw - ext4 /dev/sda2 rw\n",
                                "proc/1/cgroup": "0::/init.scope\n"})
    assert REAL_IN_CONTAINER(root) is False


@pytest.mark.parametrize("name", ["Intel(R) Arc(TM) B390 GPU", "Intel(R) Arc(TM) B370 GPU"])
def test_windows_calls_the_panther_lake_arc_b3xx_graphics_integrated(machine, name):
    commands, _ = machine("Windows")
    commands["powershell"] = lambda cmd: (0, json.dumps([{"Name": name, "PNPDeviceID": "PCI\\VEN_8086&DEV_B080"}])) \
        if "Win32_VideoController" in cmd[-1] else (1, "")
    assert probe()["gpus"][0]["integrated"] is True


def test_wani_is_integrated_with_a_two_gib_carve_out_when_lspci_is_missing(machine):
    _, files = machine_with_ram(machine, 14)
    drm_card(files, 0, "0x1002", "0x9874", mem_info_vram_total=2 * GIB, mem_info_vram_used=0)
    result = probe()
    assert result["gpus"][0]["integrated"] is True
    assert (result["vram_gb"], result["basis"]) == (None, "cpu")


@pytest.mark.parametrize("device", ["0x15ff", "0x9640", "0x9649", "0x964f"])
def test_fenghuang_and_sumo_ids_are_integrated_when_lspci_is_missing(machine, device):
    _, files = machine_with_ram(machine, 8)
    drm_card(files, 0, "0x1002", device, mem_info_vram_total=2 * GIB, mem_info_vram_used=0)
    assert probe()["gpus"][0]["integrated"] is True


def test_a_mount_point_that_is_not_utf8_does_not_stop_container_detection(tmp_path):
    mountinfo = tmp_path / "proc/self/mountinfo"
    mountinfo.parent.mkdir(parents=True)
    mountinfo.write_bytes(b"44 30 8:2 / /media/caf\xe9 rw - ext4 /dev/sda3 rw\n"
                          b"40 30 0:30 /proc/meminfo /proc/meminfo rw - fuse.lxcfs lxcfs rw\n")
    assert REAL_IN_CONTAINER(str(tmp_path)) is True


@pytest.mark.parametrize("name, device", [("Trinity [Radeon HD 7660G]", "9900"), ("Kabini [Radeon HD 8330]", "9832"),
                                          ("Mullins [Radeon R4/R5 Graphics]", "9851"), ("Richland [Radeon HD 8650G]", "990b")])
def test_an_older_apu_on_the_radeon_driver_is_integrated_by_its_lspci_name(machine, name, device):
    commands, files = machine_with_ram(machine, 8)
    commands["lspci"] = (0, f'00:01.0 "VGA compatible controller [0300]" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" "{name} [{device}]" -p00 "" ""\n')
    drm_card(files, 0, "0x1002", f"0x{device}")
    assert probe()["gpus"][0]["integrated"] is True
