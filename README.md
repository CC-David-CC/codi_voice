# Codi Voice

A touch-friendly voice and screen assistant for Ubuntu. Codi runs English dictation, spoken questions, window analysis and meeting notes on your own computer. It works independently of Codex. You can also send a reviewed request to QCodex or OpenAI Codex.

![Codi Voice on a handheld desktop, showing Dictate, Talk, Screen and Meeting](docs/codi-voice.png)

## Try it

Open **Office → Codi Voice**. Opening the app leaves the microphone off.

| Tab | What to do |
| --- | --- |
| **Dictate** | Tap **Start dictation**, wait for **Listening**, speak and tap **Finish**. Edit the draft, then copy it or review a paste into the previous app. |
| **Talk** | Ask aloud or type a question. Turn on **Hands-free turns** to listen again after each spoken reply. Switching away disarms hands-free mode. |
| **Screen** | Choose **Capture window** and bring an app forward within three seconds. Ask about the preview. Use **Mark control** to locate a button or tap the preview to select a point yourself. |
| **Meeting** | With everyone's permission, record the microphone and optionally the computer's playback. You can also open a 16-bit mono or stereo PCM WAV or paste text. Review the transcript before choosing **Make notes**. |

**F8** toggles the microphone while Codi has focus. **Ctrl+Enter** runs the primary action. **Esc** stops an operation. Saving creates a text file. Keep a copy of long transcripts before closing the app.

Speech uses Whisper Small by default. Under **Settings**, select Whisper Base for speed, switch local models to CPU, or turn off spoken answers. The first local question can take several seconds as the model loads. Hands-free conversation alternates listening and speaking. Screen mode uses individual snapshots.

## Install on Ubuntu

Tested with 64-bit Ubuntu 26.04, system Python 3.14, Xfce on X11, PipeWire with PulseAudio compatibility and AMD Vulkan. Allow about 10 GB of free space for downloads and compilation. The tested installation occupies about 3.8 GiB plus caches. A working Vulkan loader is needed even when selecting CPU inference.

Install [uv](https://docs.astral.sh/uv/) and the following packages if missing.

```bash
sudo apt-get install git curl build-essential cmake ninja-build python3 python3-gi \
  python3-cairo python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 \
  x11-utils libxtst6 pulseaudio-utils libvulkan1 mesa-vulkan-drivers
git clone https://github.com/CC-David-CC/codi_voice.git
cd codi_voice
python3 tools/setup.py
~/.local/bin/codi-voice --doctor
```

Run setup as your regular user. It creates an app-specific Python environment, checks downloads against [SHA-256 digests](tools/artifacts.json), builds Whisper for this CPU and Vulkan, and stages English OCR from Ubuntu packages. It uses the configured Ubuntu package sources to download missing build tools and OCR packages without installing them system-wide. The first setup requires network access.

To refresh only the Python app, icon and desktop entry after a source change, run `python3 tools/setup.py --app-only`. Reopen Codi to load updated code. For changes to dependencies, run the full setup. The `--artifacts DIR` option reads the eight named artifacts from a local directory. Ubuntu and Python packages are handled separately.

### Shortcuts

Bind one of these commands in your desktop's keyboard settings. No global shortcuts are assigned during installation.

| Command | Result |
| --- | --- |
| `~/.local/bin/codi-voice --dictate` | Start or finish dictation |
| `~/.local/bin/codi-voice --talk` | Open Talk |
| `~/.local/bin/codi-voice --screen` | Open Screen with no automatic capture |
| `~/.local/bin/codi-voice --notes` | Open Meeting with no automatic recording |
| `~/.local/bin/codi-voice --stop` | Cancel a running operation |

### Optional assistants

Choose **Ask QCodex**, review or edit the text, choose the account, then tap **Send once**. To share a captured image you must also check the attachment box. The request uses the selected account's model, usage limits and data policy. Codi sends no audio or prior conversation as part of that request. The assistant runtime may include its own instructions and metadata.

The bridge uses the [Codex app server](https://learn.chatgpt.com/docs/app-server) protocol with two independent local Unix sockets. The tested runtimes are version 0.179.0. Sign in using the relevant launcher first.

| Choice | Launcher under `~/.local/bin` | Expected profile |
| --- | --- | --- |
| QCodex Pilot | `qcodex-pilot` | `~/.local/share/qcodex/codex-home` |
| OpenAI Codex | `codex` | `~/.codex` |

If an assistant is unavailable, start it with `qcodex-pilot app-server daemon start` or `codex app-server daemon start`. Run `~/.local/bin/codi-voice --probe-assistants` to check both running servers. This opens empty, temporary threads without submitting model prompts. A successful probe checks the protocol and profile. Account balances and hosted model capabilities require separate checks.

Codi requires an isolated temporary read-only thread with the expected provider. Text requests expose zero dynamic tools. Attaching a picture adds one tool that can suggest a marker. The assistant cannot operate the mouse or execute a command through that tool.

## Privacy and limitations

- Local speech, vision and notes run on this computer. The local model listens on a private Unix socket and sleeps after two minutes idle. Codi installs no login service.
- Capture reads the visible rectangle of the foreground window. Overlays and notifications inside it can appear in the image. Keep sensitive material out of view. Review the image before sending. Leaving Screen clears its snapshot and conversation.
- For a proposed click, Codi looks for one nearby matching label with local OCR. An uncertain result requires tapping the image. Check the red marker even when a label matched. One confirmation permits one click. If the window or image changes, capture again. Animated windows may be rejected. X11 does not provide a secure input boundary.
- Paste uses the system clipboard and checks the foreground window. In recognized terminals Codi flattens line breaks and sends Ctrl+Shift+V. It never sends Enter. Review the destination and text, especially when using a terminal. Clipboard managers can retain copied data.
- Normal recordings are limited to three minutes. Meetings are limited to two hours. Meeting timestamps mark 36-second segments and identify the input source. Individual speakers are not identified. Check names, figures and decisions against your own notes.
- Drafts and replies live in memory. Temporary audio is written to a private cache and removed after processing. A crash may leave temporary files. Save, clipboard use, assistant provider history and OS-level features such as hibernation have separate retention behavior.

## Components

[whisper.cpp](https://github.com/ggml-org/whisper.cpp) handles speech, [llama.cpp](https://github.com/ggml-org/llama.cpp) runs [Qwen3.5 4B](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF), [Piper](https://github.com/OHF-Voice/piper1-gpl) uses the [LJSpeech medium voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/ljspeech/medium), and [Tesseract](https://github.com/tesseract-ocr/tesseract) checks control labels. Their respective licenses apply. Model weights and third-party runtime binaries are downloaded during installation.

See [validation and benchmarks](docs/validation.md) for test commands, measured timings and known limits.
