import ctypes
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

MODES = ("background", "initiated")
FAMILIES = ("integer", "memory")
CHAIN_SIZE = 1 << 22


class ThermalStop(RuntimeError):
    pass


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def environment():
    names = {
        "model": "hw.model",
        "chip": "machdep.cpu.brand_string",
        "physical_cpus": "hw.physicalcpu",
        "performance_cores": "hw.perflevel0.physicalcpu",
        "efficiency_cores": "hw.perflevel1.physicalcpu",
        "memory_bytes": "hw.memsize",
    }
    data = {label: command("/usr/sbin/sysctl", "-n", key) for label, key in names.items()}
    data.update(
        macos=platform.mac_ver()[0],
        build=command("/usr/bin/sw_vers", "-buildVersion"),
        machine=platform.machine(),
        python=platform.python_version(),
        clang=command("/usr/bin/clang", "--version").splitlines()[0],
        power_source=command("/usr/bin/pmset", "-g", "batt").splitlines()[0],
        power_mode=next(
            (line.strip() for line in command("/usr/bin/pmset", "-g").splitlines()
             if line.strip().startswith("lowpowermode")),
            "not reported",
        ),
    )
    return data


def bind(lib, name, result, *args):
    function = getattr(lib, name)
    function.restype = result
    function.argtypes = args
    return function


class Hardware:
    def __init__(self, build_dir, chain_seed):
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise RuntimeError("Native acquisition requires Apple Silicon macOS")

        build_dir.mkdir(parents=True, exist_ok=True)
        target = build_dir / "libkernels.dylib"
        subprocess.run(
            ["/usr/bin/clang", "-O3", "-fobjc-arc", "-dynamiclib", "-framework", "Foundation",
             str(Path(__file__).with_name("kernels.m")), "-o", str(target)],
            check=True,
        )
        lib = ctypes.CDLL(str(target.resolve()))
        u32, u64, i32, ptr = ctypes.c_uint32, ctypes.c_uint64, ctypes.c_int, ctypes.c_void_p
        self.thermal = bind(lib, "read_thermal_state", i32)
        self.set_class = bind(lib, "set_service_class", i32, i32)
        self.integer = bind(lib, "integer_work", u64, u64, u32)
        self.memory = bind(lib, "memory_work", u32, ptr, u32, u32)
        self.release = bind(lib, "free_chain", None, ptr)
        self.chain = bind(lib, "new_chain", ptr, u32, u64)(CHAIN_SIZE, chain_seed)
        if not self.chain:
            raise MemoryError("Cannot allocate the memory benchmark")

    def close(self):
        self.release(self.chain)

    def set_mode(self, mode):
        code = self.set_class(int(mode == "initiated"))
        if code:
            raise OSError(code, os.strerror(code))

    def check_thermal(self):
        state = self.thermal()
        if state >= 2:
            raise ThermalStop(f"macOS thermal state {state}")
        return state

    def work(self, family, state, units):
        if family == "integer":
            return self.integer(state, units)
        return self.memory(self.chain, state, units)

    def measure(self, action):
        before = self.check_thermal()
        start_ns = time.time_ns()
        clock = time.perf_counter()
        value = action(clock)
        duration = time.perf_counter() - clock
        end_ns = time.time_ns()
        after = self.check_thermal()
        return value, {
            "wall_s": duration,
            "start_unix_ns": start_ns,
            "end_unix_ns": end_ns,
            "thermal_before": before,
            "thermal_after": after,
        }
