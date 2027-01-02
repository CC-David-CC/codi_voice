# Choosing a Codi Voice setup

Codi Voice is a development release for Ubuntu and X11. The controls below apply to this application. They do not lock the operating system, control other programs or establish regulatory compliance. Use synthetic data for evaluation before approving a deployment for sensitive work.

| Setting | Starting point | What to verify |
| --- | --- | --- |
| An individual with a private computer | Personal, the default | All five modes retain audio by default, even canceled takes. Review retention and the sign-in used for Chats. |
| Taking turns with friends | Shared speaking session | Ask first. No personal history, account, generated answer or desktop action is available in this window. Clear before passing the device. |
| A child using a device independently | A separate, restricted OS account with [Shared](policies/shared.json) | Use approved devices and external account controls. Keep the adult session locked. Establish who may listen, speak or record. |
| Teaching, interviews or meetings | [Local](policies/local.json) | Obtain permission, check the mic meter and play a short test. Check original audio behind each finding. Decide how to handle names, corrections and disposal. |
| Reading project status | [History](policies/history.json) | Check the selected account. This example enables local Codex history and disables agent instructions. |
| A team using a named host | [Team](policies/team.json) | Replace the example alias and check permissions on the target. This example allows reviewed messages through QCodex and keeps native terminals disabled. |
| An organization with sensitive, regulated or government data | Start with a separate lab using [Local](policies/local.json) and no sensitive content | Complete the deployment review below before production. A local model alone does not satisfy a data-handling policy. |

## Shared sessions

Finish and exit the personal window first. Use the **Shared speaking session** desktop action or run `codi-voice --shared`. A running Codi session keeps the other mode from starting on the same desktop login. A second launch of the same mode normally brings its window forward. Codi never closes an existing meeting or terminal automatically to make the switch.

The launcher coordinates through advisory locks in the private runtime directory and checks known application names on the session bus. A minimal login without a runtime directory uses a per-user temporary directory. Empty directories can remain after exit. This is a guard against overlapping use within Codi. It cannot prevent other programs, different users, isolated environments or uncooperative installations from recording. For unattended use, give the person a separate restricted OS login with only the approved launcher and OS capabilities. Never hand over an unlocked administrator or developer account.

![Shared practice on a test desktop](shared.png)

Pick **Stories** for an opening line or **Three words** to build a sentence together. In **Riddles**, tap **Hear clue**, make a guess and tap **Show answer**. Other answers can be valid. There is no scoring. Each activity also works without the microphone. If everyone agrees to a voice turn, tap **Speak** and then **Finish**. Listening stops automatically after 30 seconds. Tap **Read my words**, **Clear** or move to the next prompt. Changing activities also clears the last turn. Text clears on focus loss, exit or after about one minute outside an active operation. During listening or playback, losing focus also requests cancellation. Shared only reads the built-in prompts or a local transcription. Recognition can be wrong. It has no remote chat, open-ended model, file browser, clipboard button, named meeting, speaker identification or automatic listening. An empty `allow` list leaves only the built-in activities and playback.

The microphone and speech playback use anonymous [Linux memory files](https://man7.org/linux/man-pages/man2/memfd_create.2.html). No WAV is added to the archive. These are not guarantees of secure erasure. Screen captures, other processes, memory dumps, swap and hibernation are outside the app. In particular, [X11 clients can have broad access to a display](https://www.x.org/guide/communication/). Enforce isolation at the operating system or device level.

## Accessible setup

![Shared on the compact test desktop with both reading options enabled](shared-contrast.png)

Shared keeps **Large text** and **Contrast** in the current window. Personal and managed users can choose **Settings → Reading**. Codi follows GTK's HighContrast theme and disabled animations. Reduced motion stops the idle waveform and custom swipe inertia. Live meters still update. Use [keyboard navigation](../README.md#reading-keyboard-and-touch) to change panes, navigate evidence and leave an embedded terminal.

[Numbered controls](../README.md#numbered-controls) require both screen and control permissions. A short-lived local AT-SPI reader matches the selected active window to a process and frame. It requests names, geometry and state for eligible controls, skipping editable fields, password fields and terminals. The desktop may expose sensitive names and the underlying snapshot may contain visible private information. Badges remain separate from that image. Enabling accessibility can also expose controls to other applications in the same login. Codi leaves that desktop switch to the user or administrator.

Test your actual desktop magnification, screen reader, keyboard layout, hardware controls and input devices with users. In particular, check focus in native clients, spoken output routing and visibility of review dialogs. A window snapshot is still an image. The marker requires visual verification. Disable desktop control where the user cannot independently check a proposed click.

## Deployment policy

Use the examples as starting points. Install the policy separately. The [managed package](managed-build.md) requires an approved policy even when `/etc/codi-voice` is absent. A personal installation defaults to Personal when that directory is absent. With the directory present, both launchers require `/etc/codi-voice/policy.json`. Both the directory and the regular file must be owned by root, free of symlinks and unwritable by group and others. Make the file readable by users. An invalid configuration stops startup. No environment variable or CLI flag replaces an installed policy. The `--shared` flag can only reduce access.

1. Run the validator as the user. The example below only inspects candidate files.

   ```bash
   ~/.local/bin/codi-voice --check-policy docs/policies/local.json
   ~/.local/bin/codi-voice --policy
   ```

2. Have an administrator review the JSON and deploy it through the organization's configuration tooling. Use a root-owned directory with mode 0755 and a file with mode 0644. Never place secrets in the file. Stage changes on the same filesystem, validate them and use atomic replacement. Keep the last approved configuration for rollback.
3. Plan updates between sessions. Ask users to finish recordings and native terminals, save work, close Codi and restart it after deployment. Compare `--policy` with the approved settings. To roll back, restore the previous valid policy and restart. Removing the entire policy directory disables the managed package and widens access on the next launch of a personal installation.
4. Validate with a clean OS account. Launch the permitted actions, try each denied action from the menu, command line and keyboard, verify the output device and check the recording policy. The [test matrix](validation.md) describes the isolated fixtures.

### If a policy changes during use

Codi compares the trusted system policy with the configuration it read at launch. It checks in the desktop loop, during capture and before operations such as opening a microphone, connecting to an assistant, sending a request or finishing a file selection. A new system policy on a personal installation also counts as a change. Simply reordering JSON fields or the capability list keeps the same effective rules.

When Codi detects different settings, a missing policy or unsafe permissions, it hides the old session, cancels open requests, stops local capture and closes its terminal clients and connections. Shared clears the current turn. The personal app tries to save the active meeting transcript. It asks the user to close Codi. Reinstating the old policy cannot unlock that process. Reopen and check **Recordings** for interrupted takes. Changes still being made in an open dialog and unsaved drafts can be lost. If audit was enabled at launch, a `policy_changed` event reports the stop without including the file contents.

These checks are periodic. A short change between checks can be missed and an action already in flight may finish. The application cannot revoke data that has left the device or guarantee an external job has stopped. Use independently administered device and server controls where immediate revocation is required.

### Version 1 fields

Use a UTF-8 JSON object of up to 16 KiB. Extra keys, duplicate keys, duplicate list entries, malformed values and incompatible permissions are rejected. `version` must be the integer `1`. Set `profile` to `managed` or `shared`. Omitted lists are empty.

| Field | Controls |
| --- | --- |
| `allow` | List of optional capabilities below. Managed still supports typing, local conversation, reviewing the user's existing meetings and recordings, clipboard copy, and local read-aloud. Shared supports only optional microphone use. |
| `providers` | Allowed app-server profiles, `QCodex` or `Codex`. Listing one permits opening that local history. The server owns the login, model and project tools. |
| `ssh_hosts` | Exact SSH aliases or `user@host` entries. Empty disables SSH. Requires a provider. The system's SSH configuration, DNS and known hosts determine the actual endpoint. Independently administer those and enforce an outbound network policy. |
| `recording_days` | Optional fixed retention for new archived WAVs, including imports. Set 1, 7, 30, 90, 365 or 0 for indefinite. Omit to allow user preferences. Prior files keep their existing metadata. A fixed policy also disables individual deadline changes in the app. It does not prevent a user from moving files to Trash. Shared does not accept this field. |
| `audit` | Optional boolean. Emit best-effort categorical events to local syslog, default false. Events can describe app start, sound checks, capture, connection, prompt, terminal, screen, click, paste, undo paste, export, review decisions, interruption, changes to deadlines, discarded progress and moves to Trash. Event data excludes audio, request and answer text, host names, file paths, identifiers and credentials. The OS may add process and account metadata. |

| Capability | Effect |
| --- | --- |
| `microphone` | User-initiated microphone capture. Managed recording saves to disk. The optional eight-second level check discards the samples. Shared uses a short temporary turn. |
| `computer_audio` | Adds separate playback capture to a meeting. Requires microphone. The audio system controls routing and can remap what an input contains. |
| `hands_free` | Enables opt-in repeated microphone turns in Talk. Requires microphone. |
| `voice_interrupt` | Allows a further choice to keep the microphone recording while Codi speaks. Requires `hands_free`. Both choices are off on entry. The original mic recording includes room sound and echoes. |
| `talk_history` | Allows the user to enable local plain-text storage for up to 12 completed Talk exchanges. Removing the capability stops access in Codi. It leaves previously saved files on disk. |
| `global_shortcut` | Permits the optional Ctrl+Shift+F8 hold shortcut while Codi runs on X11. Requires microphone. |
| `dictionary` | Personal and project spelling lists and local vocabulary hints for dictation and chat drafts. |
| `learn_words` | Permits optional storage of repeated correction pairs for review. Requires dictionary. |
| `undo_paste` | Permits AT-SPI checks and reviewed removal of an exact text insertion in a compatible field. Requires paste. |
| `screen` | Allows choosing and capturing a window. |
| `control` | Enables the reviewed click path. Requires screen. |
| `paste` | Enables reviewed paste into another application. |
| `files` | Enables Codi's WAV import, text and support report export dialogs and file-manager shortcuts. |
| `project_backup` | Allows full [encrypted project backups](backups.md), verification and restore. Requires `files`. Omitted from every managed example. Separate backup files may outlive the source's retention deadline. |
| `agent_tasks` | Enables one-off and saved assistant instructions. Requires a provider. These can use project tools, account credits and networks. |
| `agent_activity` | Enables Work for a permitted provider. Reads job status, assistant messages, file-change records and recent event data. That data can include sensitive commands and output. Supports local speech, including one-time completion announcements. |
| `agent_interrupt` | Allows reviewed interruption of a single active turn, including turns started in another client. Requires `agent_tasks` and `agent_activity`. The example policies omit this capability. |
| `agent_reviews` | Allows the user to approve a supported command or file change once on an active saved turn started through Transcript. Requires `agent_tasks` and `agent_activity`. A server's Cancel turn response also needs `agent_interrupt`. The example policies omit this capability. |
| `share_image` | Enables the explicit one-off image checkbox. Requires screen and agent tasks. |
| `share_passage` | Enables the text-only quotation review between a saved meeting and a chat draft. Requires `agent_tasks`. The supplied managed examples omit this option. It has no effect on text the user enters manually or the tools of an external agent. |
| `terminal` | Embeds the native client with its own input, commands, permissions, login behavior and approvals. Requires agent tasks. |

Each permission covers a Codi feature. In particular, disabling file dialogs, desktop paste, screen sharing or terminal embedding is not data loss prevention. Users can copy text, and an enabled agent can access other data and services through its own tools. Terminal input travels directly to the native client. Disable providers entirely when external inference is unacceptable. Keep local-only machines offline through independent network controls. An alias allowlist alone cannot constrain a user who controls the SSH client configuration.

Managed backup access needs its own review. Encrypted project copies include deleted wording in prior revisions and can remain after audio expiry. Restoring gives new local audio the destination's retention period. Establish approved destinations, key custody, recovery drills and disposal rules before granting access. See [the backup guide](backups.md).

### Approval boundaries

The server owns its tool policy. An account with permission to submit instructions may perform actions without a separate confirmation. The application review controls apply only to prompts the saved turn's own app-server connection receives. The native terminal controls its independent approvals. Limit terminal and task capabilities separately.

In Transcript, only the active, matching command or file change can be approved once. A review cannot add a permanent rule or grant a working directory. Codi refuses to show an approval option for unrecognized or incomplete requests, including unrepresentable controls or oversized edits. The optional local audit stream records the category of attempted decisions. It cannot verify that the server actually executed the action. Monitor the server independently.

## Before production use

- Establish the allowed data types, purpose, retention, permissions, disclosure, review and escalation procedure. Use separate least-privileged accounts. Keep production data away from development and test profiles.
- Use an administrator-controlled, versioned distribution. The default install lives in the user's home and a user with shell access could change it. Review code, model licenses, dependencies, build provenance, approved update sources and rollback. Record the exact tested version, hardware and configuration. [NIST's Secure Software Development Framework](https://csrc.nist.gov/pubs/sp/800/218/final) is a reference for planning a software assurance review.
- Protect the device, swap, hibernation, displays, backups, remote access, microphone and outputs. The default archive and meeting database are unencrypted. Review single sign-on, endpoint isolation, package signatures and offline model provisioning separately. Codi supplies no organizational identity service, tenant isolation or validated cryptographic module.
- If damaged preferences, server entries or dictionaries are replaced, the original contents can remain in a private `*-unreadable-*.json` file under the Codi configuration folder. Account for these recovery copies in your retention plan.
- Verify end-to-end retention. On launch Codi moves eligible expired WAV folders to Trash. Pending jobs, including paused and failed transcriptions, protect the source archive from app cleanup. **Recordings → Storage and privacy** shows these jobs, expired takes and folders that need review. Unexpected contents or uncertain recording identity stop automatic removal. Trash, optional Talk history, meeting text, names, revisions, exports, cached processing files, provider history, backups and logs have separate lifecycles. An app setting cannot enforce legal holds, secure disposal or deletion across systems.
- Validate monitoring independently. Codi's optional events are best effort and omit native terminal contents, external agent activity, detailed approvals and downstream actions. They cannot serve as an authoritative audit log. Provider, system and administrator controls need separate evaluation.
- Test offline startup, denied capabilities, power loss, disk exhaustion, headset changes, long sessions, access after logout and recovery on target hardware. Check accessibility with actual users and assistive technologies. Evaluate model error on the intended languages, microphones, distances, number of speakers and overlapping speech. Require human review before relying on a transcript or attribution.
- Obtain independent privacy, security, accessibility and deployment review for the exact use case. No government authorization, sector-specific compliance, child-safety assurance or enterprise certification is claimed.
