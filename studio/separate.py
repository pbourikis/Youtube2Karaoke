"""CPU MDX-Net inference. Stereo 44.1 kHz in, sample-aligned stereo stems out.

The fixed ONNX graph receives Re(L), Im(L), Re(R), Im(R). A periodic Hann
window and squared-window normalisation reconstruct the signal. We crossfade
overlapping predictions and never hold more than two tiles in working memory.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np

from .common import Progress, UserError, threads

MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"
URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL
SHA256 = "317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc"
N_FFT, HOP, FRAMES = 6144, 1024, 256
BINS = N_FFT // 2
LENGTH = HOP * (FRAMES - 1)
TRIM = 12 * HOP
CORE = LENGTH - 2 * TRIM
FADE = 56 * HOP
STEP = CORE - FADE
WINDOW = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
RAMP = np.sin(np.linspace(0, np.pi / 2, FADE, dtype=np.float32))[:, None] ** 2
COMPENSATE = 1.022  # UVR calibration for the specific model above.


def model_file(progress: Progress) -> Path:
    import requests

    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kyma"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / MODEL
    if target.is_file():
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == SHA256:
                return target
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        partial = Path(folder) / "download.onnx"
        previous = os.environ.get("KYMA_PREVIOUS_UVR")
        if previous and (Path(previous) / MODEL).is_file():
            with (Path(previous) / MODEL).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == SHA256:
                    progress(11, "Copying your vocal separation model to the portable folder")
                    stream.seek(0)
                    with partial.open("wb") as out:
                        shutil.copyfileobj(stream, out)
                    os.replace(partial, target)
                    return target
        progress(11, "Downloading the vocal separation model · 67 MB")
        digest = hashlib.sha256()
        try:
            with requests.get(URL, stream=True, timeout=(15, 120)) as response:
                response.raise_for_status()
                with partial.open("wb") as stream:
                    for part in response.iter_content(1024 * 512):
                        stream.write(part)
                        digest.update(part)
                        size = stream.tell()
                        if size > 70_000_000:
                            raise UserError("Unexpected size for the vocal separation model.")
                        progress(
                            11 + 3 * min(size / 66_759_214, 1),
                            f"Vocal separation model · {size / 1e6:.0f} / 67 MB",
                        )
        except requests.RequestException as error:
            raise UserError(
                "Could not download the UVR model from GitHub. Try again "
                "or set vocals to 100% to keep the original mix."
            ) from error
        if digest.hexdigest() != SHA256:
            raise UserError("The UVR model failed its SHA-256 integrity check. Try again.")
        os.replace(partial, target)
    return target


def spectrum(tile: np.ndarray) -> np.ndarray:
    centered = np.pad(tile.T, ((0, 0), (BINS, BINS)), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(centered, N_FFT, axis=1)[:, ::HOP]
    bins = np.fft.rfft(frames * WINDOW, axis=-1)[..., :BINS].transpose(0, 2, 1)
    return np.stack((bins.real, bins.imag), axis=1).reshape(1, 4, BINS, FRAMES).astype("f")


def reconstruct(output: np.ndarray) -> np.ndarray:
    complex_bins = (output[0, ::2] + 1j * output[0, 1::2]).transpose(0, 2, 1)
    # irfft supplies a zero for the unused Nyquist bin when n is explicit.
    frames = np.fft.irfft(complex_bins, n=N_FFT, axis=-1) * WINDOW
    samples = np.zeros((2, LENGTH + N_FFT), dtype="f")
    weight = np.zeros(LENGTH + N_FFT, dtype="f")
    square = WINDOW * WINDOW
    for i in range(FRAMES):
        region = slice(i * HOP, i * HOP + N_FFT)
        samples[:, region] += frames[:, i]
        weight[region] += square
    return (samples[:, BINS:-BINS] / weight[BINS:-BINS]).T


def predict(tile: np.ndarray, session, denoise: bool) -> np.ndarray:
    data = spectrum(tile)
    data[:, :, :3] = 0
    output = session.run(None, {"input": data})[0]
    if denoise:
        output = (output - session.run(None, {"input": -data})[0]) * 0.5
    return reconstruct(output) * COMPENSATE


def separate(
    mix: np.ndarray,
    music: Path,
    voice: Path,
    vocals: int,
    progress: Progress,
    denoise: bool = False,
) -> float:
    """Write float32 stereo backing and an isolated voice for speech recognition."""
    import onnxruntime as ort

    model = model_file(progress)
    progress(14, "Separating vocals from music")
    config = ort.SessionOptions()
    config.intra_op_num_threads = threads()
    config.inter_op_num_threads = 1
    config.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    session = ort.InferenceSession(
        str(model), sess_options=config, providers=["CPUExecutionProvider"]
    )
    size = len(mix)
    peak = 0.0
    tail = None
    with music.open("wb") as backing_out, voice.open("wb") as voice_out:
        for start in range(0, size, STEP):
            left = start - TRIM
            tile = np.zeros((LENGTH, 2), dtype="f")
            a, b = max(0, left), min(size, left + LENGTH)
            tile[a - left : b - left] = mix[a:b]
            if np.max(np.abs(tile)) < 1e-6:
                prediction = tile
            else:
                prediction = predict(tile, session, denoise)
            center = prediction[TRIM:-TRIM]
            if tail is not None:
                center[:FADE] = tail * (1 - RAMP) + center[:FADE] * RAMP
            last = start + CORE >= size
            count = size - start if last else STEP
            tail = center[STEP:].copy()
            instrumental = center[:count]
            isolated = mix[start : start + count] - instrumental
            output = instrumental + (vocals / 100) * isolated
            if not np.all(np.isfinite(output)):
                raise UserError("This file contains invalid audio samples.")
            peak = max(peak, float(np.max(np.abs(output))))
            output.astype("<f4", copy=False).tofile(backing_out)
            isolated.astype("<f4", copy=False).tofile(voice_out)
            ratio = (start + count) / size
            progress(14 + 31 * ratio, f"Separating vocals from music · {ratio:.0%}")
            if last:
                break
    # Leave headroom for AAC without applying a compressor or flattening dynamics.
    return min(1.0, 0.95 / max(peak, 1e-8))
