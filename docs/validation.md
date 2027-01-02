# Validation

Run the checks from the repository root. The full suite uses the installed app environment.

```bash
app="${XDG_DATA_HOME:-$HOME/.local/share}/codi-voice"
"$app/venv/bin/python" -m unittest discover -v
~/.local/bin/codi-voice --doctor
```

The unit suite covers microphone gating, resampling, WAV recovery, speaker assignment and corrections, GPU fallback, prompt assembly, private file writes, account separation, pagination, stale messages, cancellation and marker validation. PCM tests use NumPy. No microphone or logged-in assistant is needed.

## Isolated desktop and audio

The desktop fixture needs Xvfb, xauth, xfwm4 and dbus-run-session. The audio fixture uses pulseaudio-utils and a temporary PulseAudio server with two synthetic devices. If the server binary is missing, the script downloads and extracts the Ubuntu pulseaudio package into a temporary directory.

```bash
out=$(mktemp -d)
CODI_TEST_LONG=1 bash tests/check-gui.sh "$out"
CODI_SAMPLE_SCREEN="$out/test-window.png" CODI_TEST_CPU=1 \
  dbus-run-session -- bash tests/check-audio.sh
```

The desktop check starts a disposable X11 display, tests paste and focus changes, clicks a scratch button once, and checks that a stale screenshot blocks a second click. It also checks mode changes, tap-to-name, correction of one turn, archive playback controls, hands-free focus loss and assistant cancellation. Its chat fixture uses synthetic messages and mocked speech output. It tests switching accounts, preserving unsent drafts, read-only archives and send review. The optional long test renders a three-hour timeline with 3,600 active timestamps. Keep the generated PNG and JSON together for the audio and vision check.

### Quick Dictation

Run `/usr/bin/python3 tests/panel_smoke.py` on an Xfce installation with Xvfb, xauth and dbus-run-session. It creates a temporary home and desktop, installs the launchers without downloading models and verifies the panel order, tooltip setting, duplicate protection and remembered removal.

With the installed speech tools, Xfce Terminal and the isolated audio software available, run

```bash
out=$(mktemp -d)
for scale in 1 2
do
  GDK_SCALE=$scale G_DEBUG=fatal-criticals dbus-run-session -- bash tests/check-audio.sh --quick "$out/quick-$scale"
done
```

This uses local synthetic speech and a disposable test document. It checks that Finish opens an editable review, a rapid extra Finish cannot paste, each new take is fresh, and canceling releases the microphone while preserving the configured audio retention. It also verifies that a lock or a changed destination stops a queued paste.

The second half uses an inert test program in a private Xfce Terminal. It checks focus loss, a one-line paste with control characters removed, one explicit Enter even after two taps, and an explicit Ctrl+C. No account or live agent is required. The unit suite covers the panel installer, opt-out, window identity, ambiguous tabs, foreground processes and managed policy gates.

### Pointer checks

Use the dedicated pointer fixture for scale and overlap checks.

```bash
for scale in 1 2
do
  GDK_SCALE=$scale CODI_TEST_POINTER=1 bash tests/check-gui.sh "$out/scale-$scale"
done
```

The test uses five inert buttons in another process on the disposable display. In an earlier build a reviewed click intended for the fifth button reached the second under 2× GTK scaling. A popup could also receive it while its parent kept keyboard focus. The corrected path converts from logical to physical coordinates and checks the window under the pointer. The Ally reached each intended button once at both 1× and 2×. A changed scale, a held Shift key and a popup over the last button all stopped the click. The popup test uses a new snapshot with the popup already present. A separate Ally check used a fresh Chromium profile with five local HTML buttons. All five received one click each at both scales. This caught a case where rounding an odd physical coordinate to a whole logical unit needlessly rejected a valid click. The dedicated fixture now also covers that position. These checks reduce accidental input. X11 can still change between observation and dispatch.

The audio check synthesizes both sides of a conversation, plays into the isolated devices, captures each channel and transcribes it. It checks a spoken reply, meeting notes, a build number and a name in the test window, and the final marker against the button's actual bounds. The optional CPU check repeats a vision question on the CPU. No physical microphone, speaker or real meeting is used. Speech output can vary. Early runs occasionally lost an opening word or misheard a name. Wait for **Listening** before speaking.

For the separate label check run `"$app/venv/bin/python" -m tests.screen_labels`. The Ally centered all 16 synthetic labels at two font sizes with light, dark, inverted and outlined controls. Duplicate, mixed-color duplicate, partial and missing labels all needed manual placement. A desktop run found that an outline could hide a focused button from the local OCR engine. Codi now checks extra masks that remove long lines and consider contrasting text. If detections disagree, the coordinates remain unconfirmed. The model and the click reviewer still use the original captured image. OCR can miss a second label or confuse text with a button. Always verify the selected point yourself.

### Numbered controls

Run `CODI_TEST_NUMBERS=1 bash tests/check-gui.sh "$out/numbers"` at 1× or 2×. For speech, use `dbus-run-session -- bash tests/check-audio.sh --numbers "$out/spoken"` with the local voice and recognition files installed.

The Ally exercised separate GTK processes and a disposable accessibility bus. Ten controls appeared, including two with identical names. A hidden button, a disabled button and an entry were excluded. The checks covered badge locations, paging, keyboard selection, Cancel as the default, draft preservation and one confirmed click. Changing only the accessible name during review prevented the click even though the pixels matched. The audio test sent generated “Show numbers” and “Number three” through a virtual microphone and local Whisper Small on CPU. It checked the two saved takes and canceled the resulting review. A separate Chromium check found five local HTML buttons at both scales with desktop accessibility enabled and no forced renderer flag.

### Lock, sleep and track timing

```bash
dbus-run-session -- bash tests/check-audio.sh --presence "$out/session"
```

This check runs the GTK app and the installed audio helper against virtual devices. A disposable D-Bus session supplies the screensaver and power signals. The test never locks or sleeps the real computer. It checks the clearing of Shared text, cancellation of pending desktop actions, stopping personal speech and playback, continuing a two-track meeting through lock and saving it on a simulated sleep request. Unit tests also cover wake without prior notification and interruption during a device read. Test the actual desktop locker and hardware sleep separately.

One virtual pair reported 0.08 and 0.56 seconds of written audio when the same bookmark was placed. The old single-clock bookmark would have pointed past the microphone’s recorded position. The new check verifies each position, the recording warning and the independent tracks. Other tests exercise switching tracks, marks after device loss, crash recovery and restoration to a separate library. This preserves source positions. It cannot measure a headset’s internal latency.

### Keyboard and reading access

```bash
CODI_TEST_ACCESS=1 CODI_TEST_ATSPI=1 G_DEBUG=fatal-criticals bash tests/check-gui.sh "$out/access"
```

This test needs AT-SPI 2, its Python GI bindings and XTest. It sends key events to the disposable X11 display and inspects named controls for the test process on its private bus. It checks focus, mode restrictions, keyboard marker adjustment with cancellation, speaker review and replay of the correct source when timestamps match. It also checks Settings save and cancel, text size through 200%, expanded reading, read-aloud source selection, restoring the original window size and every shared prompt. Playback is intercepted to verify the requested text and recording identity. No audio leaves the fixture.

The checks passed at 1280 × 720 and 1920 × 1000 on the development host and at 1920 × 1000 on the Ally. The separate terminal checks cover both accounts at 150% terminal zoom and the focus return shortcut. These tests verify selected accessibility properties and interactions. Independent user testing with actual assistive technologies is still needed.

### Conversation and audio devices

```bash
dbus-run-session -- bash tests/check-audio.sh --soundcheck "$out/check"
dbus-run-session -- bash tests/check-audio.sh --devices
dbus-run-session -- bash tests/check-audio.sh --talk
bash tests/check-pipewire.sh
```

The meeting setup test runs on a disposable desktop with an isolated audio server. It checks silence on one channel while the other receives a generated signal, removes the selected virtual headset, verifies the unavailable choice stays selected, cancels an active level check and verifies only the separate Start recording action saves a take. Opening the dialog, testing and closing create no archived take. The same test passed at 1280 × 720 and 1920 × 1000 on the Ally.

The device fixture adds a disposable headset, removes it while recording and playing, checks that its streams end, verifies the remaining meeting track continues and re-creates the same named device. A previous transport silently moved both streams to other devices in this test. The replacement requests [PA_STREAM_DONT_MOVE](https://freedesktop.org/software/pulseaudio/doxygen/def_8h.html) and [PipeWire routing restrictions](https://docs.pipewire.org/page_man_pipewire-props_7.html) on each stream. The independent PipeWire test runs under Bubblewrap with a private bus, network namespace and no sound hardware. On the Ally, the synthetic monitor received the expected signal and both streams stopped when removed, with a second device still available. These tests do not cover a real headset changing between Bluetooth profiles, a driver that repurposes an existing route or audio remapping outside the app.

The device and PipeWire tests also record playback from the virtual output monitor and compare every source sample at four positions. The PipeWire test sets its private server to 16 kHz for this part so resampling does not change the values. The positions include 1.001 seconds and a clip that ends at the end of a WAV. Before the change the PulseAudio monitor lost up to 20 ms at stream startup. A floating-point conversion could also start playback one sample early. Codi now rounds to the nearest frame and sends a 40 ms silent lead-in to the output. That silence is outside the requested excerpt and never enters the source file. Each backend passed three consecutive runs on the Ally. The unit test checks exact pipe output and playhead positions at 8, 16, 44.1 and 192 kHz. Actual speakers and Bluetooth headsets can add their own delay.

The Talk test sends Codi's own spoken output through a delayed virtual microphone, adds a second synthesized voice during the reply and checks for an interruption, live draft, saved original WAV and recognized follow-up. One Ally run stopped speech about 240 ms after starting the second virtual player. The follow-up correctly mentioned a camera and Friday. A CPU-only echo control completed without an interruption. A single latency sample includes player startup and varies with load. The desktop suite independently checks the touch control, opt-in history and focus loss at 1920 × 1000 and 1280 × 720.

Run the filter measurements in the [speech fixture environment](#repeatable-speech-fixture). Use `--clips DIR` to reuse an existing set of 21 generated clips. An alternate seed changes the simulated delays and room responses.

```bash
PYTHONPATH="$qa/packages" "$app/venv/bin/python" -um tests.speech_filter --seed 386 --count 35
PYTHONPATH="$qa/packages" "$app/venv/bin/python" -um tests.speech_filter --seed 587 --volume .14
```

Each case runs with and without a second voice. Test signals include direct echo, clock drift, light and heavy reflections and an independent voice without playback bleed. Simulated delays range from 40 to 1,400 ms. A trigger before the added voice counts as false. The timing metric ends when the gate fires. It does not include speech recognition. During development, one 350-case run on freshly generated voices detected all 175 normal-volume interruptions, with 3 false triggers among 175 controls. At 0.14 instead of 0.45 voice amplitude, a separate run with the fixed clips detected 60 of 70 interruptions and no false triggers among 70 controls. All ten misses involved simulated room reflections. The release uses a longer onset only during uncertain echo matches. We tested three further syntheses with 25 cases per condition and seeds 377, 454 and 531. The same 375 controls were paired with both volumes. We counted 375 of 375 normal-volume interruptions, 311 of 375 quiet ones and zero false triggers on the paired controls. These were tuning fixtures, so the numbers are regression checks. Repeated synthesis, distance and microphone gain can change these outcomes. A real handheld in a room with people still needs acoustic testing.

### Dictation

```bash
out=$(mktemp -d)
CODI_TEST_INPUT=1 bash tests/check-gui.sh "$out"
dbus-run-session -- bash tests/check-audio.sh --dictation "$out"
```

Use an X11 test stack with AT-SPI 2, including `gir1.2-atspi-2.0`. The first test checks the real key chord, conflict detection, repeat suppression, release and busy-state handling. It uses a separate GTK process for paste, verifies the exact range, removes it, refuses a same-length edit and blocks a recognized password field. The second test also synthesizes a spoken phrase, sends it through a private remapped source and holds the actual key chord. It checks for live words, an unchanged draft during recording, a final transcript, a single archived take and undo. Both runs passed on the Ally. The held key can defer GTK focus notification on Xfce. The shortcut checks whether the window manager has made Codi the active visible window before it opens the microphone.

The 16-second preview benchmark returned ten partial updates on each backend. The first arrived at 1.49 seconds on Vulkan and 1.76 seconds on CPU on the reference device. For eight generated English phrases with uncommon terms, two different syntheses went from one and zero exact spellings to seven and eight with vocabulary hints using Small. Four unrelated controls acquired no hinted terms. These are exploratory examples from a single synthetic voice. Speech testing also produced a missing S in HTTPS and incorrect punctuation. Codi leaves the result editable and lets the speaker review the original recognition.

### Meeting projects

`CODI_TEST_LIBRARY=1 bash tests/check-gui.sh "$out"` exercises a 131-project library with 130 synthetic transcripts of 1,694 linked lines each. On the Ally at 1280×720 and 1920×1000, the test changed tabs during a scan, canceled a delayed search, simulated storage errors and switched pages in projects, quotations, bookmarks and revision history. It checked a full quotation against the second of two recordings with the same timestamp using a playback spy. Closing the excerpt stopped the request and kept the edited notes. A failed save left the original title and document intact and retry committed one revision. Separate tests replace a valid WAV with another between selection and playback, change the selected revision during a delayed read, fail a database commit and reject an oversized worker result.

The desktop fixture reopens a saved meeting and uses a real pointer event to select the action item about bringing cameras on Friday. It checks the playback request against the expected source file and range using a playback spy. It also selects a new category in Review, edits the linked line, pauses and resumes a worker, switches to Dictate and verifies the other draft and concurrent meeting edits survive. The audio fixture separately uses the installed Qwen model for extractive notes and verifies each selection has a valid source link.

The synthetic call separates “Team agreed to use blue for the new logo” from “The meeting is over.” The first sentence appeared under Decisions. Morgan’s Friday review appeared under Action items. A separate text fixture asks the installed model to index one timed turn with an agreement, a commitment and a question. Each returned quotation must match a different portion of the transcript and point to the same original recording. This tests selection and linking. Playback has turn-level timing. The desktop checks also filter and recategorize a single sentence, then save and discard sample assistant replies without changing linked notes.

Run `CODI_TEST_NOTE_REVIEW=1 bash tests/check-gui.sh "$out/notes"` to stop between note batches, relaunch, simulate a failed save and retry without running inference a second time. A comparison shows new quotations separately. The test keeps earlier manual categories by default, cancels a proposed replacement and retrieves the previous revision after an intentional replacement. Separate unit tests cover invalid cache entries, a changed source identity or revision, a failed commit, deletion and previous whole-turn quotations.

Run `"$app/venv/bin/python" -m tests.notes_check --turns 6369` for the installed Qwen model or use `--turns 300 --cpu` for the shorter CPU check. The generated text has timestamps but no recorded voices. Each run closed the model and reopened the saved project after two batches, then reused those batches. The Ally GPU run completed 73 batches in 519.42 seconds. It checked the exact transcript source of 313 quotations, including 85 action items, 43 decisions and 42 open questions. Across 256 deliberately scripted examples it missed none of the expected direct cues and promoted none of the two counterexample templates to a commitment. The concurrent CPU run completed four batches in 212.58 seconds, checked 20 quotations and passed 13 scripted examples. These are different workloads. The figures do not measure free-form meeting accuracy, correctness of every suggested category or audio recognition.

A short speech-like text sample exposed a model omission after the first twelve selections on both CPU and Vulkan. A second pass over every batch checks direct English cues for commitments, decisions and some future questions. It also limits unsupported task and decision labels. For instance, the sample picked up a vote against a change, an agenda assignment and a later survey question. An announced appointment time can be a key point without being a decision. The rules can still miss context and cannot tell whether someone answered a question later.

Storage tests reopen the private database, replay a checkpoint after interruption, reject duplicate completion and refuse changed or missing audio. A restored revision keeps its original utterance IDs. Interrupted recording recovery never opens a new audio stream. The model's category choices need human review. It marked an already answered question as open in one synthetic conversation.

Set `CODI_TEST_LENGTH=1` for the 3,600-timestamp open, find, wrap and clear check alone, or `CODI_TEST_LONG=1` to include it in the full suite. Add `CODI_TEST_PROFILE=1` for call timings. The test includes fixed waits for GTK events. On the Ally one full run took 26.10 seconds for this step during simultaneous long meeting processing. The profiled repeat took 1.83 seconds. Twelve more isolated checks alongside the audio and model suite took 1.78–2.19 seconds. The delay in the first run remains unexplained.

The touchscreen check leaves the pointer over **Read aloud** for 950 ms. The description must be available to accessibility tools and no tooltip window may appear. Codi uses accessibility descriptions in place of hover popups throughout the app.

The swipe test sends real X11 button and motion events on a disposable display. It checks scrolling, selection mode, selective copy and tap-to-play. It exercises the pointer compatibility path. The built-in digitizer still needs a hands-on check. The window picker must return the exact chosen X11 window and attach the image to the local question. Set `CODI_TEST_LOCAL_MODEL="$app"` on the GUI command to run that interaction through the installed model. The Ally's Qwen read the correct owner and build number. In a separate, authorized live test, the QCodex account also read both fields in a synthetic window. The automated suite sends no requests to a hosted model.

### Encrypted project recovery

```bash
"$app/venv/bin/python" -m unittest -v tests.test_backup
GTK_USE_PORTAL=0 CODI_TEST_BACKUP=1 G_DEBUG=fatal-criticals bash tests/check-gui.sh "$out/project"
"$app/venv/bin/python" -m tests.backup_large "$HOME"
```

The last command needs an existing scratch volume with more than 5 GiB free. It creates a temporary directory there and writes generated non-speech PCM directly to two full-duration WAVs. On the Ally the 929,392,767-byte backup took 1.26 s to create with readback, 0.55 s to open and verify and 0.82 s to restore. Peak process memory was 123.6 MiB. The comparison checked the hashes of both four-hour files, 7,200 linked timestamps, 102 note references, bookmarks and five revisions in a second library. These are one run's local filesystem timings with possible caching. They measure file handling separately from recording or recognition.

The desktop test exercises the real Projects notebook, system file chooser, masked entries, confirmation mismatch, verification without import, restoring an independent copy, playback behind an action and absence of the feature under a files-only policy. It passed on the compact and full-size development displays and on the Ally's isolated test display. The unit fixtures check cross-library replay with disconnected originals, matching timestamps, changed media, received retention, canceled or interrupted copies, simulated space and database failures, existing destinations, format limits, passphrase and integrity errors, and cleanup after killing the process during audio and database writes. These checks do not establish independent security review. See [the backup guide](backups.md).

### Storage failures and recovery

```bash
CODI_TEST_STORAGE=1 bash tests/check-gui.sh "$(mktemp -d)"
dbus-run-session -- bash tests/check-audio.sh --crash
```

The first command isolates the meeting tests. It opens competing windows, attempts to load a broken database, interrupts the final save, edits the draft, retries once and rejects changed audio. It verifies that a damaged computer track leaves the microphone available and that a failed update to job state can be retried. It then damages one revision in a temporary project and restores the preceding version through History. The regular desktop suite includes these checks. Unit tests also limit the SQLite page count to force a database-full error during the final transaction, check progress and retry. A separate test simulates a failed disk sync during bookmark replacement.

The second command runs an isolated capture in a child that exits between two header updates without closing its files. The parent checks both recovered WAVs against the whole samples on disk, reopens the project and bookmark and checks that no microphone stream restarts. On the Ally one run recovered 5.12 seconds of microphone audio and 5.20 seconds of computer audio. Each included 0.88 seconds after the prior checkpoint. A process crash leaves the OS page cache intact. A power failure, failing drive, remote filesystem or damaged database requires separate testing and a backup.

### Retention and privacy

Run `bash tests/check-retention.sh` with bubblewrap. The test uses a private home and the desktop Trash implementation. Of five expired recordings it moves only one. The others have a paused job, an unrelated file, invalid identification or a simulated Trash failure. It then verifies an individual limit change, rejection of an outdated review, removal of progress and a reviewed move of a previously protected take.

The storage desktop suite checks delayed startup, cancellation on close, recording status filters, the confirmation flows and fixed limits at 1280 × 720 and 1920 × 1000. In a separate Ally timing check, 10,000 tiny generated recording folders took 0.046 seconds to enumerate, sort and inspect the first 40 entries, 0.36 seconds to check for recovery and expiration, and 0.93 seconds to scan all retention details. The filesystem cache was warm. Those timings exclude drawing and moving files to Trash. Full scans run in the background.

Timing tests check that Whisper writes through a link to an anonymous file and cannot reuse partial GPU results on a CPU retry. With generated English audio and a vocabulary prompt on the Ally, CPU and GPU-preferred Whisper Small each returned 13 tokens and the same 3.24-second interval. These tests do not cover swap, crash dumps or backups.

### Support and damaged preferences

Run `codi-voice --support` without a desktop. It returns JSON and exits with 0 when no category reports `check`, 1 when a check needs attention, or 2 for a policy refusal. A limited recording duration and absent optional components are advisory. Missing user folders on a fresh install are reported as `new`. This is a presence and permission check. Use the managed verifier to validate a packaged installation against the signed inventory.

Unit tests use sentinel text in place of device names, paths and messages. They check the report schema and deny subprocesses and sockets. The storage desktop test exercises damaged preferences, blocked recording, confirmation, a byte-for-byte recovery copy, a failed startup dialog, the report preview, export and cancellation. The Work dialog separately checks the damaged settings gate before opening its microphone. With reviewed settings, its virtual input test checks a spoken question and the resulting saved Chats take. The managed test denies export without the files capability. Shared sessions cannot create a report. The check reads saved preferences and filesystem metadata, excludes the contents of the archive, project database and message history, and leaves the data directories untouched.

## Shared and managed profiles

Run `CODI_TEST_SESSIONS=1 G_DEBUG=fatal-criticals bash tests/check-gui.sh "$out/logins"`. This launches separate processes on one disposable desktop. Shared first prevents dictation, Chats and the assistant probe from opening personal data. Personal first blocks Shared. A second invocation in the same mode reaches the existing window. On the Ally and the development machine, four simultaneous starts per run admitted one mode each. Exit and forced termination released the session lock. A simulated earlier client on the session bus also blocked Shared.

The keyboard fixture holds F8 for 1.1 seconds to check that repeat does not retrigger the microphone. It cycles through eight story prompts, twelve sets of words and twelve riddles with answers in large text, checks that the window and speaking targets stay in place and verifies that switching activities removes the last person's words. The separate desktop test also exercises the riddle controls with the microphone disabled.

Run `bash tests/check-policy.sh` with bubblewrap and an available user namespace. It mounts a disposable home and a scratch `/etc`, maps the fixture owner to the namespace's root user and exercises the actual launcher. It checks the [four examples](deployment.md), rejects invalid installations and verifies that denied startup actions leave the test home untouched. It never changes the host policy.

Run `CODI_TEST_POLICY_CHANGE=1 GTK_USE_PORTAL=0 bash tests/check-gui.sh "$out/changes"` for changes to a policy in a disposable home. A native export dialog must close without creating the file and the active meeting edit must reopen. Unsafe permissions on the file end Shared and clear the text. A repaired policy cannot reactivate that session. The separate launch test exercises a second command delivered to the existing process over the session bus.

The Ally's `--presence` test also replaced the allowed audio capabilities with an empty list during a live two-track virtual take. With GTK events intentionally withheld, both capture streams disappeared and both WAVs reopened 0.30 seconds after the change in one run. The app required a restart after processing resumed. This is a measured test result with simulated devices.

On the Ally, the Shared window cleared previous text on focus loss, cancellation, the next idea and timeout. The fixture uses an accelerated idle timer. The audio fixture uses a private virtual microphone with a synthesized phrase, the installed recognizer and an anonymous audio file. The archive directory was unchanged. The desktop tests also exercised denied screen, paste, click, import, export, account and agent actions in managed mode. They do not test an OS kiosk, an actual child, physical input devices or enterprise identity infrastructure.

### Offline releases and rollback

The terminal fixture changed the active policy with a real embedded client on an isolated network. Both installed runtimes, in each provider configuration, closed the terminal and its private listening socket. The fixture separately exercised ordinary new and resumed threads, reviewed updates and command and file-change requests.

The packaged 0.23.0 run verified all 2,091 signed-manifest entries in the test namespace and checked a 59-component CycloneDX inventory. The test removed the active policy during Shared and changed it during a managed meeting session. Both original windows became hidden. The restart notice appeared in each case. The fixture checked the offline inference engines and rollback with independent user state.

Run `bash tests/check-managed.sh` on the Ubuntu 26.04 x86-64-v3 target with GnuPG, Bubblewrap and private user namespaces. It refuses to run as host root. It generates a temporary test key inside an isolated filesystem, stages inert files, checks signature and digest mismatches, rejects modified content, links, a writable keyring, a conflicting launcher, invalid policy and a mismatched validator. It switches between versions and rechecks an earlier one. No test key or signed copy is retained.

For the full check, supply an unsigned output directory from the [offline build](managed-build.md). Set `CODI_TEST_DISK` to a local disk with at least 12 GiB free and `CODI_TEST_GUI=1` for Xvfb. In the isolated test on the Ally, two separate builds using the same builder and pinned inputs produced identical receipts for 179 engine files and identical manifests for 2,071 files in version 0.12.0 with Parakeet. We checked the 59-component inventory against the [CycloneDX schema](https://cyclonedx.org/schema/bom-1.6.schema.json). This result covers one host and toolchain.

The test verified every installed file, started both Managed and Shared windows at 1280 × 720, exercised policy refusal and ran 26 local checks in the 0.30 build. The packaged Python environment loaded GTK and VTE, ran the audio client check, synthesized speech and used Whisper, Parakeet, Nemotron and the separate WeSpeaker process. Tesseract and local CPU vision read “Save draft” from a generated image. Rolling back preserved a separate user-state marker. A separate native runtime test recognized speech and identified a speaker on both CPU and Vulkan. These checks used a temporary namespace with no external network or physical sound hardware. They do not establish unprivileged access on every OS image, key management, database downgrade compatibility or production authorization.

## Assistant bridge

With bubblewrap and a compatible native app-server binary, run the loopback checks once per installed runtime.

```bash
for home in "$HOME/.local/share/qcodex/codex-home" "$HOME/.codex"; do
  bash tests/check-bridge.sh "$home/packages/app-server-daemon/current/bin/codex" "$app/venv"
done
```

These exercises use an isolated network namespace, a new home and a local synthetic provider. The native app server runs in each provider configuration. The tests verify isolated text and image requests, marker proposals, saving and reopening, pagination, title search, conversation context, stale-turn rejection, updates to a running turn and read-only archives. The synthetic provider serves HTTP event streams. Some clients log WebSocket connection attempts before falling back to HTTP. No hosted inference is involved. To check two existing signed-in servers without submitting a turn, use `~/.local/bin/codi-voice --probe-assistants`.

### Work reports and voice

```bash
out=$(mktemp -d)
bash tests/check-audio.sh --work "$out"
```

On the Ally the Work fixture passed four synthesized questions from a virtual microphone through capture, local recognition, explicit review and Ask. It verified one saved Chats recording per question. The test found Astra from a worker nickname, refreshed the list of projects asking for input and isolated the labeled 4090 worker needing approval. The fourth question, “Tell me what Astra is working on”, triggered actual speech playback after Ask. A second transcription of the private virtual output contained “latest build” from the synthetic job. A separate check with a damaged question opening found an exact nickname for silent status only. The same interface passed at 1280 × 720 and 1920 × 1000. The server in this fixture supplies synthetic worker labels and status flags. Unit tests exclude preview text, project directories and model names from GPU matching, and distinguish an idle job from one with a pending request. The isolated GTK fixture checks name ambiguity, rerouting, clearing an outdated proposal, preserving an existing draft, stopping at the review screen and speaking a followed result once. Separate unit tests cover stale state, interruptions refused by policy and changed report targets.

The local Work vocabulary was chosen on 42 generated clips. For a separate check, three other Piper voices read ten work requests each. Each had a clean and a simulated room version with reverberation, limited bandwidth and noise at 6 dB SNR. Whisper Small with worker names alone matched the intended query, target, spoken-response flag and draft text on 24/30 clean and 8/30 degraded clips. Including the short Work vocabulary raised these to 26/30 and 11/30. Even a clean numeric worker name could be misheard. Review names and instructions before using a draft. These are generated samples, with no live agent requests.

A Work test simulates five dropped connections, makes a newer turn current and checks for exactly one spoken result from the earlier turn and no new turn operations. It opens Following and removes an announcement while retrying. Separate tests simulate more than an hour without connectivity using a test clock, hold announcements through foreground changes, suppress stale reads across a lock and unlock, and reject a result if account membership changes during pagination. These tests leave Wi-Fi connected.

The app-server loopback check above exercises an actual running turn against a synthetic provider. With a one-turn page size, both clients reconnected, paged past the latest reply and found the designated earlier reply. Each installed client listed the active job, interrupted the confirmed turn, reported that outcome to the follower and refused another attempt on the completed interruption. Read-only probes also checked recent and loaded chat lists for both providers on the Ally and an SSH host. Where chats were available the probes exercised the status, tests and changes queries. They did not send instructions or stop existing jobs.

### Approval checks

The bridge fixture starts an offline project with the server set to challenge even a harmless file creation. Each installed runtime was tested in both provider configurations. The check declines or cancels a command, approves a single known file addition, and uses another connection to interrupt a third turn while its request is open. It verifies the exact contents of the accepted file, the absence of the refused file and rejection of repeated or stale decisions. No real workspace or provider account is involved.

The terminal exercise below also checks the disabled default, **Later**, a confirmed addition, return to the exact waiting terminal, a protected voice draft and an externally dismissed request. It treats GTK critical errors as failures. Tests do not demonstrate that arbitrary commands are safe or that a third-party client can transfer its prompt.

### Native terminal and remote work

With Xvfb, GTK and VTE available, run the renderer check using the same offline provider and a fresh home.

```bash
binary="$HOME/.codex/packages/app-server-daemon/current/bin/codex"
out=$(mktemp -d)
bash tests/check-terminal.sh "$binary" "$app/venv" "$out/full"
CODI_QA_SCREEN="1280x720x24 -dpi 144" bash tests/check-terminal.sh "$binary" "$app/venv" "$out/small"
```

The Ally passed with both installed runtimes. The tests exercise touch-compatible scrolling, voice text insertion with zero provider requests before Enter, the visible reply, expansion and switching to the same transcript. The compact fixture initially showed nine lines and hid the reply. It now expands the terminal on open and showed 15 lines. The device's normal two-pane layout showed 13. The separate pseudoterminal check starts a saved chat with an additional project folder and resumes the same ID. The standalone GUI test also verifies single-project filtering and draft separation.

A separate two-machine check used authenticated SSH from the Ally. Both app servers confirmed the selected workspace on empty temporary threads. Closing the test SSH client broke the connection. A fresh connection used a new private socket and returned the correct account's chat list. The temporary server and connection folders were gone after disconnect. This did not submit a user message, test physical touchscreen input or guarantee that a third-party client's pending prompt can be transferred.

## Reference run on an ROG Ally

The test device used a Ryzen Z1 Extreme, AMD RADV Phoenix, Xfce on X11 at 1920 × 1080 and 192 DPI. All five tabs fit in a 1520 × 854 window. The smaller desktop fixture also passed at 1280 × 720 and 144 DPI. The unit suite, desktop and audio fixtures, both loopback runtimes and the two live protocol probes passed. A physical classroom, a real Teams call and hosted inference were outside these tests.

Whisper timings include CLI startup. Each value is the median wall time of three transcriptions of the same 11-second English sample using six CPU threads, beam size one and quantized English models.

| Model | Vulkan | CPU |
| --- | ---: | ---: |
| Small.en Q5_1 | 0.73 s | 2.01 s |
| Base.en Q5_1 | 0.35 s | 0.76 s |

In a separate Qwen3.5 4B test, reading a 930 × 520 example window took 8.27 seconds in the first trial and 3.06 seconds on a repeat. A small CPU-only screen question took 12.65 seconds including startup. The prompts and model state differed across runs. Power limits, model caching and image contents affect latency.

One uncorrected model guess placed a marker four pixels outside the example button. The OCR check centered that same guess inside the button. A distant guess remained unconfirmed. Manual review is still required.

## Meeting speech and fallback

See [model comparisons](benchmarks.md) for three human meetings, controlled seven-voice tests, licensing and reproduction. On the Ally a simulated Parakeet GPU timeout sent a seven-voice recording through the real CPU implementation. Simulating timeouts on both paths sent the same recording to Whisper Small. Both runs and the normal Vulkan path produced seven speaker labels. Unit tests also cover cancellation, malformed output, stalled workers, private staging, checksum changes, missing words and time offsets after shorter retries.

## Long meetings

The two duration tests cover different parts of the application. A long WAV exercises inference, attribution and memory use. The real-time test exercises the live recording path and file checkpoints with two private virtual devices. Neither uses a physical microphone.

### Repeatable speech fixture

For an optional benchmark, use a separate copy of the [Piper LibriTTS test voice](https://huggingface.co/rhasspy/piper-voices/tree/8d2c956a41f53fda9e69322732b123196795ab29/en/en_US/libritts/high) and a temporary package directory. The speech pack includes this voice. The extra scoring dependencies are for testing only.

```bash
qa=$(mktemp -d)
base=https://huggingface.co/rhasspy/piper-voices/resolve/8d2c956a41f53fda9e69322732b123196795ab29/en/en_US/libritts/high
for name in en_US-libritts-high.onnx en_US-libritts-high.onnx.json; do
  curl --proto '=https' --proto-redir '=https' -fL "$base/$name" -o "$qa/$name"
done
(
  cd "$qa" || exit 1
  sha256sum -c <<'CHECK'
9127a559e11603f10b366d1a20ac7426826081dbc521de4c2420c57728d73f0f  en_US-libritts-high.onnx
2efdc6d7f954588b8180132cbd9b8001933fdd00932c92bc92fd0d2028a9eb3d  en_US-libritts-high.onnx.json
CHECK
) || exit 1
uv pip install --target "$qa/packages" rapidfuzz==4.0.1
check_meeting() {
  PYTHONPATH="$qa/packages" "$app/venv/bin/python" -um tests.long_meeting \
    "$qa/en_US-libritts-high.onnx" "$@"
}
check_meeting --speakers 7 --room
check_meeting --speakers 7 --seconds 5400
check_meeting --speakers 4 --seconds 10800
```

Add `--cluster` to reproduce the original pyannote and WeSpeaker baseline below. Add `--cpu` to disable Vulkan. Each scenario uses three rounds of different sentences and speaking order. Long files repeat the script with varied levels and pauses. The app receives one mixed WAV and the true number of speakers. Pass `--auto` to withhold the count. The short room simulation adds unequal volume, delayed reflections, random noise and some simultaneous speech. The fixture never plays through the desktop.

The scoring script matches anonymous labels to synthetic voices once per recording. It counts the dominant speaker by the duration of overlap with each complete reference utterance. A second check aligns case-normalized words to the script and counts exact matches assigned to the right voice. Missing words lose credit. Extra words appear in the transcript count. This measure differs from both word error rate and diarization error rate.

| Input | Correct main speaker | Aligned words with correct speaker | Processing time | Peak worker memory |
| --- | ---: | ---: | ---: | ---: |
| 74 s with simulated noise and overlap, seven voices | 19 / 21 | 219 / 253 | 9 s | 358 MiB |
| 90 min with seven voices | 1,415 / 1,417 | 16,589 / 17,072 | 7 min 55 s | 1,624 MiB |
| 3 h with four voices | 2,765 / 2,789 | 31,049 / 33,234 | 16 min 32 s | 3,156 MiB |

Processing time covers speaker labeling and English transcription, excluding note generation. Each run used one track. The synthetic speech, repeated words and known count make the clean fixtures much easier than an actual meeting. Synthesis timing, room acoustics, voice similarity, device load and power limits change the results. Check important statements against the original audio.

### Speaker analysis on the Ally

With [NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp) 0.4.0 and [Nemotron 3 Diarization Q8](https://huggingface.co/nvidia/Nemotron-3-Diarization), the same long WAVs required 19.55 seconds for 90 minutes and 42.21 seconds for three hours on Radeon Vulkan. This measures speaker analysis alone, using `v3-offline` with a streaming speaker cache. The model estimated seven and four speakers without a supplied count. The dominant label matched on 1,417 of 1,417 turns and 2,789 of 2,789 turns respectively.

Reassigning the **same** Whisper Small segments to these new speaker intervals gave 16,583 of 17,072 and 31,941 of 33,234 aligned reference words with the correct speaker. This isolates attribution. A fresh transcription can differ because the segment boundaries also influence where Whisper cuts the audio. Synthetic results do not establish human meeting accuracy.

The independent meter check feeds one silent and one loud source. The stalled input test stops sending microphone frames while computer audio continues. The desktop check pastes two successive drafts, changes focus, reopens two clips with identical time and speaker labels, and verifies each playback target. No real clipboard, microphone or personal chat is used in these tests.

### Real-time file capture

```bash
dbus-run-session -- bash tests/check-audio.sh --capture --seconds 10
dbus-run-session -- bash tests/check-audio.sh --capture --seconds 10820
dbus-run-session -- bash tests/check-audio.sh --capture --seconds 14400 --auto-stop \
  --fixture seven.wav --playback-fixture four.wav --project --transcribe 7
```

Supply the last command with two synthetic files. Add `--auto-count` to compare automatic counting with the expected count specified by `--transcribe`. Add `--pause 8` to stop advancing both tracks for eight seconds a third of the way through. Add `--backup` to encrypt the finished project with a disposable test passphrase and restore into an empty second library. That check compares every WAV digest and bookmark and resolves every restored utterance. Reserve at least 5 GiB for a full run with backup. The four-hour test leaves stopping to the application. It records bookmarks every five minutes after the first check and exercises a simulated worker restart after speaker processing and the first recognized clip. It checks persistence, reuse of completed stages, duplicate completion refusal and links on each track. Reserve at least 1.5 GiB for the files plus processing space. Shorter tests with `--auto-stop` substitute the test duration for the normal limit.

This exercise uses the same recording loop as the app. It checks the WAV headers while the files are still open, then verifies the final sizes, permissions and signal at the beginning, middle and end. It uses a short synthetic phrase by default. The long run used `--fixture` with a separate synthetic four-voice WAV. Allow about 700 MB of temporary space for the long run. The fixture removes its own files at exit. Normal in-app recordings remain in the Recordings folder.

On the earlier two-track recording implementation a real-time 10,820-second run on the Ally produced two independently playable WAVs. Each contained 10,818.24 seconds of audio in 346,183,724 bytes. The ongoing header, file permission, level, size and beginning/middle/end checks passed. This test used synthetic devices. It did not exercise physical microphone placement, network calling, suspend or a failing battery.

A separate two-track project run on the Ally used Codi 0.8 with seven generated microphone voices, four on computer audio and a fixed microphone count. The 10,820-second test produced 10,818.24 and 10,818.20 seconds respectively. After the simulated worker interruption, Codi reused all three completed stages, refused duplicate completion and reopened 37 bookmarks and 6,369 distinct audio links. The test checked playback destinations at the beginning, middle and end of each track. Parakeet GPU processing with speaker analysis took 587.63 seconds. The result had seven microphone and four computer labels and 35 possible speech gaps. These figures measure a repeated fixture, with no human accuracy rating.

Repeating the same three-hour project test on 0.9 with streams pinned to the selected devices produced 10,818.24 seconds of microphone audio and 10,818.20 seconds of computer audio. The test again verified 37 bookmarks, 6,369 unique links and three reused stages. The GPU pass took 583.75 seconds and reported seven microphone labels, 11 labels overall and 35 possible speech gaps.

The Ally also ran `--capture --seconds 5420 --mic-only --fixture seven.wav --transcribe 7` on a repeating seven-voice test signal. The WAV contained 5,418.28 seconds of audio in 173,385,004 bytes. Headers, permissions and the start, middle and end checks passed. Processing took 487.2 seconds and produced seven microphone labels and 1,502 lines. This run started on the earlier recording implementation with an explicit count. It checks sustained capture and processing, independent of the separate Nemotron auto-count benchmark.

A four-hour real-time run on 0.13 reached the application limit with 14,398.24 seconds per track, 48 bookmarks and 8,473 distinct utterance links. Parakeet and speaker analysis took 1,012.95 seconds including a simulated restart, with 11 speaker labels and 44 possible speech gaps. A newer build opened the older audio, named the final bookmark and located it at 14,098.28 seconds on each track in two projects. A separate 0.20 run with an eight-second pause finished with 10,818.28 seconds on each track and 37 bookmarks. These checks used synthetic audio. The optional second transcription with Cohere on the four-hour audio and the automatic count run on the three-hour audio were paused after checking their saved progress. No restore result is claimed for these two additional runs.

## Selective text export

Run `CODI_TEST_EXPORT=1 GTK_USE_PORTAL=0 bash tests/check-gui.sh "$out/export"` with a disposable display. Choose a single action, switch to speaker numbers and edit the preview. Declining to rebuild it, canceling file selection and trying an existing filename must all leave the edited copy available. The new file must exactly match the preview. Check the original project, previous file and managed denial separately. The policy-change case also revokes permission while the native chooser is open. The storage test checks report export and refuses an existing report name.

## Research archive

Run `CODI_TEST_RESEARCH=1 bash tests/check-gui.sh "$out/research"`. A simulated lecture has 6,369 lines and a recording date set four weeks in the past. A second project has two tracks, different bookmark times and failed transcription. The test restarts the window, names the bookmark, checks both track offsets, stops playback on a selection change, finds “neural networks” and opens the highlighted line. The desktop test substitutes an audio sink to assert the exact source and time. The separate virtual audio test opens both real streams, names a live bookmark and confirms both clocks advance. Unit tests also exercise missing text, repeated analysis, changed media, changed timestamps, malformed labels and verification of a backup with names. No user recordings are needed.

### Another transcript from the same audio

Run `CODI_TEST_REPROCESS=1 GTK_USE_PORTAL=0 bash tests/check-gui.sh "$out/reprocess"`. This checks canceling the Recordings dialog, selecting a separate project from a search result, using another model for one run, and preserving previously corrected words, notes, history and both source clocks. The standard check substitutes recognition. To additionally exercise the real local engines set `CODI_TEST_LOCAL_MODEL` to the app installation root and `CODI_TEST_COHERE_FIXTURES` to a scratch folder with two synthetic 16 kHz mono WAVs named `classroom.wav` and `conference.wav`, each over 30 seconds. The test pauses an actual recognition call, resumes and checks the resulting audio references. It expects the verified Cohere and Nemotron installations and working Vulkan.

In the app environment run `python -um tests.reprocess_check /path/to/synthetic.wav` with the optional English engine installed. Use only a synthetic 16 kHz mono 16-bit WAV at least 60 seconds long. Add `--seconds 78 --cpu` for a short CPU exercise. This sets up an independent private scratch library, marks the recording four weeks old, adds a correction and memo, labels a late bookmark, simulates a worker interruption, compares every source link, backs up the result with a random test password and restores into a second library. It checks that removing the new project leaves the original recording and history available.

On the Ally, a 10,800-second synthetic four-voice WAV with 38 bookmarks took 629.11 seconds for the optional Cohere Vulkan pass including Nemotron analysis, simulated interruption, restart and reopening. The job reused both completed stages, reported four speaker labels and created 2,826 distinct audio links. Before recognition, search found a named bookmark at 10,640.25 seconds. The restored copy resolved the same bookmark at that position and all 2,826 links. All 25 selected excerpts, the original audio digest, its earlier revisions and memo survived. A separate 78-second CPU exercise took 12.50 seconds and verified three bookmarks and 21 links. Neither timing includes the later backup and restore. These are saved-file recovery checks with generated speech. See the [separate human comparison](benchmarks.md#cohere-on-the-ally) for accuracy.

The desktop check on the Ally paused a real Cohere worker on a 79.01-second simulated classroom microphone and a 45.46-second call track. It reopened 33 lines, 11 speaker labels and both bookmark positions, with the expected 33.6-second track difference warning. In separate checks on the classroom fixture, making the Vulkan command unavailable for Cohere used its real CPU path. Blocking both Cohere backends used Parakeet on Vulkan. Both reported seven labels.

### Meeting quotations in a chat draft

Run `CODI_TEST_QUOTATION=1 G_DEBUG=fatal-criticals bash tests/check-gui.sh "$out/quote"`. The synthetic desktop opens both directions of the passage chooser. It checks the source and destination, edits a quotation, switches accounts, changes the active turn during review, simulates a session lock and denies sharing in a restricted profile. An attempted clipboard copy, terminal paste, submission or provider connection fails this test. Unit tests separately change the source recording, project revision and bookmark caption. The terminal test then reviews insertion into a real native client with the loopback provider. It verifies no request arrived and no speaker name was added before explicitly leaving the prompt. No external service receives the fixture.
