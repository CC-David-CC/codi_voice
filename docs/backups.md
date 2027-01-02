# Backing up a meeting

Use **Meeting → Projects → Backups**. Open the project you want first. A backup is a manual snapshot of one saved project. Choose a destination on a second approved drive and a unique passphrase with 15 to 512 characters. A password manager can generate and store one. Keep the passphrase available to the intended custodian separately. There is no password reset or recovery key.

## Check the copy

- Wait for **Saved and verified**. Codi publishes a new `.codi` file after finishing the write, flushing the file and rereading it with the passphrase. Existing files are never replaced. A power failure during export can leave a hidden, incomplete `.codi-…partial` file at the destination.
- Reopen the finished file through **Verify or restore**. Verification checks the entire message before parsing, then checks the audio structure, project records, timestamps and source references. Choose **Verify only** to leave the library unchanged.
- For a recovery drill, use another protected account with a separate installation. Choose **Restore a copy**. Check the meeting title, date, original and corrected revisions, an audio bookmark and a note linked to each track. Retain the original until you have reviewed the restored copy.
- If the main library cannot open, preserve it for diagnosis. Use a clean account for recovery. The restored project has new local recording identities. Its timed utterances retain their original IDs, and clicking them plays the independent local copies. The restored project stays separate even if you restore the same backup twice.
- Restoring does not resume jobs, contact agents or turn on the microphone. A stopped, failed or paused job contributes its saved audio. Resume transcription separately if needed. A recording or actively queued job needs to finish or pause first.

## What leaves the working library

The file contains the meeting title, original WAV tracks, bookmark times and names, capture warnings, timestamps, saved texts, evidence, personal notes and revisions. This includes earlier corrections and any data embedded in a WAV, such as metadata from an imported file. User-selected audio can contain material from outside a meeting. Check permission to retain and transfer it.

Codi omits account settings, other projects, live work, unsaved transcription progress, program options and local file references. Words you typed or recorded can still contain private information such as paths. The backup filename, size and filesystem timestamps remain visible. Choose a neutral name. A selected destination can be a synced or network-mounted directory.

Only the backup is encrypted. Ordinary working files, audio, the database, text exports and restored files rely on the device's access controls and storage protection. Verification uses a private, unnamed temporary file on the recordings volume. Its contents are unencrypted while open. Closing the file releases its space. Storage media, swap, hibernation, crash dumps, keyboard software, clipboard history and other desktop clients have their own exposure risks. Codi cannot promise secure memory or disk erasure.

The receiving library sets a new audio deadline using its own settings and any fixed administrator policy. Backups, notes and revision history require separate management. In managed mode both `files` and `project_backup` are required. None of the sample managed profiles grant backup access. With optional local logging, the success events are `backup`, `verify_backup` and `restore_copy`. Codi provides no centralized escrow, remote storage, retention lock, signature proving authorship or independent audit of the recording.

## Capacity and recovery

Allow the full file size for verification and roughly another copy for restore, plus at least 128 MiB headroom per volume. The actual database size depends on history and paths. Check drive limits and local free space. Restoring a large backup can take longer than saving it.

Use Codi 0.26 or later on the receiving computer for named bookmarks. Unnamed bookmarks remain supported. Use Codi 0.20 or later to read separate track bookmarks, sleep warnings and multiple sentence quotations. Earlier whole-turn citations and single-position bookmarks remain readable. Older readers may reject newer records.

Version 1 supports up to 16 GiB of unencrypted content, 256 saved takes, 4,096 revisions, 32 MiB per serialized revision, 1 GiB of revision history and 50,000 links and note references each per revision. A single text field is capped at 8,388,608 characters. Each track must meet the app's PCM WAV and four-hour limits. Incomplete recordings, unavailable originals and unreadable history can prevent a complete backup. Use **Save** for the current text and preserve any remaining audio separately.

Codi reserves new recordings in the working library before writing audio. The copied project and all its revisions become visible together in one database transaction. A failed restore rolls back. After an abrupt shutdown, the next startup checks the local restore journal and recording identities before removing incomplete copies. If it finds unexpected files or changed identities it leaves them for inspection. Check **Recordings** and the data drive when warned.

## Format and review

The Ubuntu implementation uses `python3-cryptography` with [Argon2id](https://cryptography.io/en/46.0.5/hazmat/primitives/key-derivation-functions/#argon2id) and [AES-GCM](https://cryptography.io/en/46.0.5/hazmat/primitives/symmetric-encryption/#cryptography.hazmat.primitives.ciphers.modes.GCM). The version 1 header includes a fixed version marker, a random 16-byte salt and a random 12-byte IV. The key derivation uses UTF-8, 64 MiB, three passes and four lanes for a 32-byte key. The header is authenticated as associated data. The file ends in a 16-byte tag. The reader releases no content to the project parser until authentication completes.

The encrypted payload contains a length-prefixed JSON index, WAV bytes in the recorded order and length-prefixed JSON revisions. Length prefixes are unsigned four-byte big-endian integers. There are no file extraction paths, programs or SQL statements in the schema. See [the envelope](../codi_voice/sealed.py), [schema checks](../codi_voice/backup_schema.py), [library transaction](../codi_voice/project_backup.py) and [validation notes](validation.md). This is an application format under development. Validate interoperability, recovery, key custody and applicable storage requirements independently before entrusting sensitive material to it.
