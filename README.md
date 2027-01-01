# Codi Voice

[Roadmap and app boundaries](docs/ROADMAP.md) · [Validation and benchmarks](docs/validation.md)

Codi Voice is a touch-friendly Ubuntu app for English dictation, local questions, screen assistance and meeting transcripts with speaker labels. The Chats tab connects to QCodex and OpenAI Codex on the same computer.

**By default, every microphone take stays on this device until you delete it.** This includes hands-free turns, stopped takes and unsent chat drafts. Open **Recordings** to listen, transcribe again or find the WAV files.

![A saved meeting with a decision and an action item linked to their original audio](docs/codi-voice.png)

## Try it

Open **Office → Codi Voice**. Opening the app leaves the microphone off.

| Tab | What to do |
| --- | --- |
| **Dictate** | Tap **Start dictation**, wait for **Listening**, speak and tap **Finish**. Edit the draft, then copy it or review a paste into the previous app. |
| **Talk** | Ask aloud or type a question. Turn on **Hands-free turns** to listen again after each spoken reply. Switching away disarms hands-free mode. |
| **Screen** | Tap **Choose window**, select the app and check the preview. Type or dictate a question. **Change or recapture** updates the snapshot. Use **Mark control** to locate a button or tap the preview to select a point yourself. |
| **Meeting** | With everyone's permission, record the microphone and optionally the computer's playback. You can also open a 16-bit mono or stereo PCM WAV or paste text. Tap a speaker to name them and a time to hear the original audio. |
| **Chats** | Select QCodex or Codex, open a saved chat or start a new one. Listen to a reply or dictate a message, then review it before sending. |

Swipe vertically over text to scroll. Tap **Select text** before dragging to highlight a passage for **Copy** or **Read aloud**. Choose **Done selecting** to go back to scrolling. A stationary tap still places the cursor, opens a speaker or plays a linked excerpt.

![Codi reading the build number and owner from a disposable test window on the Ally](docs/screen.png)

**F8** toggles the microphone while Codi has focus. **Ctrl+Enter** runs the primary action. **Esc** stops the current local operation. **Save** exports a text file. Meeting projects save locally as you work. Use **New** to start a separate meeting.

Speech uses Whisper Small by default. Under **Settings**, select Whisper Base for speed, switch local models to CPU, or turn off spoken answers. The first local question can take several seconds as the model loads. Hands-free conversation alternates listening and speaking. Screen mode uses individual snapshots.

## Record a meeting

**Settings → Audio** lets you choose a microphone and output, including a connected headset. Use the same output as the call. With computer sound on, Codi shows a separate meter for each source. Check both meters before relying on the recording. A quiet room, a muted microphone and a long pause can all produce a silence warning.

1. Get permission from everyone first. Plug in for long sessions and avoid suspending the computer. Before an important session, record a short test and listen to the quietest person from their actual seat.
2. Select **Meeting**. For an in-person meeting or class, use just the microphone. For a Teams or hybrid call, check **Include computer sound**. Codi then saves a second track containing everything played on the selected output, including other apps and notifications. Headphones help keep playback out of the microphone.
3. Leave **Label speakers** on. Choose **Auto** or the number of people who will actually speak into the microphone. For a class of seven speakers, choose **7**. If you are alone on your end of a Teams call, choose **1**. Remote speakers on a separate computer track always use Auto. The number also applies to a WAV you open.
4. Tap **Record meeting**, confirm and wait for **Listening**. Use **Pause** to discard incoming audio until you resume. The microphone stream stays open. **Bookmark** saves the current playback position. The timer shows recorded time and the shorter of remaining storage or the four-hour limit. Tap **Finish** to run speaker analysis and transcription locally. An underlined time plays eight seconds of the original source. Tap a speaker label to name them throughout the transcript, change just that line, or mark a new speaker. **Speaker names** edits everyone together. A blank name restores the number.
5. Use **Find** or **Ctrl+F** to jump to a word, name or timestamp. Check the words and speakers against the recording. Choose **Make notes** to index the transcript. Tap an underlined excerpt to hear the original passage and some surrounding conversation. **Save** exports the current text, categories and personal notes.

### Return to a meeting

Codi reopens the last meeting when you return to **Meeting**. **New** starts a separate project. Recording again, opening a WAV or transcribing an earlier take adds it to the current project. Each timed line keeps a separate link to its original recording, even when timestamps repeat. Codi never enrolls a voice or learns names across meetings.

- **Projects** searches titles, transcripts and notes. Choose a row and tap **Open project**. **Delete** removes that project's text, history and unfinished work after confirmation. Audio stays in **Recordings**.
- **Notes** changes the project name and saves your own observations.
- **Review** lets you select a transcript line, assign a category or remove the quotation. Choose **Apply**, then **Save categories**. The local model selects lines for key points, decisions, actions and open questions. It can miss commitments or classify a resolved question as open. Quotations reflect the editable transcript. A typed passage has no recording and appears as **Text only**.
- **Audio** replays tracks and bookmarks. **History** lets you preview and restore older versions. Restoring creates a new revision and leaves the audio alone. Changing a line's timestamp, deleting its original marker or replacing a WAV can disable its audio link.

![Review and correct a note category using the actual transcript](docs/review.png)

**Pause job** stops background transcription while keeping finished clips. **Resume meeting** continues it. You can work in other tabs during transcription. After a restart Codi picks up unfinished jobs, leaves manually paused ones paused and recovers interrupted recordings for review. Use **Recordings** to transcribe a recovered recording when ready. Recovery never starts a microphone.

[Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) estimates up to eight speakers per track. Codi tries Vulkan, then CPU. A single specified speaker bypasses clustering. Select 9–20 for larger groups. Codi uses pyannote and WeSpeaker when Nemotron is off, unavailable, or disagrees with an explicit speaker count. Use **Settings → General** to select CPU only or switch off Nemotron.

Microphone and computer audio are separate sources. Speaker numbers start in order of appearance and stay separate between sources and appended recordings. For example, one microphone can carry all seven classroom voices. Codi flags some ambiguous passages as **Unlabeled**, **Overlap** or **Multiple speakers**. It can also assign a clear-looking label incorrectly. Distant voices, short interjections and simultaneous speech are especially difficult. A conference microphone near the group can improve the input.

### Find and replay recordings

**Settings → Recordings** sets retention separately for new meetings and other new takes. The default is indefinite. If you set a limit, Codi moves expired takes to Trash on the next app launch. This does not change the policy on earlier recordings. **Trash** asks before removing a selected take and all its tracks. Removing audio breaks the associated replay links.

**Recordings** lists the time, mode, duration, tracks and size. Choose a track, then use **Play**, **Pause**, the seek bar or the ten-second jumps. The bookmark menu appears for recordings with saved positions. **Transcribe in Meeting** appends the recording to the current transcript with the current speaker settings. **Open folder** opens the selected take in the file manager. **All files** opens the archive, where you can move or delete takes. **Clear** only clears the current workspace.

The default location is `~/.local/share/codi-voice/recordings/` under the user's data directory. Each take has a private dated folder containing `Microphone.wav` and, when requested, `Computer.wav`. File permissions restrict access to the user account. The audio is ordinary, unencrypted PCM. **Open WAV** adds a private copy named `Recording.wav` to the archive under the new meeting retention policy. The selected original stays where it was. No new recording starts when you open the archive.

| Duration | Microphone only | Microphone and computer |
| --- | ---: | ---: |
| 90 minutes | 173 MB | 346 MB |
| 3 hours | 346 MB | 692 MB |
| 4 hours | 461 MB | 922 MB |

Codi can recover interrupted WAVs it marked during recording. It never restarts the microphone during recovery. It checks each source for clipping, silence and stalls. If a device stops sending samples for five seconds, any working track continues. Codi updates the playable WAV headers during capture about every two seconds. If transcription fails, check the saved tracks before trying again. Interrupted writes can lose recent audio. Losing a device can cut its track short. Recording cannot continue during sleep, hibernation or power loss.

## Install on Ubuntu

Tested with 64-bit Ubuntu 26.04, system Python 3.14, Xfce on X11, PipeWire with PulseAudio compatibility and AMD Vulkan. Allow about 10 GB of free space for downloads and compilation. The tested installation occupies about 4.1 GiB plus caches and recordings. A working Vulkan loader is needed even when selecting CPU inference.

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

Run setup as your regular user. It creates an app-specific Python environment, checks downloads against [SHA-256 digests](tools/artifacts.json), builds Whisper and [NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp) for this CPU and Vulkan, and stages English OCR from Ubuntu packages. It uses the configured Ubuntu package sources to download missing build tools and OCR packages without installing them system-wide. The first setup requires network access.

To refresh only the Python app, icon and desktop entry after a source change, run `python3 tools/setup.py --app-only`. Reopen Codi to load updated code. For changes to dependencies, run the full setup. Upgrades from 0.1 or 0.2 require the full setup for the speaker models and runtime. The `--artifacts DIR` option reads files listed in the manifest from a local directory. Ubuntu and Python packages are handled separately.

### Shortcuts

Bind one of these commands in your desktop's keyboard settings. No global shortcuts are assigned during installation.

| Command | Result |
| --- | --- |
| `~/.local/bin/codi-voice --dictate` | Start or finish dictation |
| `~/.local/bin/codi-voice --talk` | Open Talk |
| `~/.local/bin/codi-voice --screen` | Open Screen with no automatic capture |
| `~/.local/bin/codi-voice --notes` | Open Meeting with no automatic recording |
| `~/.local/bin/codi-voice --chats` | Browse saved chats |
| `~/.local/bin/codi-voice --recordings` | Open the audio archive |
| `~/.local/bin/codi-voice --stop` | Stop a local operation |

## Saved conversations

![A synthetic QCodex conversation and a local draft waiting for review](docs/chats.png)

Open **Chats**, choose a server, then use **Recent**, **Archived**, title search and **More chats**. Codi lists the selected local profile's saved conversations across projects. This does not sync another computer or the ChatGPT website. **Earlier** loads older turns. Only user and assistant text and attachment placeholders appear. Command results, private reasoning and inline media are omitted.

**Read aloud** speaks the selection or latest reply locally. To hear new replies to your own sends while the conversation has focus, enable the Chats option under **Settings**. Each server and conversation has its own in-memory draft. Dictate or type, then use **Review & send** to check the server, conversation, project and text. Only the reviewed text goes into the new chat message. The selected provider can use account credits.

- **New chat** starts a saved conversation on first send, using Codi's own workspace and a read-only file sandbox.
- Continuing a project uses its context, tools and permissions. **Review update** adds guidance to a running task only when the server accepts input for the same turn. Use the original client for approvals, other input requests or cancelling a task.
- Archived and child conversations are view-only. Codi checks the destination before sending. It never retries a send automatically. If the connection drops or you stop waiting, refresh before trying again. An accepted task can continue when you close Codi.

### One-off requests and setup

Choose **Ask QCodex**, review or edit the text, choose the account, then tap **Send once**. In **Screen**, review the snapshot, check the image sharing box and tap **Send with image**. The local **Ask locally** button keeps it on this device. The request uses the selected account's model, usage limits and data policy. Codi sends no audio or prior conversation as part of that request. The assistant runtime may include its own instructions and metadata.

The bridge uses the [Codex app server](https://learn.chatgpt.com/docs/app-server) protocol with two independent local Unix sockets. The tested runtimes are version 0.179.0. Sign in using the relevant launcher first.

| Choice | Launcher under `~/.local/bin` | Expected profile |
| --- | --- | --- |
| QCodex Pilot | `qcodex-pilot` | `~/.local/share/qcodex/codex-home` |
| OpenAI Codex | `codex` | `~/.codex` |

If an assistant is unavailable, start it with `qcodex-pilot app-server daemon start` or `codex app-server daemon start`. Run `~/.local/bin/codi-voice --probe-assistants` to check both running servers. This opens empty, temporary threads without submitting model prompts. A successful probe checks the protocol and profile. Account balances and hosted model capabilities require separate checks.

**Ask QCodex** requires an isolated temporary read-only thread with the expected provider. Text requests expose zero dynamic tools. Attaching a picture adds one tool that can suggest a marker. The assistant cannot operate the mouse or execute a command through that tool.

## Privacy and limitations

- Local speech, vision and notes run on this computer. The local model listens on a private Unix socket and sleeps after two minutes idle. Codi installs no login service.
- Capture brings the chosen app forward, checks its identity and reads its visible rectangle. A missed focus change stops capture. Overlays and notifications inside it can appear in the image. Keep sensitive material out of view. Review the image before sending. Leaving Screen clears its snapshot and conversation.
- For a proposed click, Codi looks for one nearby matching label with local OCR. An uncertain result requires tapping the image. Check the red marker even when a label matched. One confirmation permits one click. If the window or image changes, capture again. Animated windows may be rejected. X11 does not provide a secure input boundary.
- Paste uses the system clipboard and checks the foreground window. In recognized terminals Codi flattens line breaks and sends Ctrl+Shift+V. The draft clears after the shortcut is sent. The target application can still reject a paste. Codi never sends Enter. Review the destination and text, especially when using a terminal. Clipboard managers can retain copied data.
- Meeting capture and WAV imports support up to four hours. Other microphone turns are limited to three minutes. Hands-free Talk stops earlier on silence. Timestamps are estimates. Check names, figures and decisions against the audio.
- Meeting transcripts, speaker names, revisions, notes and unfinished work are saved unencrypted in `~/.local/share/codi-voice/meetings/projects.sqlite3` with user-only permissions. Audio retention does not erase text. Use **Projects → Delete** for the project and **Recordings → Trash** for audio. Text drafts and local answers outside Meeting live in memory. The original microphone audio is retained separately. Temporary processing clips normally disappear after use, though a crash can leave files in the private cache. Exports, clipboard managers, assistant history and hibernation have separate retention behavior.

## Components

[whisper.cpp](https://github.com/ggml-org/whisper.cpp) handles speech, [llama.cpp](https://github.com/ggml-org/llama.cpp) runs [Qwen3.5 4B](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF), [Piper](https://github.com/OHF-Voice/piper1-gpl) uses the [LJSpeech medium voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/ljspeech/medium), and [Tesseract](https://github.com/tesseract-ocr/tesseract) checks control labels. [sherpa-onnx](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html) uses [pyannote segmentation](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models) and [WeSpeaker embeddings](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) locally. Their respective licenses apply. Model weights and third-party runtime binaries are downloaded during installation.

See [validation and benchmarks](docs/validation.md) for test commands, measured timings and known limits.
