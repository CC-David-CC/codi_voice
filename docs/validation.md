# Validation

Run the checks from the repository root. The full suite uses the installed app environment.

```bash
app="${XDG_DATA_HOME:-$HOME/.local/share}/codi-voice"
"$app/venv/bin/python" -m unittest discover -v
~/.local/bin/codi-voice --doctor
```

The unit tests exercise microphone gating, resampling, transcription segmentation, GPU fallback, prompt assembly, private file writes, assistant isolation, cancellation and marker validation. The three PCM checks need NumPy. The remaining tests also run with plain system Python.

## Isolated desktop and audio

The desktop fixture needs Xvfb, xauth, xfwm4 and dbus-run-session. The audio fixture uses pulseaudio-utils and a temporary PulseAudio server with two synthetic devices. If the server binary is missing, the script downloads and extracts the Ubuntu pulseaudio package into a temporary directory.

```bash
out=$(mktemp -d)
bash tests/check-gui.sh "$out"
CODI_SAMPLE_SCREEN="$out/test-window.png" CODI_TEST_CPU=1 \
  dbus-run-session -- bash tests/check-audio.sh
```

The desktop check starts a disposable X11 display, tests paste and focus changes, clicks a scratch button once, and checks that a stale screenshot blocks a second click. It also checks mode changes, draft handling, hands-free focus loss and assistant cancellation. Keep the generated PNG and JSON together for the audio and vision check.

The audio check synthesizes both sides of a conversation, plays into the isolated devices, captures each channel and transcribes it. It checks a spoken reply, meeting notes, a build number and a name in the test window, and the final marker against the button's actual bounds. The optional CPU check repeats a vision question on the CPU. No physical microphone, speaker or real meeting is used. Speech output can vary. Early runs occasionally lost an opening word or misheard a name. Wait for **Listening** before speaking.

## Assistant bridge

With bubblewrap and a compatible native app-server binary, run the loopback checks once per installed runtime.

```bash
for home in "$HOME/.local/share/qcodex/codex-home" "$HOME/.codex"; do
  bash tests/check-bridge.sh "$home/packages/app-server-daemon/current/bin/codex" "$app/venv"
done
```

These exercises use an isolated network namespace, a new home and a local synthetic provider. They verify the text request, image input, tool list, marker proposal and result. They do not exercise hosted inference. To check two existing signed-in servers without submitting a turn, use `~/.local/bin/codi-voice --probe-assistants`.

## Reference run on an ROG Ally

The test device used a Ryzen Z1 Extreme, AMD RADV Phoenix, Xfce on X11 at 1920 × 1080 and 192 DPI. All four tabs fit in a 1520 × 854 window. The unit suite, desktop and audio fixtures, both loopback runtimes and the two live protocol probes passed. A real Teams call and hosted image understanding were outside this test.

Whisper timings include CLI startup. Each value is the median wall time of three transcriptions of the same 11-second English sample using six CPU threads, beam size one and quantized English models.

| Model | Vulkan | CPU |
| --- | ---: | ---: |
| Small.en Q5_1 | 0.73 s | 2.01 s |
| Base.en Q5_1 | 0.35 s | 0.76 s |

In a separate Qwen3.5 4B test, reading a 930 × 520 example window took 8.27 seconds in the first trial and 3.06 seconds on a repeat. A small CPU-only screen question took 12.65 seconds including startup. The prompts and model state differed across runs. Power limits, model caching and image contents affect latency.

One uncorrected model guess placed a marker four pixels outside the example button. The OCR check centered that same guess inside the button. A distant guess remained unconfirmed. Manual review is still required.
