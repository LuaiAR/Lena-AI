# Lena AI

Lena is a Windows-first personal assistant with a local language model, a Tauri desktop interface called Neural Core, and an Android companion. The Python backend coordinates tools, approvals, memory, speech and device access.

**Developer preview** · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [Licensing](NOTICE.md)

## Developer downloads

[Developer releases](https://github.com/LuaiAR/Lena-AI/releases) include source and release-specific setup notes.
To build a card without installing the desktop, run `node packages/cards/cli.js docs/cards/system.lena-card.json` with Node 20 or newer. See [Lena Cards](packages/cards/README.md) for library usage.

## Start contributing without a model

~~~powershell
git clone https://github.com/LuaiAR/Lena-AI.git
Set-Location Lena-AI
~~~

Use a fresh checkout on Windows 10 or 11 with Git, PowerShell 7, 64-bit Python 3.11 and Node.js 22. Work from the repository root. The full Python dependency set includes large GPU runtime packages. The tests below use an isolated data folder and simulated model responses.

For an automated setup, run `pwsh -File scripts/dev_setup.ps1 -Test` in a trusted checkout. Omit `-Test` to skip pytest. The script installs developer dependencies and builds the web interface. It does not start Lena, pair phones or download model weights.

For manual setup, run

~~~powershell
py -3.11 -m venv backend/.venv
$py = ".\backend\.venv\Scripts\python.exe"
& $py -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
& $py -m pytest backend/tests -m "not llama and not audio" -q
& $py scripts/check_public.py
~~~

For a shorter first test, run `& $py -m pytest backend/tests/test_public_tree.py backend/tests/test_globe.py -q`. Browser tests use a local Chrome installation. Private avatar fixtures are optional and are skipped when absent.

## Try text chat

1. Install a compatible build of [llama.cpp](https://github.com/ggml-org/llama.cpp) with its runtime libraries. Put llama-server.exe on PATH or set LENA_LLAMA_SERVER to its absolute path.
2. Create a local Models folder and supply a tool-capable GGUF you have permission to use. The desktop default is MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf. For text mode replace the name in the command below with your file name. The launcher targets a GPU build with 16K context. Adjust the launcher for your hardware if needed.
3. Keep the server on loopback. Run the following from PowerShell at the repository root after creating the virtual environment.

~~~powershell
$env:ENABLE_RAG = "false"
$server = .\scripts\start_llama.ps1 -Model "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf" -PassThru
try { .\backend\.venv\Scripts\python.exe backend/main.py --mode text }
finally { if ($server -and !$server.HasExited) { $server.Kill() } }
~~~

Settings are documented in [backend/.env.example](backend/.env.example). For optional overrides, create a private .env in your process's working directory. Set LENA_DATA_DIR in the environment before startup to isolate development sessions. Never point an untrusted branch at your everyday assistant data.

## Desktop and voice

Install Rust stable with the MSVC toolchain, Visual Studio C++ build tools and WebView2. Build the desktop app with the command below. The internal executable name is friday.exe.

~~~powershell
Push-Location frontend
npm.cmd run tauri build -- --no-bundle
Pop-Location
.\backend\.venv\Scripts\python.exe scripts/download_models.py
.\backend\.venv\Scripts\python.exe scripts/doctor.py
~~~

The download script fetches Silero VAD. For speech output supply kokoro-v1.0.onnx and voices-v1.0.bin in assets/voice. Whisper and optional semantic memory require their own cached weights or first-run downloads. Once the desktop model and voice files are present, close any separately started model server and launch **Start Lena.cmd**. Use **Owner Control.cmd** to review permissions. The desktop bridge requires a per-run token by default.

The public desktop starts with an animated orb. You can import compatible humanoid models you own locally. Private rig files, textures, mocap fixtures, recordings, model weights and personal settings are excluded. Optional screen understanding uses a compatible vision server or the separate weights downloaded by `backend/.venv/Scripts/python.exe scripts/setup_vision.py`. Inspecting a screen requires approval. Third-party services, web search, model downloads and map layers can access the network. External applications such as God's Eye View are separate installations.

## Android

Use JDK 17 and Android SDK platform 35 with build tools 35.0.0. Set ANDROID_HOME and JAVA_HOME locally or open mobile/android in Android Studio.

~~~powershell
Push-Location mobile/android
.\gradlew.bat assembleDebug lintDebug
Pop-Location
~~~

Use your own development device and debug identity. Pair only with your own trusted desktop. Never share pairing material or a signing key. A debug build from another signing identity cannot update an existing installation in place.

## Where to work

| Directory | Responsibility |
| --- | --- |
| backend/agent | Turn orchestration, model routing, planning and context |
| backend/skills | Tool implementations, permissions and validation |
| backend/bridge | Neural Core events and desktop state |
| backend/mobile | Shared brain gateway and paired-device access |
| frontend/src | React desktop UI, cards and approval prompts |
| frontend/src-tauri | Windows shell and local integration |
| mobile/android | Android app, voice and phone tools |
| backend/tests | Offline regression suite and optional integrations |

See [the sample card](docs/cards/system.lena-card.json) for a small contribution. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. Lena's original code uses the [MIT license](LICENSE). Third-party terms are listed in [NOTICE.md](NOTICE.md).
