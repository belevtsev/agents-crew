# Visualize Agent Crew workflows

[Install Agent Crew with visualization](install.md#agent-crew-with-visualization) · [Privacy policy](../PRIVACY.md)

The optional pixel office ([`pixel-office` addon](addons.md)) shows recorded activity in Codex or Claude Code. It comes with the local macOS arm64 plugin built from `addons/pixel-office/` (using the `visualizer/` Go module) for Apple silicon Macs. Visualization is off by default, and you can use the Agent Crew orchestration skills with it off.

## Open the office in Codex

1. In the Codex desktop app, open the **Agent Crew** plugin settings and choose **Open pixel office**. The plugin declares both global and thread entry points, so a compatible host can offer the office outside a chat or beside a thread.
2. Choose **Enable visualization** in the office or turn on **Visualization** in the plugin settings. If Codex requests hook approval, review the Agent Crew definitions with `/hooks` and approve the hooks you trust. Codex asks again after every plugin update. Until you approve, the office can show recording as on while nothing is recorded.
3. Start a fresh Agent Crew chat after turning on visualization. Choose **Agent Crew** in the `$` picker and try a request that delegates to a specialist. The office lists recorded sessions. Select one to follow recorded activity or use **Replay** to step through it.

Use the session picker's older and newer controls to browse pages. Your selected recording stays pinned as you browse.

The **Finished** card counts workers whose last observed turn stopped or completed. A follow-up sets a worker back to **Started**. An interrupted worker shows **Interrupted**. When a session ends before a worker's stop event, the office shows **Session ended**, and that worker shows **End not observed**. A session killed without an end event can keep showing **Started** for up to 30 days.

For an especially large recording, the office shows recent activity and indicates when the visible history is limited. Move **Replay** to an earlier point to see an earlier section. If a view is too large to display, use the session picker to open another recording.

The office and plugin settings use native app tools, including OpenAI structured settings. From the Codex CLI, you can ask Agent Crew for **Visualization status**, including whether cleanup is confirmed. Use the desktop app for controls. Lifecycle hooks need the local plugin files in the execution environment and user trust in the current definitions. [OpenAI plugin extensions](https://developers.openai.com/plugins/build/extensions) · [Structured settings](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#structured-settings) · [Plugin packaging and hooks](https://developers.openai.com/plugins/build/plugins)

## Open the office in Claude Code

1. In an interactive Claude Code session, enter `/agent-crew-office` by itself to open **Agent Crew Office**. Select **Enable recording** and check for **Claude recording is on.**
2. Start a fresh session and invoke `/agent-crew` with a request that delegates to a specialist.
3. Enter `/agent-crew-office` to see the recorded workflow. The pane shows the current session's recording. If that session has none, it shows the latest one and says when it started. The pane displays the pixel office where the host supports images, the window has at least 24 rows and the pane is wide enough. The text summary shows the observed roles and activity even when graphics are unavailable.

The night office shows up to five workers at a time. When more workers are observed, it gives priority to active workers, then to recent workers. The pane also reports the latest observed action for the workflow.

The pane uses Claude Code's native mod interface. If the command is missing, start a fresh interactive session and check that Agent Crew is enabled and the current client and policy allow mods. [Claude Code mods](https://code.claude.com/docs/en/plugins/mods/overview) · [Claude Code interface](https://code.claude.com/docs/en/plugins/mods/interface)

## Follow the Coordinator plan

Turning on visualization allows the office to save short Coordinator plan step titles and their reported progress alongside activity metadata. Titles can contain private project details and may appear in the office, the Claude pane, or native calls that read recordings.

An eligible plan has 1–12 steps with titles of up to 80 Unicode characters each. The office saves new revisions when the host can associate a top-level plan or update with the recorded session. It cannot establish which skill requested the plan. The office shows the latest revision at the current replay position and uses the reported steps and statuses. A plan can be missing or out of date if the host does not supply an eligible update.

In Codex, expand **Coordinator plan** to see the steps and use **Replay** to see how the plan changed. In Claude Code, choose **Show plan steps** and use **Previous plan step** or **Next plan step** to browse the current plan.

## Read worker settings

In the pixel office and Claude pane, worker cards show the supported model and reasoning effort settings reported for that worker in place of the numbered badge. Two workers with the same role can have different settings. Missing fields are omitted. Availability depends on what the client reports. [Codex hooks](https://learn.chatgpt.com/docs/hooks) · [Claude Code hook inputs](https://code.claude.com/docs/en/hooks#common-input-fields)

If the client reports a model and omits effort, the card can show an effort labeled **Preset**. This appears only when the reported model exactly matches the shipped default for that worker's role and client. The label describes the shipped configuration and leaves the effort used during the run unverified. If the client reports effort, the card uses the reported setting.

## What gets recorded

- Start a fresh chat after turning on visualization and invoke an Agent Crew workflow skill within ten minutes of session start. In Claude Code, a session you start with `/clear` or `--agent` also counts. Resumed and continued sessions do not. In Codex, start a new chat. The first eligible top-level skill asks the host to call the plugin's native `begin` tool once. A verified call admits the fresh session. A successful independent call to `begin` can also enroll an eligible session. Admission relies on native events and verification, regardless of the wording of your prompts.
- Once the session is enrolled, the plugin records further eligible activity in that session, including later work outside the original topic or an Agent Crew skill. Action symbols above active workers show observed activity. Transfer history remains available when the host supplies enough information to associate dispatches and handoffs. Missing events and identities can leave gaps. Codex shows recorded token counts when its host supplies them.
- The plugin saves activity metadata and eligible Coordinator plan titles. It excludes general prompts, results, commands, assignments, and hidden reasoning. It does not import existing chats or transcripts.
- A Codex fallback specialist appears with its role when it was started under the task name the plugin instructs the coordinator to use. To link a Codex child to its parent, the plugin reads the first line of the child's local transcript when the child starts. If Codex is configured with a custom tool namespace for agent tools, the office shows those calls as generic tool activity, without assignments or handoffs. When a worker is closed with Codex's older agent tools, the office does not record the close and the worker keeps its last observed state.
- Resume detection depends on host events. Claude Code reports startup without a session creation time. A delayed duplicate startup notification can appear fresh after its original admission expires. Use a fresh chat for new recordings.

## Turn off visualization

Turning off stops recording, deletes all saved office recordings for that client on this macOS account, and removes its cleanup job. It cannot be undone. Turn off recording in the client whose data you want to delete.

- In Codex, choose **Disable** in the **Workspace** header, or **Disable visualization** when the office has no sessions to show. Confirm with **Turn off and delete recordings**. When recording is paused or its status is unknown, choose **Delete recordings** and confirm. You can also switch **Visualization** off in the plugin settings, which skips the office's confirmation. If cleanup is pending, select **Retry cleanup**. Check the office or **Visualization status** for the result.
- In Claude Code, enter `/agent-crew-office` and choose **Turn off and delete recordings**, or **Delete recordings** when recording is paused or unknown. Then choose the same label again on the confirmation, or **Cancel**. Check for **Recordings deleted.** If the pane shows **Retry recording cleanup**, select it and check again.

If turning visualization on fails, read the reason shown and check the current status before retrying.

[Confirm cleanup before uninstalling the plugin](install.md#replace-or-remove-the-plugin). Codex and Claude Code have their own on/off setting, receipts, and metadata under `~/.local/state/agent-crew-office/codex` and `~/.local/state/agent-crew-office/claude`. While enabled, a local macOS job checks hourly and deletes recordings after 30 days of inactivity. If the recording switch or the recording database is damaged, or macOS does not run the job, recordings can stay longer. Delete them yourself in that case. The office may not notice every kind of damage. See [Paused, unknown and failed states](#paused-unknown-and-failed-states).

## Paused, unknown and failed states

Each account has one recording profile per client. Turning recording on or choosing Resume binds it to the plugin installation and client configuration folder you use. Resuming from a second profile moves it there and pauses the first. The hourly job checks only the recorded profile.

A paused recording saves nothing new and hides saved recordings until you resume. They are kept, and still expire after 30 days of inactivity while the hourly job runs and can read them. **Resume recording** (Claude Code) and **Resume visualization** (Codex) appear for the first three messages below.

| Message | What to do |
| --- | --- |
| Recording is paused until you confirm it for this installation. Saved recordings are kept. | Resume, or delete the recordings. |
| The plugin was installed again. Recording is paused until you resume it. Saved recordings are kept. | Resume, or delete the recordings. |
| Recording was turned on from another profile. Resume to use it here instead. Saved recordings are kept. | Resume to move recording to this profile, or go back to the other one. |
| The plugin is no longer installed in this profile. Saved recordings are kept until they expire or you delete them. | Install the plugin again, or delete the recordings. |
| This plugin installation could not be checked, so recording is paused. Saved recordings are kept. | Install the plugin from its marketplace as the [install guide](install.md#agent-crew-with-visualization) describes, or delete the recordings. |
| New sessions are not recorded because this Mac's clock moved back. Wait for the time to catch up, or turn recording off and on. Turning it off deletes saved recordings. | Correct the clock and wait, or turn recording off and on. |
| Recording needs your normal home folder. Start the client without changing HOME and try again. | Restart the client with your account's home folder. Turning recording off does not require this. |
| Your LaunchAgents folder or a folder above it cannot be used safely. Check their owner and permissions, then try again. | `~/Library/LaunchAgents` must be a real folder, not a link. If another account such as root owns it, run `sudo chown "$(id -un)" ~/Library/LaunchAgents`. Then run `chmod u+rwx,go-w ~/Library/LaunchAgents`. If the folder is missing, you must be able to write to `~/Library`, so check its owner and run `chmod u+rwx ~/Library`. Group and others must not be able to write to `~/Library` either. |
| The recording folder or a folder above it is not private to your account. Fix its permissions and try again. | Your home folder, `~/.local` and `~/.local/state` must be real folders, not links, that you own and that group and others cannot write to. Make `~/.local/state/agent-crew-office` and the folders in it real folders that you own, with mode 700. |
| The recording switch is damaged. Delete recordings to reset it. If that fails, see the visualizer guide. | Delete the recordings. The recording database can also be the damaged part. Recordings may not expire until you delete them. If deleting fails, [remove the files by hand](#remove-the-files-by-hand). |
| The hourly cleanup job could not be checked. Try again, or see the visualizer guide. | Try again. If it persists, [remove the files by hand](#remove-the-files-by-hand). |
| Another window is changing this setting. Try again. | Try again. |
| The recording status could not be read. Try again. | Try again. |
| The hourly cleanup job is not running, so recordings may stay longer than 30 days. Allow it in System Settings > General > Login Items, or turn recording off. | Allow the job, or turn recording off. |

## After uninstalling the plugin

If you uninstall with recording on, recording pauses. Saved recordings expire after 30 days of inactivity and the job then removes itself, unless the recording switch or database is damaged or macOS does not run the job. A job with no saved recordings removes itself at its next hourly run. If the job cannot tell whether the plugin is installed, it stays. Installing the plugin again leaves recording paused until you choose Resume, which keeps the recordings.

To delete the recordings without the plugin, run the copy of the program that stays in the recording folder. Replace `<client>` with `codex` or `claude`.

```sh
"$HOME/.local/state/agent-crew-office/<client>/crew" disable --client <client> --delete-recordings
```

Success prints `Recording is off. All saved Codex recordings are deleted.` or `Recording is off. All saved Claude Code recordings are deleted.` Without `--delete-recordings`, the command changes nothing and exits with an error.

### Remove the files by hand

Use this only when turning off keeps failing. It permanently deletes that client's recordings. Quit the client, then stop the job. An error here can mean that no job was loaded.

```sh
launchctl bootout gui/$(id -u)/com.belevtsev.agent-crew.office.<client>
```

Then move `~/Library/LaunchAgents/com.belevtsev.agent-crew.office.<client>.plist` and the folder `~/.local/state/agent-crew-office/<client>` to the Trash, and empty it when you are sure. Leave other registrations alone. Removing only the folder can leave the scheduled job behind.

## Client checks

On an Apple silicon Mac, the built package loaded and exposed its office through the Codex `0.180.0` app server. A separate compatibility fixture exercised the same native mechanisms on the Desktop-bundled Codex CLI `0.180.0-alpha.5.1`. Claude Code `2.1.358` checks exercised the native interactive terminal pane, including text output and image output in a graphics-capable terminal fixture. Desktop rendering in either client and live `launchd` registration remain unverified.
