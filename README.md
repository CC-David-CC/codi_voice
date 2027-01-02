# Codi Voice

[Roadmap and app boundaries](docs/ROADMAP.md) · [Validation](docs/validation.md) · [Speech comparisons](docs/benchmarks.md) · [Shared and managed deployment](docs/deployment.md)

Codi Voice is a touch-friendly Ubuntu app for English dictation, local questions, screen assistance and meeting transcripts with speaker labels. The Chats tab connects to QCodex and OpenAI Codex on this computer or a named SSH host.

**In the five personal modes, every microphone take stays on this device by default until you delete it.** This includes hands-free turns, stopped takes and unsent chat drafts. Open **Recordings** to listen, transcribe again or find the WAV files.

![A saved meeting with a decision and an action item linked to their original audio](docs/codi-voice.png)

## Try it

Open **Office → Codi Voice**. Opening the main app leaves the microphone off. To dictate directly into another app, [tap the panel microphone](#quick-dictation).

For solo play or turns with friends, finish personal work and exit Codi Voice. Use the **Shared speaking session** desktop action or `~/.local/bin/codi-voice --shared`. Pick **Stories**, **Three words** or **Riddles**. Listen to a clue, think of an answer and reveal it without using the microphone. If everyone agrees, tap **Speak** for up to 30 seconds to see and hear your words. Shared clears them after a minute, on focus loss or on request. No take goes to the personal archive.

On the same login, Shared and personal windows cannot be open together. For a child using a device independently, use a separate restricted OS login. See the [deployment guide](docs/deployment.md) for administrator controls and limitations.

| Tab | What to do |
| --- | --- |
| **Dictate** | Tap **Start dictation**, wait for **Listening**, speak and tap **Finish**. Edit the draft, then copy it or review a paste into the previous app. |
| **Talk** | Ask aloud or type a question. Turn on **Hands-free turns** to listen again after each spoken reply. Switching away disarms hands-free mode. |
| **Screen** | Tap **Choose window**, select the app and check the preview. Type or dictate a question. **Recapture** updates the snapshot. Say **Show numbers** to [choose a control](#numbered-controls) or tap the preview yourself. |
| **Meeting** | With everyone's permission, record the microphone and optionally the computer's playback. You can also open a 16-bit mono or stereo PCM WAV or paste text. Tap a speaker to name them and a time to hear the original audio. |
| **Chats** | Select a computer, project and account. Open the native terminal or switch to a readable transcript. You can dictate and review a message in either view. |

Swipe vertically over text to scroll. Tap **Select text** before dragging to highlight a passage for **Copy** or **Read aloud**. Choose **Done selecting** to go back to scrolling. A stationary tap still places the cursor, opens a speaker or plays a linked excerpt.

![Codi reading the build number and owner from a disposable test window on the Ally](docs/screen.png)

**F8** toggles the microphone while Codi has focus. **Ctrl+Enter** runs the primary action. **Esc** stops the current local operation. **Save** opens a review of the text to save. Meeting projects save locally as you work. Use **New** to start a separate meeting.

Short speech turns use Whisper Small by default. Under **Settings**, select Whisper Base for speed, switch local models to CPU, or turn off spoken answers. The first local question can take several seconds as the model loads. Screen mode uses individual snapshots.

## Numbered controls

1. In **Screen**, use **Choose window** and check the snapshot. Tap **Show numbers** or use the microphone to say “Show numbers.” **F8** starts and finishes each voice turn.
2. Tap **Say a number**, say “Number three” and tap **Finish**. You can also tap a badge or list entry, or type a number and press Enter. **Next page** and **Previous page** work by voice, arrow buttons or Page Down and Page Up. **Back** returns to the original question.
3. Check the red marker. **Cancel** is the default. **Click once** rechecks the target, control list and captured pixels before attempting one click. A change may require a new snapshot. The next action always needs a fresh review.

![Choosing one of two reading lists in a test window](docs/numbered-controls.png)

Numbers are local to the selected snapshot. Up to 60 visible, enabled controls with accessible names can appear, eight at a time. The picker uses Linux desktop accessibility. Some apps expose few or no controls. Use the normal preview to mark a point yourself. A spoken number never confirms a click. The personal profile saves the spoken takes just like other Screen questions.

## Reading, keyboard and touch

Choose **Settings → Reading** for larger text, high contrast or reduced motion. Reading size applies to drafts, replies, transcripts and other text areas. **Expand** or **F11** opens a single read-only pane outside Chats. In a meeting, switch between **Transcript** and **Notes** to follow the evidence. You can still play audio, read the visible text aloud and zoom. Choose **Restore** to edit again.

![Two notes with the same timestamp from different test recordings in expanded reading view](docs/reading.png)

| Keys | Action |
| --- | --- |
| **F1**, **Ctrl+,** | Show shortcuts or open Settings |
| **Ctrl+1** through **Ctrl+5** | Switch among the visible modes in their displayed order |
| **F6**, **Tab** | Move between sections or individual controls. Add **Shift** to go back. |
| **Ctrl++**, **Ctrl+−**, **Ctrl+0** | Change reading size for this session or restore the saved setting. Text areas go up to 200% and the native terminal up to 150%. |
| **Ctrl+F** in Meeting | Find words and timestamps |
| **Ctrl+Shift+F** in Meeting | Search passages and bookmarks across projects |
| **F7**, **F9** in Meeting | Choose the next note or the next linked timestamp. Add **Shift** for the previous one. |
| **Alt+Enter**, **Alt+S** in Meeting | Play the selected source or edit the speaker on the current transcript line |
| **Arrows** in the Screen preview | Move the marker. Add **Shift** for a finer step. **Enter** opens a separate click review. **Esc** cancels. |
| **Ctrl+Shift+F6** in a terminal | Return to chat controls. Other keys go to the native client while it has focus. |

Shared has its own **Large text** and **Contrast** buttons. They only apply to the current session. Personal preferences remain separate.

## Talk and listen

![Touch controls during a simulated interruption](docs/talk.png)

Tap **Speak** or type a question. The local answer appears as it is generated. Codi can read the first sentence while it writes the next one. **Interrupt** stops the spoken reply. **Stop** or **Esc** ends the operation. Pick one of six English voice presets and a rate between 0.75× and 1.5× in **Settings → Audio**. Use **Preview voice** to check the selected output before saving.

- **Hands-free turns** listens again after Codi finishes speaking. It uses a local speech detector, with adaptive sound levels as a fallback. It stops after about 14 seconds without speech and caps each spoken turn at about 50 seconds. Switching away disarms it.
- **Interrupt by voice** is a separate choice for the current hands-free session. **The mic stays on during replies and saves the original audio.** Codi uses its own synthesized speech to filter echoes from the recognition input. This feature needs the speech pack. It can miss soft speech or mistake other people and loud reflections for the speaker. Try a headset or tap **Interrupt**. Personal recording retention still applies.
- **Remember my last 12 local Talk exchanges** is off by default. When enabled, new completed local questions and answers are saved as plain text in `~/.local/share/codi-voice/talk.json`. Codi uses up to four preceding local exchanges for context. Other assistants, Screen and unfinished answers stay out of this file. **Clear** in Talk removes the saved text and current conversation. Turning the option off removes saved text and leaves the visible session open. Audio has its own controls.

## Dictate and correct

### Quick Dictation

Use the microphone on the Xfce panel for a quick draft in another app. The same action is available in **Office → Quick Dictation**. On X11, focus the intended editor or prompt first.

1. Tap the microphone once. Wait for **Listening**, then speak. You can lift your finger.
2. Tap the microphone again or tap **Finish**. Codi transcribes locally. Check the destination shown at the top of the box and edit the text.
3. Tap **Paste** to insert it, **Copy** to use the clipboard, or **Cancel** to close. Each new take starts with an empty draft. Personal recordings follow the Dictate retention setting even when canceled.

![An editable Quick Dictation draft from synthetic speech](docs/quick-review.png)

**In a supported local QCodex or Codex CLI**, Paste inserts a single line. Read the actual prompt, then tap the separate **Enter** button once to send it. **Ctrl+C** sends the terminal's interrupt shortcut. Its effect depends on what the client is doing. **Close** dismisses the buttons and leaves the terminal alone. The strip expires after three minutes or when Codi detects a different active window, session or foreground process.

![Optional touch keys for a verified local CLI](docs/quick-keys.png)

The strip requires a single identifiable foreground CLI in Xfce Terminal. Codi checks the terminal process, window ID, terminal device, foreground process group, input mode and known installed CLI location. Multiple tabs, ordinary shells, SSH sessions and unrecognized launchers get Paste without send controls. If the destination changes before paste, Codi keeps the draft for copying. X11 cannot guarantee where every application will route input. Always verify the active prompt.

Quick Dictation does not open a chat, collect a screenshot or automatically send a message. The main Codi Voice window remains available for meetings, reading, screen assistance and chats. An active recording or other busy operation takes priority.

### Full dictation

![Live recognition from a synthetic voice on a disposable desktop](docs/dictate.png)

Use **Dictate** for text you want to put into another app. Wait for **Listening** before speaking. The green live preview shows up to about twelve seconds at a time. A final pass updates the draft when you finish. **Original** shows what the recognizer returned before Codi applied formatting and spelling changes. **Undo voice** reverses the last speech edit as long as you haven't edited the result by hand.

| Choose | Try saying | Expected formatting |
| --- | --- | --- |
| Natural | I can join on Friday | Automatic punctuation |
| Spoken punctuation | Hello comma Alex period new paragraph see you soon exclamation mark | Hello, Alex. Then a new paragraph with See you soon! |
| Filename | meeting notes dot pdf | `meeting_notes.pdf` |
| Code identifier | project underscore ID dot value | `project_id.value` |
| Web address | example dot org slash news | `example.org/news` |
| Number | zero four two | `042` |

Check the text before using it. Speech can confuse HTTP with HTTPS, join words or drop digits. The filename and identifier modes favor lowercase words separated by underscores. The address stays in the editor. Dictation never opens a URL or executes a command.

In a separate take, say “Codi, replace blue with green” to change the last whole match. “Codi, scratch that” undoes the last speech edit. For breaks, say “Codi, new line” or “Codi, new paragraph”. Turn these commands or live previews off under **Settings → Dictation**.

**Dictionary** opens your personal words plus one optional project list. Start with **Development** for common software names. Enter one spelling per line. For explicit substitutions add alternatives such as `QCodex = cue codex | q codecs`. The selected project takes priority. List important terms first. Only the first 480 bytes of spellings fit the vocabulary hint, and all explicit aliases apply to the finished text. This applies to Dictate and microphone drafts in Chats. A word list is independent of an agent's working directory.

**Remember corrected word pairs** is off by default. With it on, copying or pasting a whole corrected dictation can save short replacement pairs. After two corrections, open **Review suggestions** to accept individual spellings. Turn it off and save to forget all pending suggestions. Dictionary entries and up to 80 pending pairs live in plain text in `~/.config/codi-voice/vocabulary.json` by default. Leave sensitive words out.

### Paste and recover

Start Codi while your editor is active or enable the optional hold shortcut below. Review **Paste back** to send the draft to that window. The next draft starts empty. **Last paste** can recover a draft of up to 50,000 characters in memory for 90 seconds. On supported editable fields, **Undo paste** checks the window, accessibility object, selection, caret, character count and the inserted range before asking that field to delete only the inserted text. It then restores the draft in Codi. It never sends Ctrl+Z. Existing selections, terminals and inaccessible or changed fields can prevent undo. Review the other app before using it. Multiple processes can change the destination between a check and an edit.

![Reviewing a synthetic paste with options to restore the draft or undo the verified insertion](docs/undo.png)

## Record a meeting

**Settings → Audio** lets you choose a microphone and output, including a connected headset. Use the same output as the call. **Refresh devices** checks reconnected headsets while keeping your selection. Codi waits up to four seconds at startup for a named device to return. If a device disappears during a take, the affected stream stops. Check Recordings and start another take when ready. The other track can continue. The OS controls which physical endpoints sit behind an audio device. With computer sound on, Codi shows a separate meter for each source. Check both meters before relying on the recording. A quiet room, a muted microphone and a long pause can all produce a silence warning.

1. Confirm you have permission to record the session and enough battery and storage. Avoid suspending the computer during the recording. Before an important session, record a short test and listen to the quietest person from their actual seat.
2. Select **Meeting**. For an in-person meeting or class, use just the microphone. For a Teams or hybrid call, check **Include computer sound**. Codi then saves a second track containing everything played on the selected output, including other apps and notifications. Headphones help keep playback out of the microphone.
3. Leave **Label speakers** on. Choose **Auto** or the number of people who will actually speak into the microphone. For a class of seven speakers, choose **7**. If you are alone on your end of a Teams call, choose **1**. Remote speakers on a separate computer track always use Auto. The number also applies to a WAV you open.
4. Tap **Record meeting**. Confirm the devices and estimated time. Changing a device here affects just this take. With permission, tap **Test levels**, speak and play call audio. Each source gets its own reading for eight seconds. The check discards the samples and saves no file. **Heard sound** can include background noise. If you see **Little sound** or **Clipping**, check the mute button, placement and input volume. Reconnect missing devices and tap **Refresh devices**.
5. Tap **Start recording** and wait for **Listening**. Use **Pause** to discard incoming audio until you resume. The microphone stream stays open. **Bookmark** saves the current playback position immediately. To name the latest bookmark, tap the pencil. Naming it leaves the recording running. You can name it later too. The timer shows recorded time and the shorter of remaining storage or the four-hour limit. Tap **Finish** to run speaker analysis and transcription locally. An underlined time plays eight seconds of the original source. Tap a speaker label to name them throughout the transcript, change just that line, or mark a new speaker. **Speaker names** edits everyone together. A blank name restores the number.
6. Use **Find** or **Ctrl+F** to jump to a word, name or timestamp. Check the words and speakers against the recording. Choose **Make notes** to index the transcript. Tap an underlined excerpt to hear the original passage and some surrounding conversation. **Save** lets you choose which text to export.

![Optional sound check on the Ally with a test microphone and a quiet call channel](docs/soundcheck.png)

**If the screen locks**, a meeting that is already recording keeps going on battery or AC. Locking the screen does not pause it. Use **Pause** or **Finish** before leaving a private conversation. **If the computer sleeps or hibernates**, that ends the take. Check the saved audio under **Recordings**. Start another take in the same project when everyone is ready. Codi leaves battery and sleep settings alone.

For two tracks, **Mic** and **PC** each show the time written to that file. The main timer follows the longer recording. A bookmark stores each live track’s own position. If a source disconnects it gets no further bookmarks. At half a second of difference Codi warns about the track times. Device startup and buffering can affect the order of words across tracks. The app leaves original samples unchanged.

**Settings → General → Meeting speech** defaults to Automatic. With [the optional Parakeet model](#optional-english-meeting-recognition), Codi uses Parakeet for recorded meetings. Otherwise it uses Whisper Small. Automatic tries the GPU first unless you selected CPU. The optional [Cohere Transcribe 2 Q8](#optional-cohere-transcribe-2) pass gave the fewest word errors in our [English meeting comparison](docs/benchmarks.md). It can keep fillers and repetitions. Speaker labels still come from the separate speaker models.

Use **Find → Unclear** to step through uncertain speaker labels and **Check audio** markers. A blank marker means Codi detected possible speech but found no words there. Tap the timestamp, listen and fill in what you can verify. **Projects → Audio** shows the recognizer and review counts for a completed job. The checks miss some errors. Always verify consequential statements against the audio.

### Save a text copy

Select a passage and tap **Save** to start with just those words. With no selection, Meeting starts with the categorized quotations if available, otherwise the transcript. Personal notes are always optional. In Talk and Screen the initial choice is the latest answer, or your draft if there’s no answer. Earlier exchanges, the last question and a separate draft are optional.

Use **Review text** to see exactly what will be written. If you use speaker numbers, check the copy for names in spoken words, selections and free text. Edit or remove anything sensitive in the preview. These edits do not change the project. **Choose file** saves an unencrypted UTF-8 copy under a new name. Existing files stay intact. To preserve the original audio, interactive references and revisions together, use [a project backup](docs/backups.md).

### Find a passage weeks later

In **Meeting → Projects → Find passage** or with **Ctrl+Shift+F**, an empty search shows bookmarks. Search for a name like “neural networks”, words from a line, a speaker or a category. **Bookmarks only** filters out direct transcript matches. A project title can also find its bookmarks. **Projects** itself searches titles, personal notes, categorized notes and transcripts.

![A saved classroom bookmark, nearby speech and the original track on the compact screen](docs/find-passage.png)

Each result names the track, meeting and date. A two-track bookmark has one result per recorded source. Choose **From here** to start at its saved time, or **Play context** to include up to six seconds before it. The preview shows a matching or nearby line within 12 seconds on that track. Check the recording before relying on the text. A direct transcript result starts from the line time instead. **Open passage** highlights that line without copying the text.

**Name bookmark** changes the searchable label for this recording wherever it is used. The name stays with the WAV even when recognition is pending, failed, corrected or repeated. Clear the name to keep just the position. Names follow audio retention and are included in backups. Search reads the current saved revisions, shows up to 3,000 results from recently updated projects, and saves no query history. A label is useful even if the recognizer missed the actual phrase.

For recordings you plan to keep, check **Settings → Recordings** and any fixed retention period before starting. Personal Meeting audio defaults to **Until I delete it**. Use **Projects → Backups** to put a verified independent copy on another drive. File identity checks use local file metadata. Keep originals intact and use backup and restore to move a linked project.

### Improve an old recording

1. Choose a take in **Recordings**, or find a bookmark or timed line in **Meeting → Projects → Find passage**. Choose **New transcript…**.
2. Name the new project, pick a speech model and check the microphone speaker count. Confirm **Start new transcript**. Only this pass uses these choices. For a project containing several takes, this processes the selected recording and its available tracks.
3. Compare the two projects using the same named bookmark. **Projects → Audio** shows the engines that actually ran. Check the audio before adopting a different reading.

![Making a separate transcript from both tracks with the optional English recognizer](docs/new-transcript.png)

Both projects share the original WAVs, bookmarks and audio retention date. Each keeps its own words, speaker labels, notes and corrections. Changing a bookmark name affects both. Removing a project leaves the recording available. Deleting or expiring the recording stops playback in **every** linked project. Back up each project you want to preserve.

### Use one passage in Chats

In **Find passage**, listen to a result and tap **Use in Chats…**. Choose the computer, account and conversation, then tap **Use quote…**. If you already have a chat open, tap **Passage…** in its action row and search there. With a new chat, check the selected project folders.

Review the destination and edit the quotation before tapping **Add to draft**. A bookmark can offer nearby speech, or its name if there are no words yet. Check the source audio. Names, personal details and instructions can occur in the quoted words. Remove anything you wouldn't share. No recording, file path, speaker field, project notes or other lines are attached.

![An unsent meeting excerpt below a local QCodex terminal on a compact screen](docs/quotation-chat.png)

The text joins your existing local draft in that conversation. Dictate or type what you want the agent to do with it. In **Transcript**, use **Review & send**. In **Terminal**, use **Insert text**, check the native prompt and press **Enter** separately. Inserting already exposes that text to the terminal client. Once sent it can become part of a saved chat on another machine or with a provider. Deleting a meeting cannot recall that copy.

The pending choice clears on review, on leaving Chats, on session lock or after five minutes. Canceling quotation review leaves the original draft unchanged. Text already added follows the regular chat draft rules. Shared sessions have no archive or Chats. A managed installation also needs explicit permission to use the quotation feature.

### Return to a meeting

Codi reopens the last meeting when you return to **Meeting**. **New** starts a separate project. Recording again, opening a WAV or transcribing an earlier take adds it to the current project. Each timed line keeps a separate link to its original recording, even when timestamps repeat. Codi never enrolls a voice or learns names across meetings.

- **Projects** searches titles, transcripts and notes in the background. Use the arrows to page through long lists. Choose a row and tap **Open project**. **Delete** removes that project's text, history and unfinished work after confirmation. Audio stays in **Recordings**.
- **Notes** changes the project name and saves your own observations. A save applies the title, notes and category edits together. If saving fails, keep the window open and retry.
- **Review** lets you categorize individual sentences, including several spoken at the same timestamp. Search for a phrase and select a row. **View source** shows the full passage and its recording. Tap **Play excerpt** to hear nearby speech, then **Back to review** to return to the same row. Choose a category, tap **Apply**, then **Save categories**. Use **Remove from notes** to drop a quotation. A previously reviewed whole turn stays together until you remove its category or make fresh notes.
- **Audio** replays tracks and bookmarks. **History** lets you preview and restore older versions. Restoring creates a new revision and leaves the audio alone. Changing a line's timestamp, deleting its original marker or replacing a WAV can disable its audio link.

Codi suggests key points, decisions, action items and open questions using the local model and English phrases such as “I’ll bring” and “We agreed”. It can miss assignments or flag an answered question. It never assigns work to another app. Each item quotes the editable transcript. Several quotes may replay the same original passage. Codi has no separate audio timing for each sentence. Check wording and speaker names against the recording. A typed passage appears as **Text only**.

If you stop **Make notes** or the app closes during a long meeting review, **Resume notes** uses finished parts of that saved version. A new transcript or notes revision clears old progress. After a storage error, check available space and retry. The existing notes stay in place until the new version is saved.

When you already have notes, review changes alongside **Current notes**. **Add quotations** keeps existing categories, including your manual assignments. New suggestions can include material you previously removed. To see the whole proposed replacement, select **Replace current quotations and categories**. Use **Cancel** to keep your earlier work. Personal notes stay separate.

![Preview the new quotations without replacing earlier decisions](docs/note-additions.png)

Small corrections to a single statement can update its quotation. After larger changes, check **Review** for missing categories. A changed sentence in a multi-sentence passage may need to be added again. **History** retains earlier revisions.

A one-time assistant reply about a meeting opens separately. **Add to personal notes** saves it with the assistant’s name and an unverified label. It has no audio link.

![Review and correct a note category using the actual transcript](docs/review.png)

![Read the quotation and check the original microphone track](docs/quotation.png)

**Pause job** stops background transcription while keeping finished clips. **Resume meeting** continues it. You can work in other tabs during transcription. After a restart Codi picks up unfinished jobs, leaves manually paused ones paused and recovers interrupted recordings for review. Use **Recordings** to transcribe a recovered recording when ready. Recovery never starts a microphone.

### Back up or move a meeting

1. Open the saved meeting. Finish or pause transcription. Choose **Projects → Backups → Back up open meeting**.
2. Choose a new filename and a long, unique passphrase. Save the passphrase separately. **Codi cannot recover it.** Keep the encrypted `.codi` file on an approved backup drive. Codi reads the completed file back before publishing it.
3. On the receiving installation, choose **Meeting → Projects → Backups → Verify or restore**. Use a file you trust. Enter the passphrase, check its details and choose **Verify only** or **Restore a copy**.

![Reviewing an encrypted project before restoring a new copy](docs/restore.png)

The backup includes the saved tracks, their bookmarks, earlier text and names, notes and revision history. This can include information you removed from the latest transcript. Unfinished transcription and note progress, other projects, sign-ins and preferences stay on the original computer. Missing or changed originals can block a complete backup. You can still use **Save** for the current text.

The receiving library creates a new project with its own recordings. Restored working files use ordinary local storage. The receiving device's retention setting applies to the new audio. Project deletion and audio expiry do not remove separate backup files. See the [backup guide](docs/backups.md) for space requirements, limits and recovery.

### If a meeting needs recovery

| What you see | What to do |
| --- | --- |
| **Retry save** | Keep Codi open. Free space on the data drive or restore its connection. Tap **Retry save** to save the pending job. A completed transcript waits in memory while Codi is running. |
| An unreadable revision | Choose **Projects → History**, preview a readable revision and tap **Restore revision**. Codi keeps the damaged entry. You can also start a new project. |
| A second Codi session has the meeting library | Close the other session and reopen this one. Only one Codi desktop session can manage the same meeting library at a time. |
| The database cannot open | Preserve the original database and recordings. Check permissions and storage. Recover from a verified backup or ask your administrator. Codi keeps the other tabs and recording playback available when possible. |
| An unreadable, missing or disconnected track | Check the warning in **Recordings** or **Projects → Audio**. Listen to each surviving source. Transcription uses playable tracks only. A track can end early and leave gaps. |

![A simulated failed write on a compact display with the Retry save control](docs/retry-save.png)

[Nemotron 3 Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) estimates up to eight speakers per track. Codi tries Vulkan, then CPU. A single specified speaker bypasses clustering. Select 9–20 for larger groups. Codi uses pyannote and WeSpeaker when Nemotron is off, unavailable, or disagrees with an explicit speaker count. Use **Settings → General** to select CPU only or switch off Nemotron.

Microphone and computer audio are separate sources. Speaker numbers start in order of appearance and stay separate between sources and appended recordings. For example, one microphone can carry all seven classroom voices. Codi flags some ambiguous passages as **Unlabeled**, **Overlap** or **Multiple speakers**. It can also assign a clear-looking label incorrectly. Distant voices, short interjections and simultaneous speech are especially difficult. A conference microphone near the group can improve the input.

### Find and replay recordings

**Settings → Recordings** sets retention separately for new meetings and other new takes. The default is indefinite. Changing a default leaves existing files alone. **Trash** asks before moving a selected recording and its tracks. Removing the audio breaks the associated replay links. Emptying the desktop Trash is a separate step.

Use **Recordings → Storage and privacy** to see how much audio is on this device and review deadlines individually.

![Review recording dates, due dates and pending work in Storage and privacy](docs/storage.png)

| Where to look | What to do |
| --- | --- |
| **Audio retention** | Filter by status. **Change limit** sets a deadline measured from the end of that one recording. A fixed administrator policy disables this control. |
| **Scheduled** or **Overdue** | At startup Codi attempts to move eligible expired recordings to Trash. If the deadline has passed you can review and move a recording now. A failure leaves the recording in place for review. |
| **Held** | **Pending work** shows associated jobs. Pause, resume or explicitly discard unfinished progress. Discarding progress keeps the original recording and completed revisions. The audio becomes eligible for normal cleanup. |
| **Check** | Inspect the folder before moving anything. Codi skips automatic cleanup if it cannot verify metadata or finds unexpected contents. Older recordings without metadata have no automatic deadline. |
| **Other local data** | Check project counts, revision counts, database size and other local records. **Refresh** updates each page. |

**Recordings** lists the time, mode, duration, tracks and size. Choose a track, then use **Play**, **Pause**, the seek bar or the ten-second jumps. The bookmark menu appears for recordings with saved positions. **Transcribe in Meeting** appends the recording to the current transcript with the current speaker settings. **Open folder** opens the selected take in the file manager. **All files** opens the archive, where you can move or delete takes. **Clear** only clears the current workspace.

The default location is `~/.local/share/codi-voice/recordings/` under the user's data directory. Each take has a private dated folder containing `Microphone.wav` and, when requested, `Computer.wav`. File permissions restrict access to the user account. The audio is ordinary, unencrypted PCM. **Open WAV** adds a private copy named `Recording.wav` to the archive under the new meeting retention policy. The selected original stays where it was. No new recording starts when you open the archive.

Import accepts a regular RIFF WAV with one 16-bit PCM data section, mono or stereo at 8–192 kHz. Codi checks the full declared length, frame alignment and chunk boundaries before decoding. It refuses links, incomplete files and files with more than 64 MiB of metadata or 4,096 chunks. If necessary, export a standard PCM copy from an audio editor. Keep the original.

| Duration | Microphone only | Microphone and computer |
| --- | ---: | ---: |
| 90 minutes | 173 MB | 346 MB |
| 3 hours | 346 MB | 692 MB |
| 4 hours | 461 MB | 922 MB |

Codi can recover interrupted WAVs it marked during recording. It never restarts the microphone during recovery. It checks each source for clipping, silence and stalls. If a device stops sending samples for five seconds, any working track continues. Codi updates the playable WAV headers during capture about every two seconds. If transcription fails, check the saved tracks before trying again. Interrupted writes can lose recent audio. Losing a device can cut its track short. Recording cannot continue during sleep, hibernation or power loss.

## Install on Ubuntu

For a fleet or an offline evaluation, see [Build and verify a managed installation](docs/managed-build.md). It uses a reviewed system policy, an administrator-owned release, a component inventory and an operator-signed manifest. The personal setup below keeps the app under your account and installs no system policy. If an administrator changes permissions, Codi stops the current session and asks you to restart. See [what happens to an open recording or terminal](docs/deployment.md#if-a-policy-changes-during-use).

Tested with 64-bit Ubuntu 26.04, system Python 3.14, Xfce on X11, PipeWire with PulseAudio compatibility and AMD Vulkan. Allow about 10 GB of free space for downloads and compilation. The tested installation occupies about 4.1 GiB plus caches and recordings. A working Vulkan loader is needed even when selecting CPU inference.

Install [uv](https://docs.astral.sh/uv/) and the following packages if missing.

```bash
sudo apt-get install git curl build-essential cmake ninja-build python3 python3-gi \
  python3-cairo python3-gi-cairo python3-cryptography gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 \
  x11-utils libxtst6 pulseaudio-utils libpulse-dev libvulkan1 mesa-vulkan-drivers \
  gir1.2-vte-2.91 gir1.2-atspi-2.0 libxcb1 openssh-client
git clone https://github.com/CC-David-CC/codi_voice.git
cd codi_voice
python3 tools/setup.py
~/.local/bin/codi-voice --doctor
```

Run setup as your regular user. It creates an app-specific Python environment using [hash-locked wheels](tools/runtime-requirements.txt), checks model and engine downloads against [SHA-256 digests](tools/artifacts.json), builds Whisper and [NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp) for this CPU and Vulkan, and stages English OCR from Ubuntu packages. It uses the configured Ubuntu package sources to download missing build tools and OCR packages without installing them system-wide. The first setup requires network access.

Upgrading an existing 0.8 installation with the standard Python runtime? Run `python3 tools/setup.py --speech-only` first to build the fixed-device audio client and install verified speech detection and voices. This uses the Ubuntu `libpulse-dev` headers, downloading the development package into a temporary directory if needed. For just the sound client, run `python3 tools/setup.py --audio-only`. The full setup includes both. Use the full setup for Python dependency changes.

To refresh only the Python app, icon and desktop entry after a source change, run `python3 tools/setup.py --app-only`. Reopen Codi to load updated code. For changes to dependencies, run the full setup. Upgrades from 0.1 or 0.2 require the full setup for the speaker models and runtime. The `--artifacts DIR` option reads files listed in the manifest from a local directory. Ubuntu and Python packages are handled separately.

### Panel microphone

On a personal Xfce desktop, setup adds **Quick Dictation** to a running panel once. It may briefly reload the panel. The installer keeps the panel layout and remembers if you remove the button later. Use `python3 tools/setup.py --app-only --panel-mic` to add it again. Use `--no-panel-mic` to skip automatic placement and keep the panel as it is. When setup runs outside a graphical session, the application menu entry is still installed. Managed installations leave panel placement to the administrator.

### Optional English meeting recognition

After setup, install [NVIDIA Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) with the regular user account. Allow another 10 GiB free for conversion, including the checkpoint and caches. The finished Q8_0 model occupies about 668 MiB.

```bash
sudo apt-get install bubblewrap
python3 tools/prepare_parakeet.py
~/.local/bin/codi-voice --doctor
```

The tool verifies the source and conversion, uses a temporary CPU PyTorch environment and runs the converter without network access. Restart Codi after installation. For a disconnected device use `--gguf FILE` with the exact verified conversion, or `--offline DIR` with the pinned checkpoint, converter archive and an already populated uv package cache. See [measurements, versions and attribution](docs/benchmarks.md) for details. Codi keeps the normal Whisper path available if Parakeet is missing or fails.

### Optional Cohere Transcribe 2

On a personal Linux x86-64 installation use the same `bubblewrap` dependency as above. Parakeet is optional. Allow at least 3 GiB of additional disk space. Run these commands from the checkout as your regular user.

```bash
python3 tools/prepare_cohere.py
~/.local/bin/codi-voice --doctor
```

Restart Codi and select **New transcript… → Meeting speech → Cohere Transcribe 2** for a single recording. To use it for future meetings choose **Settings → General → Meeting speech**. This leaves dictation, live conversation and Chats unchanged. Automatic continues to prefer Parakeet.

The [installer](tools/prepare_cohere.py) pins the [Q8 conversion](https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF) and [CrispASR](https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.61) Linux Vulkan build. For offline installation pass `--offline DIR` with `cohere-transcribe-2-q8_0.gguf` and `crispasr-linux-x86_64-vulkan.tar.gz`. This optional download is separate from the standard managed bundle.

Codi uses English verbatim mode with word times. It checks the model and runtime files and runs bounded sections in a private worker without network access. An unavailable Vulkan backend falls back to CPU. If both fail, Codi can continue using the automatic recognizer. Selected CPU mode skips GPU inference. No Cohere account is required. See [measured performance and limitations](docs/benchmarks.md#cohere-on-the-ally).

### Check setup or recover settings

Open **Settings → General → Check setup**. Issues appear first. This checks for local program files, models, desktop dependencies, usable folders, readable settings and space for a recording. It doesn't listen, play audio, run a model or sign in. Try a short recording and playback on the actual devices before an important session.

![Example of a managed installation missing a component and running low on recording space](docs/setup.png)

**Review report** shows the exact JSON. **Save report** is available where file export is allowed. Codi never sends it. The same checks are available as `codi-voice --support`. The report contains the app version, profile type and fixed result categories. It excludes host names, paths, account details, device names, logs, recordings, transcripts, chats and exact disk usage.

If saved settings are damaged, Codi pauses new recording and WAV import. Review **Audio** and **Recordings**, then use **Keep original and save**. This preserves the damaged file in the settings folder and applies the reviewed settings. If Codi cannot safely read that file, check its ownership, permissions and size before reopening. When a saved file changes outside the app, reopen before trying to save over it.

### Shortcuts

To dictate from another window on X11, enable **Settings → Dictation → Hold Ctrl+Shift+F8**. Keep Codi open. Hold the keys, wait for **Listening**, speak and release F8 to finish. Codi must come to the foreground. If the binding conflicts with another application, use a desktop shortcut for the command below. No global shortcut is assigned during installation.

You can bind these commands in the desktop's keyboard settings.

| Command | Result |
| --- | --- |
| `~/.local/bin/codi-voice --quick-dictate` | Start or finish a compact, editable draft for the current app |
| `~/.local/bin/codi-voice --dictate` | Start or finish dictation in the full window |
| `~/.local/bin/codi-voice --shared` | Open a separate local speaking session without the archive |
| `~/.local/bin/codi-voice --talk` | Open Talk |
| `~/.local/bin/codi-voice --screen` | Open Screen with no automatic capture |
| `~/.local/bin/codi-voice --notes` | Open Meeting with no automatic recording |
| `~/.local/bin/codi-voice --chats` | Browse saved chats |
| `~/.local/bin/codi-voice --recordings` | Open the audio archive |
| `~/.local/bin/codi-voice --stop` | Stop a local operation |

## Saved conversations

![A local test conversation in the embedded terminal](docs/terminal.png)

1. Open **Chats** and tap the computer and project name above the list. **All projects** lists the account's conversations across projects. New chats request workspace write access in `~/Projects` and any additional folders you explicitly include. **Use only** selects one folder and filters the list by that working directory. Existing chats keep their server context and permissions.
2. Choose **QCodex** or **Codex**. Use **Recent**, **Archived**, title search and **More chats** to find a conversation or tap **New chat**. Opening a listing doesn't resume a task. Archived and child conversations are view-only.
3. **Open terminal** or **Resume terminal** starts the installed native client inside Codi. Use the native prompts for tools, approvals, shortcuts and interruptions. Type directly or choose **Dictate → Insert text**. Check the destination, prompt and text. Dictation inserts a single line. Press **Enter** separately to submit. Normal keys go straight to the terminal and can act immediately. **Keyboard** toggles the optional Onboard keyboard. **Expand** hides the sidebar. **Restore** brings it back.
4. **Transcript** shows the same thread in a readable layout. **Earlier** loads more messages. **Read aloud** speaks selected text or the latest answer locally. The reader displays user and assistant text and placeholders for attachments. It omits command output, private reasoning and inline media. **Review & send** checks the destination and sends the reviewed text. **Review update** adds guidance to the same active turn if the server accepts it. A setting can read new replies to your own sends while the conversation has focus.

![A synthetic QCodex conversation and a local draft waiting for review](docs/chats.png)

New saved chats use workspace-write with on-request approval. The runtime may still read other files or use temporary directories. A project choice is a working scope, not a security boundary. Review the provider's permission and trust prompts. The account may use credits. If a different client owns a pending prompt, return to that client.

Drafts are separate by computer, provider and chat or new project selection. Switching views keeps a running terminal. Closing a terminal loses unsubmitted terminal input. The app server may keep working. Codi never automatically resends a prompt after a disconnect. Reopen or refresh and check the last turn first.

### Work

In **Chats**, choose the computer, project scope and account, then tap **Work**. Use **Working**, **Waiting** or **GPU** to narrow the list. An overview question refreshes the list before answering. With the dictionary allowed, Work gives local speech recognition up to 12 short worker nicknames from this account and scope. Your dictionary takes priority. **Refresh** checks for changes. Type a question or tap **Speak → Finish**, check the recognized words and tap **Ask**. Personal Work recordings are saved under Chats. The questions below use a small local set of phrases. Asking for a report reads that server's activity without starting an inference request.

| Try saying | What to expect |
| --- | --- |
| “What is Astra working on?” | Matches a worker, chat or project name and shows the latest reported update. Pick the intended job if several match. |
| “Tell me what Astra is working on.” | After you tap **Ask**, Codi reads the matched worker’s update aloud. Choose a worker first if names overlap. |
| “Which projects are waiting on me?” | Lists chats flagged by the server for input or approval. The original client owns its prompts. |
| “Which GPU workers are waiting for instructions?” | Finds chats with GPU worker labels and a server request for input or approval. Try “Show all GPU workers” to include idle chats. |
| “Read me the last three failed tests.” | Checks up to 120 recent events for recognizable failing test runs in the selected chat. Reports up to three test names or runner failures. A failed command alone does not prove a test failed. |
| “Summarize the changes before I approve them.” | Lists recorded file changes, status and approximate line counts on the latest turn. Shell edits may be missing. Review the diff in the original client. |
| “Tell the 4090 worker to continue the benchmark.” | **Use draft** opens a proposal for review in Chats. Check the destination, permissions and text before sending. Some child workers only accept messages through a parent. |
| “Read me the results when the job finishes.” | Tap **Read when done** to follow this turn. Leave Chats in the foreground on that computer, account and project to hear the result. **Unfollow** cancels the announcement. |

![Work showing a synthetic job and one recorded change](docs/work.png)

**GPU** uses worker names, roles and explicit chat titles such as “GPU worker” or “4090 worker”. Give a chat a recognizable title in its client if needed. This filter reports chat state only. It cannot detect hardware availability, utilization or unlabelled machines. “Waiting” means the server is asking for a response. An idle chat has no such request.

Work checks up to 90 recent conversations and 180 additional loaded or selected IDs, excluding archives. It labels a partial list.

**Read when done** follows one specific turn. It can check the last 60 turns, in pages of 12, to find that reply after a disconnect. Codi rechecks its account and project before reading. A temporary outage slows checks to once per minute. It only retries reads. Return to the same computer, account and project with Chats visible, focused and unlocked to resume checks. **Work → Following** lists the announcements for that scope. Use **Check again** to skip the delay or **Unfollow** to cancel one without stopping the job. A missing chat is shown without its old title. If a turn has left the last 60, open its history to read it manually.

You can follow up to ten turns. Closing Codi clears these reminders. Spoken results can be heard by anyone nearby. If playback stops or your headset disconnects, check the transcript before using **Read aloud**.

**Stop task** requires a separate confirmation, even after a voice request. Check the computer, provider, project and turn. Codi checks again before requesting an interruption. It never retries automatically. If the connection drops, refresh before doing anything else. Stopping does not undo edits, roll back external actions or guarantee that subprocesses have stopped.

### Review an action

1. Keep Codi open after sending from **Transcript**. If the server asks to run a command or change files, open the chat and tap **Review request**. You can also find it in **Work → Waiting**.
2. Check the computer and SSH destination, project, conversation and actual command or file changes. A command can run outside the project sandbox and have effects beyond the text shown. Confirm the destination and the entire action only after reading to the end.
3. Choose **Approve once**, **Decline** or **Later**. Some servers offer **Cancel turn** instead of declining a single action. That requires another confirmation. Later leaves the request pending while the connection lasts. Voice input cannot approve anything.

![Reviewing a request to add a test file on a disposable desktop](docs/approval.png)

Codi can handle supported requests on up to eight saved turns it started in Transcript. It rechecks the active turn before sending a single decision. Incomplete changes, unsupported environments, nested prompts, broader grants and permanent policy changes are outside this review flow. The server can perform actions without prompting according to its own policy. Guidance sent to a running turn does not transfer ownership of approvals.

Use **Review in terminal** for the embedded terminal's own prompts. A prompt started by another client may need that original client. Closing Codi or losing a connection can leave a job waiting or unanswered. Check the original client and the job's current state before retrying.

### Another computer

On the client, install the native runtime for the account you want to use. Sign in on the target machine. Verify key-based SSH with a trusted host key and Python 3 there. Open the computer picker, tap **Add server**, enter a friendly name and SSH alias or `user@host`, then **Check SSH → Test → Use selection**. **Test** checks both app servers without sending chat text. The alias, display name and folders stay in `~/.config/codi-voice/servers.json`. **Remove** forgets the entry in Codi and leaves SSH settings intact.

The terminal runs on your device. It uses a private Unix socket forwarded over SSH to the other machine's app server. Project tools run on the selected machine. History and terminal content travel over that connection. Codi disables agent and X11 forwarding. It can start a temporary foreground app server if no managed daemon is available. A temporary server stops with its connection, which can interrupt a task. Keep it connected during work. The remote host needs a compatible runtime and a launcher under `~/.local/bin`. The one-off assistant buttons still use the local profiles.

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

- On supported screen-lock events, Codi stops short turns and playback, disarms hands-free listening, clears Shared words and Screen previews, and cancels pending desktop actions. Already running agent tasks and meeting recording can continue. Behavior depends on the desktop delivering these events. Stop a take explicitly before handing over the device.
- Local speech, vision and notes run on this computer. The local model listens on a private Unix socket and sleeps after two minutes idle. Codi installs no login service.
- Capture brings the chosen app forward, checks its identity and reads its visible rectangle. A missed focus change stops capture. Overlays and notifications inside it can appear in the image. Keep sensitive material out of view. Review the image before sending. Leaving Screen clears its snapshot and conversation.
- For a proposed click, Codi looks for one nearby matching label with local OCR. An uncertain result requires tapping the image. Check the red marker even when a label matched. One confirmation permits one click. Clear popups and release modifier keys and pointer buttons before confirming. Codi checks the window under the pointer and the display scale. If the window or image changes, capture again. Animated windows may be rejected. X11 does not provide a secure input boundary.
- Paste uses the system clipboard and checks the foreground window. In recognized terminals Codi flattens line breaks and sends Ctrl+Shift+V. The draft clears after the shortcut is sent. The target application can still reject a paste. The paste shortcut never sends Enter. Review the destination and text, especially when using a terminal. Clipboard managers can retain copied data.
- Meeting capture and WAV imports support up to four hours. Other microphone turns are limited to three minutes. Hands-free Talk stops earlier on silence. Timestamps are estimates. Check names, figures and decisions against the audio.
- Meeting transcripts, speaker names, revisions, notes and unfinished work including note selection positions and categories are saved unencrypted in `~/.local/share/codi-voice/meetings/projects.sqlite3` with user-only permissions. Audio retention does not erase text. Use **Projects → Delete** for the project and **Recordings → Trash** for audio. Text drafts and local answers outside Meeting live in memory unless optional Talk history is on. The original microphone audio is retained separately. Short recognition clips and temporary Whisper timing output use anonymous memory files. A crash can leave a temporary link in the private cache. Swap, hibernation, crash reports, exports, clipboard managers and assistant history have separate retention behavior.

## Components

[whisper.cpp](https://github.com/ggml-org/whisper.cpp) handles speech, [llama.cpp](https://github.com/ggml-org/llama.cpp) runs [Qwen3.5 4B](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF), [Piper](https://github.com/OHF-Voice/piper1-gpl) uses the [LJSpeech medium voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/ljspeech/medium), and [Tesseract](https://github.com/tesseract-ocr/tesseract) checks control labels. [sherpa-onnx](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html) uses [pyannote segmentation](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models) and [WeSpeaker embeddings](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) locally. The additional Piper presets use [LibriTTS high](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/libritts/high/MODEL_CARD), trained on [LibriTTS by Heiga Zen and colleagues](https://www.openslr.org/60/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Silero VAD](https://github.com/snakers4/silero-vad/tree/63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01) handles speech activity locally. Their respective licenses apply. Model weights and third-party runtime binaries are downloaded during installation.

See [validation and benchmarks](docs/validation.md) for test commands, measured timings and known limits.
