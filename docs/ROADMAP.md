# Codi Voice roadmap

Codi Voice helps people dictate, talk with an assistant, review meetings and operate their computer. Voice Lab owns character voices, narration, audiobook production and voice development. SoundCraft owns multitrack editing, mixing and mastering. Codi should hand off original recordings and transcripts to those tools without changing the source audio.

The [README](../README.md) describes the current release. A checked box below means the feature is implemented and has a repeatable check. The [validation notes](validation.md) describe the tests and their limits.

## What to try on the Ally

Start with a short recording. Tap **Bookmark**, name it and finish. Reopen the project, find that name and play the original passage. Dictate a follow-up in Chats and check the destination. In Work, ask for an update aloud. Check this sequence with real microphones, speakers and everyday noise before relying on it for an entire lecture.

## Deployment and access

- [x] Let the user say a control number in a selected window, check its marker and explicitly review one click. Refuse stale controls even when only the accessible name changes.
- [x] Offer an isolated app window for short shared speech practice without archived takes or agent tools.
- [x] Prevent simultaneous personal and Shared windows on one login. Provide local stories, word play and riddles with optional speech.
- [x] Supply administrator profiles, provider and host controls, fixed recording retention and categorical local events with offline tests.
- [x] Stop a running session on a detected policy change. Recheck assistant sends, local device use and the installed launcher with a replacement policy.
- [x] Build offline, inventory dependencies, verify a signed manifest and exercise version activation and rollback in a [disposable managed installation](managed-build.md).
- [x] Diagnose missing local components, damaged settings and recording space without collecting account or meeting details. Offer a reviewed support file with no automatic upload.
- [x] Support keyboard navigation, adjustable reading size, high contrast, reduced motion and a dedicated reading view. Verify focus, accessible names and source playback on compact and large displays.
- [ ] Qualify the installation on independent target images, review the supply chain and complete independent security and accessibility review with OS-level enforcement. See [deployment limits](deployment.md).

## P0 · Trustworthy recording

A meeting is useful even if the transcription fails. Keep both sources playable and show a problem while the user can still fix it.

- [x] Keep all five microphone modes by default, including stopped takes and unsent drafts. Keep the microphone off until the user initiates capture.
- [x] Record in-person meetings on the room microphone. For online and hybrid meetings, optionally capture computer output in a separate WAV.
- [x] Estimate available time and test the selected devices before recording. Save a take only after the separate Start recording action.
- [x] Show independent levels, device choices, silence, clipping and stalled-device warnings. A working track should survive the other device failing.
- [x] Add pause, resume, persistent bookmarks and remaining time based on storage.
- [x] Store separate bookmark positions on asynchronous devices. Test lock and sleep signals, stop private turns and keep approved meetings running during a screen lock.
- [x] Restore interrupted recordings automatically. Resume background transcription from completed work without restarting the microphone.
- [x] Verify WAV structure, retain a playable companion track, rescue unfinished PCM, retry a failed save and restore readable revisions without overwriting damaged history.
- [x] Keep existing files when defaults change. Show audio limits, held recordings, pending jobs and separate text storage. Offer reviewed deadline changes, Trash and progress removal. Explain where data remains unencrypted.

## P1 · Meeting projects and evidence

A reviewer should be able to tap an action item, hear the conversation that supports it, correct a speaker and return tomorrow to the same project.

- [x] Separate speakers locally, edit names, reassign one line and replay a timestamp.
- [x] Give every recording and utterance a permanent ID. Repeated timestamps across appended recordings must always play the intended source.
- [x] Verify the audio from bookmarked positions sample by sample on private PulseAudio and PipeWire outputs. Test the first and last frames and fractional seconds.
- [x] Reopen projects with their original tracks, timestamps, corrections, speaker assignments, bookmarks, notes and revision history.
- [x] Page through large libraries, cancel outdated searches and previews, listen without losing edits and retry a failed title, notes and category save together.
- [x] Back up a complete saved project to an encrypted file. Verify it, restore a separate copy on another installation and test interrupted recovery.
- [x] Review multiple spoken claims independently within one timestamp. Verify quotations against the transcript and keep assistant replies separate from linked excerpts.
- [x] Resume local note generation after interruption. Offer new quotations separately and keep reviewed categories unless the user chooses a replacement.
- [x] Search transcripts and notes. Separate decisions, questions and actions. Each generated statement should link to its supporting passage and audio. Mark text-only sources explicitly.
- [x] Name a bookmark before any text exists. Find and replay the original across projects with separate clocks for each track.
- [x] Create an independent transcript with another speech model while keeping the original audio, corrections, speaker names, notes and history.
- [x] Evaluate automatic speaker counts and speaker overlap on real meetings, including distant microphones. Keep a manual count for larger groups.

## P2 · Dictation

- [x] Start fresh after a successful paste shortcut. Preserve the draft if the user cancels or the target changes.
- [x] Provide reviewed undo of verified insertions and local recovery when a field cannot be verified.
- [x] Offer global push-to-talk, partial transcripts, punctuation, formatting and spoken corrections.
- [x] Apply personal and project vocabularies to recognition. Support technical names, filenames, code, numbers and web addresses. Offer terms that are repeatedly corrected for review.

## P3 · Natural conversation

- [x] Adapt to room noise and handle echo. Allow speech to interrupt a spoken response.
- [x] Stream recognition and responses. Offer a choice of voices and speaking speed.
- [x] Keep optional local conversation context with Clear. Pin each stream to its selected device, preserve the other track on disconnect and offer refresh and reconnect.
- [ ] Test noisy rooms, headsets with Bluetooth profile changes and speech interruption on the built-in handheld microphone with consenting users.

## P4 · Codex and QCodex

- [x] Review a single meeting excerpt in an account-specific draft. Preserve existing text, stop on stale targets and require a separate review before insert or send.
- [x] Browse each local account separately, dictate a draft, hear replies and review a message before sending.
- [x] Embed the native terminal, switch to a readable transcript in the same thread, and support All projects or one selected folder.
- [x] Start with the two local app servers. Make it easy to name and test an additional host, keep account boundaries clear and show the destination on every review.
- [x] Answer questions about active workers, failed tests, blocked projects and recorded changes. Read results aloud when the user asks to follow a job.
- [x] Recognize worker nicknames and list GPU workers by their reported name or role. Distinguish requests for input or approval from idle sessions. These labels do not measure hardware use.
- [x] Resume a followed reply after network loss. Verify the exact server, account and turn before reading it once. Do not repeat actions on reconnect.
- [x] Review a proposed instruction in the selected chat and stop a confirmed running turn with a fresh identity and status check.
- [x] Review one-time commands and file changes on transcript turns Codi initiated. Preserve the native terminal's authority and return to it for its prompts.
- [ ] Qualify additional prompt kinds and server versions. Support broader deployments only after confirming behavior across client and network failures.

## Choosing local models

Test the same audio across candidates and processors. Measure transcription errors, speaker attribution, missed overlap, processing time and memory separately. Compare matched room microphones and headsets as well as controlled noise, low levels, clipping, distance and simultaneous voices. Keep synthetic scores separate from human speech. A model's speed on a server GPU does not establish its speed on a handheld.

The speaker default is Nemotron 3 Diarization for up to eight voices, with the existing pyannote and WeSpeaker path available for larger groups and recovery. The [speech comparison](benchmarks.md) led to a separate Automatic setting for recorded meetings. It selects verified Parakeet TDT v2 where available, with Whisper Small for fallback and a manual choice for overlapping speech. The optional Cohere Transcribe 2 Q8 pass reduced English word errors across the three tested human meetings on each channel. Speaker attribution during overlap remains unreliable. Keep expanding evaluation to more rooms, ages, speakers and devices.
