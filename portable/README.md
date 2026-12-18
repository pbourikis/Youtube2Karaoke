# Build the Windows portable release

For normal use, [download Kyma.exe](https://raw.githubusercontent.com/pbourikis/Youtube2Karaoke/v1.1.1/Windows/Kyma.exe) and follow the [quick start](../README.md#start-on-windows). These instructions are for people building or auditing the launcher.

## Build from a clean checkout

Use Python 3.11 or newer, [Go 1.24 or newer](https://go.dev/dl/) and the MinGW-w64 **x64** versions of GCC and windres. The build uses the Python and Go standard libraries. It can run on Linux or Windows. On Debian or Ubuntu the relevant cross tools are in `gcc-mingw-w64-x86-64` and `binutils-mingw-w64-x86-64`. Set `CC` and `WINDRES` to override tool discovery.

From the repository root, run the following command. Windows users can substitute `py` for `python3`.

```sh
python3 portable/build.py
```

The result is `dist/Kyma.exe` plus `dist/SHA256SUMS.txt`. To build without a network connection, provide the official Windows x64 [Python 3.13.17 embeddable archive](https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip) with `--python-zip PATH`. The builder checks the same SHA-256 digest in both cases. Use `--out DIRECTORY` to choose another output folder.

The Go launcher contains a zipped copy of CPython, the Kyma Python and web sources, the included demo and the [pinned tool manifest](wheels.lock). It also includes the Python, Go and font license notices. The build reads a limited set of repository files. A clean checkout keeps local experiments out of the release. Inference models and user projects stay outside the executable.

## Test the executable

In PowerShell, start with a writable folder that contains only the executable and checksum file.

```powershell
cd dist
Get-FileHash .\Kyma.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
.\Kyma.exe --check
.\Kyma.exe --demo --height 720 --title "Prueba ελληνικά"
.\Kyma.exe
```

The first launch expands the application under `KymaData\app-…`, downloads the exact Windows wheels listed in `wheels.lock` from PyPI, checks each byte count and SHA-256 digest, and unpacks them into `KymaData\tools-…`. A failed transfer can be retried by reopening the executable. Only one process can prepare the tools at a time. No system Python, pip installation, registry change or elevated launch is required.

The `--check` command imports Whisper, ONNX Runtime, yt-dlp and its EJS helpers, runs Deno, and checks for the FFmpeg libass filter and libx264 encoder. Play the demo export and check the accented title and word highlighting. Then try a local recording you own, test **Retry recognition** and re-export the result. Close Kyma, move the whole folder to another path, disconnect the network and retest the same local file and model. Confirm that **My projects** still lists the earlier exports.

## Update dependencies

The embedded Python version and SHA-256 digest are pinned in [build.py](build.py). The version of the executable is in [kyma.rc](kyma.rc). The Go build targets `windows/amd64` with CGO disabled. For reproducible comparisons, use the same Go version, clean checkout and line endings.

To refresh the wheel set, use [uv](https://docs.astral.sh/uv/), current pip and a **fresh, empty wheel directory**. Resolve for 64-bit Windows and CPython 3.13 even on Linux. Include the app-local Microsoft C++ runtime DLLs used by the native inference libraries.

```sh
uv pip compile requirements.txt --python-platform x86_64-pc-windows-msvc --python-version 3.13 --only-binary=:all: --no-annotate --no-header --output-file dist/windows-requirements.txt
python3 -m pip download --only-binary=:all: --no-deps --implementation cp --platform win_amd64 --python-version 3.13 -r dist/windows-requirements.txt msvc-runtime -d dist/wheels
python3 portable/lock.py dist/wheels
```

The lock script verifies each wheel against the matching PyPI release and rejects withdrawn files. Review `git diff -- portable/wheels.lock`, check the package list and licenses, run the [unit tests](../README.md#run-from-source), rebuild and repeat the clean-folder smoke test. Publish the executable and its matching checksum together. For v1.1.1, both files are in the `Windows` folder of the release tag. The source branch omits the built files. Keep `KymaData` private.
