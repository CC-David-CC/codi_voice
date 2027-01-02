# Which speech model should I use?

For a recorded English meeting, start with **Automatic** and install Parakeet if space permits. Keep **Nemotron** on for automatic speaker labels. Enter the number of microphone speakers when you know it. For a second reading of a saved take, try [Cohere Transcribe 2 Q8](../README.md#optional-cohere-transcribe-2) with **New transcript…**. It gave the lowest word error on these English fixtures. All tested approaches struggle with simultaneous speech. Keep the recording, listen to quoted evidence and correct consequential errors by hand.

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

## Cohere on the Ally

We ran both models through the meeting code with the same Nemotron turns on the same human recordings. Lower word error rate (WER) is better. The last column counts words with both the right text and speaker, among overlapping words only.

| Codi speech setting | Source | WER ↓ | Word + speaker ↑ | Overlapping word + speaker ↑ |
| --- | --- | ---: | ---: | ---: |
| Automatic with Parakeet | Distant | 33.33% | 55.45% | 16.10% |
| Cohere Transcribe 2 Q8 | Distant | **27.68%** | **58.95%** | 16.41% |
| Automatic with Parakeet | Mixed headsets | 28.07% | 61.96% | 15.15% |
| Cohere Transcribe 2 Q8 | Mixed headsets | **22.57%** | **65.23%** | 15.02% |

Codi split recordings near pauses into sections of up to 180 seconds with Cohere. Transcription took 230.38 seconds for the three distant files combined and 240.85 seconds for the three headset files. Separate speaker analysis took 18.40 and 19.30 seconds respectively. These tests reused the files used to choose the defaults, so treat them as comparisons on those files only. Overlap remains particularly unreliable. For a consequential statement, replay the original audio.

A separate whole-file run with CrispASR, English verbatim mode and the same Q8 file gave 27.88% and 22.05% WER. Changing the boundaries affects the result. Among words in exactly matched runs of at least three tokens, the median absolute start-time difference from AMI was 20 ms on the distant recordings and 10 ms on headsets. The 95th percentiles were 90 and 80 ms. This subset covered 8,301 and 9,098 of 12,664 words. This timing check excludes omissions and many difficult passages.

On the same 78.44-second clean synthetic clip, including program startup, the Vulkan command took 4.81 seconds and CPU took 12.45 seconds. Both produced the same 253 words. The model file was 2,313,732,064 bytes. Device-wide reported VRAM usage rose by 2,680 MiB during the short Vulkan run and by up to 3,156 MiB during the whole-file AMI runs. The CPU trial reached around 4,390 MiB of summed process-tree RSS. These are sampled peaks on this Ally with 8 GiB reserved for graphics. Other software, file cache and shared pages affect them. Avoid adding the two measures together.

## Seven synthetic voices under stress

These tests use 21 Piper turns and 253 reference words. Each row changes the same starting waveform. The level varies by up to 24 dB in the distance simulation, which also adds delayed reflections and noise. In the overlap test each second turn starts 2.35 seconds earlier. The telephone test filters to 300–3400 Hz and reduces sample rate and precision. The dropout test silences 230 ms every two seconds.

| Sound | Auto labels | Cohere WER ↓ | Parakeet WER ↓ | Small WER ↓ | Base WER ↓ | Streaming WER ↓ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Clean turn-taking | 7 | 0.79% | 2.4% | 2.8% | 4.7% | 6.7% |
| Low level | 7 | 0.79% | 1.6% | 2.0% | 4.3% | 9.5% |
| Reverb | 7 | 1.19% | 4.0% | 5.1% | 11.9% | 22.5% |
| Distance simulation | 6 | 2.37% | 10.3% | 9.5% | 20.6% | 26.9% |
| Telephone | 1 | 0.40% | 3.6% | 2.8% | 5.9% | 7.9% |
| Dropouts | 7 | 2.37% | 7.5% | 7.9% | 15.0% | 19.4% |
| Hard clipping | 6 | 1.19% | 4.0% | 6.3% | 10.7% | 16.6% |
| Noise, +10 dB SNR | 7 | 0.79% | 3.2% | 5.1% | 5.9% | 16.2% |
| Noise, 0 dB SNR | 4 | 4.74% | 17.0% | 17.4% | 26.9% | 37.5% |
| Overlap | 7 | 35.18% | 59.7% | 41.5% | 41.1% | 44.7% |

Cohere reproduced most of the telephone words but only 15.42% had the right speaker. The single automatic label was insufficient. On telephone audio, specifying seven for WeSpeaker improved the proportion of correctly recognized and attributed words from 15.4% to 68.8% with Parakeet and to 71.1% with Whisper Small. Severe noise also benefited. Overlap did worse with forced clustering. Codi uses WeSpeaker when a specified count and Nemotron's estimate disagree. A label is anonymous within the source. No test identifies people by name, enrolls voices or measures biometric verification.

## What the numbers mean

- WER is total word insertions, deletions and substitutions divided by total reference words. We lowercase, keep ASCII letters, digits and apostrophes, omit AMI punctuation and truncated words, and order words by start time. Concurrent speech has multiple valid orders, so this metric also penalizes reordering. Synthetic word times are evenly spaced within each utterance.
- Speaker coverage tests whether the mapped speaker is active at the reference word midpoint, even if other voices are active too. Each file gets its own best one-to-one assignment of output labels to reference speakers. Extra labels cannot all map to the same person. Coverage does not measure false alarms in silence or give a standard diarization error rate.
- Word + speaker counts reference words that both match in a Levenshtein alignment and have the right definite label. Unclear speakers receive no credit. An overlap percentage uses the overlapping reference subset as its denominator. Repeated words can align ambiguously.
- Standalone Parakeet and streaming comparisons use fixed 72-second windows. Cohere uses the Codi meeting path in the synthetic table. Whisper cuts near pauses in windows up to 30 seconds. Results include the effects of segmentation and alignment. The app also prefers pauses for Parakeet, retries empty windows and falls back when inference fails. Use the `app` run below to check the installed pipeline.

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
# If the optional Cohere files are installed, compare both app paths.
speech_check --ami "$qa/ami" --engines app cohere
speech_check --ami "$qa/ami" --speakers known cluster --engines small
speech_check --voice "$qa/en_US-libritts-high.onnx" --speakers nemotron known \
  --engines small base parakeet app
```

Piper synthesis varies slightly between runs. For exact within-run comparisons reuse each generated waveform for every detector and recognizer, as the script does. To reuse an existing set of 21 generated clips, supply `--clips DIR` in place of `--voice`. For a small regression run add `--conditions phone overlap clean`. The known-count baseline explicitly uses WeSpeaker with the reference count. The `app` measurement reuses the selected detector's turns and runs the meeting recognizer in Automatic mode. Check the printed engine names for fallback.

## Model attribution and conversion

[Cohere Labs Transcribe 2.0](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) and the [cstr Q8 conversion](https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF/tree/22225efed010d41d55c7b6e188111088fab07be4) list Apache 2.0. The English pass uses [CrispASR v0.8.61](https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.61). The [adapter](../codi_voice/cohere_asr.py) records the input revision and expected file digests. The personal installer keeps the runtime license and third-party notices alongside the executable.

[NVIDIA Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2/tree/c00e38779b028d48624b08ab3d9909952db43901) is released under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Codi's optional installer converts the checkpoint to Q8_0 locally using [NVIDIA NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp/tree/0ebf18b708e45a699177cb90814f81217eb0e598). The resulting SHA-256 is `2c40c3216832fe8d794e6cad873beefa357baae79e11a59e98f7f696827a04a4`. The installer uses [pinned Python wheels](../tools/converter-requirements.txt) and checks the [checkpoint](../tools/prepare_parakeet.py) and [source archive](../tools/artifacts.json). Three conversions on the reference computer produced identical bytes. An incompatible conversion fails verification.

The [Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) and [Nemotron 3.5 streaming ASR](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b) model cards list OpenMDW-1.1. The streaming recognizer was evaluated separately and is optional for these tests. See the [other components](../README.md#components) and their upstream licenses before redistribution.
