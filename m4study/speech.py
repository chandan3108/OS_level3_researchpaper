import argparse
import ctypes as ct
import hashlib
import subprocess
import tarfile
import time
import urllib.request
import zlib
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .hardware import bind


FRAME = 480
SAMPLE_RATE = 48000
CALIBRATION_CLIP = "babble_15dB.opus"
EVALUATION_CLIPS = ("car_10dB.opus", "street_5dB.opus")
ARCHIVE = "rnnoise-v0.1.1.tar.gz"
INPUTS = {
    ARCHIVE: (
        "https://codeload.github.com/xiph/rnnoise/tar.gz/refs/tags/v0.1.1",
        "1641712c9ae31f3b364e8b2f2e0ec3ce24330e76055c151f695941b0ea5d3987",
    ),
    CALIBRATION_CLIP: (
        "https://jmvalin.ca/demo/rnnoise/samples/babble_15dB.opus",
        "4a5faeb487ebb3c86dbfdac467abddf2058f14ec6a351cf068ff6cb15d60e188",
    ),
    EVALUATION_CLIPS[0]: (
        "https://jmvalin.ca/demo/rnnoise/samples/car_10dB.opus",
        "2db77a80506024c79c229176ae47b377d437d886ee1003db5224ab00cf62cb25",
    ),
    EVALUATION_CLIPS[1]: (
        "https://jmvalin.ca/demo/rnnoise/samples/street_5dB.opus",
        "c06833423074acb4af6059317d1cf8b2ab027ae10ac6f9ce0d36db4c00bbfce7",
    ),
}
FLOAT_PTR = ct.POINTER(ct.c_float)


def verify_inputs(directory):
    for name, (_, expected) in INPUTS.items():
        path = directory / name
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. Run python -m m4study.speech --inputs {directory}.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Input checksum mismatch: {path}")


def fetch_inputs(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in INPUTS.items():
        path = directory / name
        if path.exists():
            continue
        with urllib.request.urlopen(url, timeout=60) as remote:
            payload = remote.read(4 * 1024 * 1024)
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(f"Downloaded bytes differ from the pinned input: {name}")
        with path.open("xb") as file:
            file.write(payload)
    verify_inputs(directory)


class Speech:
    def __init__(self, inputs, build):
        import soundfile as sf

        verify_inputs(inputs)
        with tarfile.open(inputs / ARCHIVE, "r:gz") as archive:
            archive.extractall(build, filter="data")
        source = build / "rnnoise-0.1.1"
        target = build / "librnnoise.dylib"
        units = ("denoise", "rnn", "rnn_data", "kiss_fft", "pitch", "celt_lpc")
        subprocess.run(
            ["/usr/bin/clang", "-O3", "-dynamiclib", "-D_C99_SOURCE", "-I", str(source / "include"),
             *(str(source / "src" / f"{name}.c") for name in units), "-o", str(target)],
            check=True,
        )
        library = ct.CDLL(str(target.resolve()))
        self.create = bind(library, "rnnoise_create", ct.c_void_p, ct.c_void_p)
        self.destroy = bind(library, "rnnoise_destroy", None, ct.c_void_p)
        self.process = bind(library, "rnnoise_process_frame", ct.c_float, ct.c_void_p, FLOAT_PTR, FLOAT_PTR)
        if bind(library, "rnnoise_get_frame_size", ct.c_int)() != FRAME:
            raise ValueError("RNNoise frame length differs from the release design")
        self.frames = {}
        self.decoder = {"soundfile": sf.__version__, "libsndfile": sf.__libsndfile_version__}
        self.pcm_hashes = {}
        for name in (CALIBRATION_CLIP, *EVALUATION_CLIPS):
            pcm, rate = sf.read(str(inputs / name), dtype="int16")
            if rate != SAMPLE_RATE or pcm.ndim != 1:
                raise ValueError(f"Expected 48 kHz mono audio: {name}")
            self.pcm_hashes[name] = hashlib.sha256(pcm.astype("<i2", copy=False).tobytes()).hexdigest()
            self.frames[name] = pcm[: len(pcm) // FRAME * FRAME].astype(np.float32).reshape(-1, FRAME)

    @contextmanager
    def worker(self, streams):
        states = []
        try:
            for _ in range(streams):
                state = self.create(None)
                if not state:
                    raise MemoryError("Could not allocate RNNoise stream state")
                states.append(state)
            yield SpeechWorker(self.process, states)
        finally:
            for state in states:
                self.destroy(state)

    def frame(self, clip, index):
        return self.frames[clip][index].ctypes.data_as(FLOAT_PTR)


class SpeechWorker:
    def __init__(self, process, states):
        self.process = process
        self.states = states
        self.output = (ct.c_float * FRAME)()

    def infer(self, stream, frame):
        start = time.thread_time_ns()
        self.process(self.states[stream], self.output, frame)
        return time.thread_time_ns() - start

    def digest(self):
        return zlib.crc32(self.output)


def main():
    parser = argparse.ArgumentParser(description="Fetch the exact public sources used for the native speech study.")
    parser.add_argument("--inputs", type=Path, default=Path(".build/release_inputs"))
    args = parser.parse_args()
    fetch_inputs(args.inputs)


if __name__ == "__main__":
    main()
