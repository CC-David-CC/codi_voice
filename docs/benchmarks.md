# Which speech model should I use?

For a recorded English meeting, start with **Automatic** and install Parakeet if space permits. Keep **Nemotron** on for automatic speaker labels. Enter the number of microphone speakers when you know it. If people interrupt each other a lot, compare **Whisper Small**. Neither model reliably separates simultaneous words. Keep the recording, listen to quoted evidence and correct consequential errors by hand.

The measurements below come from a Ryzen Z1 Extreme ROG Ally on Ubuntu 26.04 with RADV Phoenix. The native ASR models and Nemotron diarization used Vulkan. WeSpeaker used the CPU. Results are specific to these versions, inputs and scoring rules.

## Three human meetings

We evaluated the same 78.3 minutes twice, using one distant array microphone and a mixed headset channel for each meeting. The [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/download/) provided 12,664 normalized reference words per channel across ES2004a, TS3003a and EN2002a, each with four speakers. 3,821 reference words had another active speaker at their midpoint. These are English adult meetings. A child's voice, a particular room, other languages, accents and specialized vocabulary need separate evaluation.

| Speech model | Distant WER ↓ | Headset WER ↓ | Distant word + speaker ↑ | Headset word + speaker ↑ |
| --- | ---: | ---: | ---: | ---: |
| Parakeet TDT v2 Q8 | 33.42% | 28.29% | 55.40% | 61.76% |
| Whisper Small.en Q5 | 41.91% | 31.63% | 45.59% | 55.09% |
| Nemotron 3.5 streaming Q8, 320 ms | 44.07% | 33.52% | 46.19% | 56.74% |
| Whisper Base.en Q5 | 46.49% | 34.62% | 41.74% | 53.38% |

All four rows use the same automatic Nemotron speaker turns. Parakeet matched and assigned only **16.07%** of overlapping words from the room microphone and **15.13%** from the mixed headsets. These results make a transcript useful for navigation and review. They do not support using it as an authoritative record of who committed to what.

| Speaker method | Distant coverage ↑ | Headset coverage ↑ | Time for all three distant files |
| --- | ---: | ---: | ---: |
| Nemotron 3 Diarization, automatic | 86.77% | 91.39% | 19.3 s |
| pyannote + WeSpeaker, four specified | 79.53% | 87.71% | 211.0 s |
| pyannote + WeSpeaker, automatic | 37.95% | 67.37% | 204.8 s |

Nemotron found four speaker labels in every file. High speaker coverage can coexist with poor transcription during overlap. We also observed a 72-second quiet passage with 40 reference words and no Parakeet output. Three 24-second passes reduced word errors from 40 to 29 there. The meeting path retries empty long clips in shorter windows. With labels enabled, it can mark a detected turn without words for replay. It cannot flag a voice that neither model detected.

Using the full meeting recognizer with the same speaker turns, the Ally scored **33.33%** distant and **28.07%** headset WER. Correct word plus speaker rose to 55.45% and 61.96% respectively. On simultaneous words this was still only 16.10% and 15.15%. These are follow-up measurements on the same files used to choose the defaults. They are not independent estimates of future accuracy.

## Seven synthetic voices under stress

These tests use 21 Piper turns and 253 reference words. Each row changes the same starting waveform. The level varies by up to 24 dB in the distance simulation, which also adds delayed reflections and noise. In the overlap test each second turn starts 2.35 seconds earlier. The telephone test filters to 300–3400 Hz and reduces sample rate and precision. The dropout test silences 230 ms every two seconds.

| Sound | Auto labels | Parakeet WER ↓ | Small WER ↓ | Base WER ↓ | Streaming WER ↓ |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clean turn-taking | 7 | 2.4% | 2.8% | 4.7% | 6.7% |
| Low level | 7 | 1.6% | 2.0% | 4.3% | 9.5% |
| Reverb | 7 | 4.0% | 5.1% | 11.9% | 22.5% |
| Distance simulation | 6 | 10.3% | 9.5% | 20.6% | 26.9% |
| Telephone | 1 | 3.6% | 2.8% | 5.9% | 7.9% |
| Dropouts | 7 | 7.5% | 7.9% | 15.0% | 19.4% |
| Hard clipping | 6 | 4.0% | 6.3% | 10.7% | 16.6% |
| Noise, +10 dB SNR | 7 | 3.2% | 5.1% | 5.9% | 16.2% |
| Noise, 0 dB SNR | 4 | 17.0% | 17.4% | 26.9% | 37.5% |
| Overlap | 7 | 59.7% | 41.5% | 41.1% | 44.7% |

On telephone audio, specifying seven for WeSpeaker improved the proportion of correctly recognized and attributed words from 15.4% to 68.8% with Parakeet and to 71.1% with Whisper Small. Severe noise also benefited. Overlap did worse with forced clustering. Codi uses WeSpeaker when a specified count and Nemotron's estimate disagree. A label is anonymous within the source. No test identifies people by name, enrolls voices or measures biometric verification.

## What the numbers mean

- WER is total word insertions, deletions and substitutions divided by total reference words. We lowercase, keep ASCII letters, digits and apostrophes, omit AMI punctuation and truncated words, and order words by start time. Concurrent speech has multiple valid orders, so this metric also penalizes reordering. Synthetic word times are evenly spaced within each utterance.
- Speaker coverage tests whether the mapped speaker is active at the reference word midpoint, even if other voices are active too. Each file gets its own best one-to-one assignment of output labels to reference speakers. Extra labels cannot all map to the same person. Coverage does not measure false alarms in silence or give a standard diarization error rate.
- Word + speaker counts reference words that both match in a Levenshtein alignment and have the right definite label. Unclear speakers receive no credit. An overlap percentage uses the overlapping reference subset as its denominator. Repeated words can align ambiguously.
- The native comparison uses fixed 72-second windows. Whisper cuts near pauses in windows up to 30 seconds. Results include the effects of segmentation and alignment. The app also prefers pauses for Parakeet, retries empty windows and falls back when inference fails. Use the `app` run below to check the installed pipeline.

## Reproduce

Use the app environment from [setup](../README.md#install-on-ubuntu). Follow [the fixture instructions](validation.md#repeatable-speech-fixture) to set up a scratch directory `$qa` with rapidfuzz 4.0.1, the LibriTTS high ONNX file and its JSON. Have Parakeet installed or add `--parakeet /path/to/conversion.gguf`. The tests print measurements and create their own temporary clips. They never turn on a microphone.

1. Download [manual annotations v1.6.2](https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip) as `annotations.zip`. Put it with the six matching 16 kHz WAVs from the [AMI Corpus](https://groups.inf.ed.ac.uk/ami/download/) in `$qa/ami`. For TS3003a Mix-Headset we used [FluidInference's AMI mirror](https://huggingface.co/datasets/FluidInference/ami-corpus-mirror). Credit goes to the AMI Consortium, CC BY 4.0. The repository includes only scores, code and [file hashes](../tests/ami.sha256).
2. Optionally obtain [the streaming Q8 model](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b/resolve/1c8deaecc64b91f034d73e08dd8b64625eb3395d/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf). Add `asr320` to the chosen engines and pass `--streaming FILE`. The test checks its digest. Use `--cpu` to exercise CPU inference. Leave monitoring software and power settings consistent when comparing times.

```bash
app="$HOME/.local/share/codi-voice"
sha_file="$PWD/tests/ami.sha256"
(cd "$qa/ami" && sha256sum -c "$sha_file") || exit 1
speech_check() {
  PYTHONPATH="$qa/packages" "$app/venv/bin/python" -um tests.speech_lab "$@"
}
speech_check --ami "$qa/ami" --engines small base parakeet app
speech_check --ami "$qa/ami" --speakers known cluster --engines small
speech_check --voice "$qa/en_US-libritts-high.onnx" --speakers nemotron known \
  --engines small base parakeet app
```

Piper synthesis varies slightly between runs. For exact within-run comparisons reuse each generated waveform for every detector and recognizer, as the script does. To reuse an existing set of 21 generated clips, supply `--clips DIR` in place of `--voice`. For a small regression run add `--conditions phone overlap clean`. The known-count baseline explicitly uses WeSpeaker with the reference count. The `app` measurement reuses the selected detector's turns and runs the meeting recognizer in Automatic mode. Check the printed engine names for fallback.

## Model attribution and conversion

[NVIDIA Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2/tree/c00e38779b028d48624b08ab3d9909952db43901) is released under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Codi's optional installer converts the checkpoint to Q8_0 locally using [NVIDIA NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp/tree/0ebf18b708e45a699177cb90814f81217eb0e598). The resulting SHA-256 is `2c40c3216832fe8d794e6cad873beefa357baae79e11a59e98f7f696827a04a4`. The installer uses [pinned Python wheels](../tools/converter-requirements.txt) and checks the [checkpoint](../tools/prepare_parakeet.py) and [source archive](../tools/artifacts.json). Three conversions on the reference computer produced identical bytes. An incompatible conversion fails verification.

The [Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) and [Nemotron 3.5 streaming ASR](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b) model cards list OpenMDW-1.1. The streaming recognizer was evaluated separately and is optional for these tests. See the [other components](../README.md#components) and their upstream licenses before redistribution.
