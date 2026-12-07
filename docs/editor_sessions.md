# Editor application boundaries

The desktop shell depends on `EditorService`. The service does not import or
launch the desktop shell. Call `ui_editor.run_editor()` to launch the editor;
the existing `ui_productivity_gui.UiProductivityApp().mainloop()` entry remains
available as a compatibility adapter.

## Host transport

`application.editor_host.EditorHost` describes the outgoing transport. The shell
connects it with `EditorService.attach_host(host)` and forwards decoded messages
and lifecycle changes through `handle_host_message()` and `handle_host_state()`.
The service owns bridge preparation, UI projection, command responses and close
acknowledgements. `publish_ui_state()` requests a full UI refresh.

The shell still owns WebView2 initialization, repair, JSON decoding and process
shutdown. It does not access the service's private canvas bridge or host fields.

The desktop HTTP relay reuses loopback command and polling connections. If
forwarding a correlated command fails, the host resolves that request with
an unknown outcome rather than automatically resending a possibly applied edit.

Each launch creates a random control token. `/api/push` and `/api/pull` require
`X-Bridge-Token`; the request `Host` must be the bound loopback authority,
`Origin` must be absent or the editor's own origin, and POST bodies must be
`application/json`. The native host receives the token as `--bridge-token`.
Browser-debug mode passes it in the URL fragment. The page stores it in session
storage before removing the fragment so refreshes keep working. The bridge does
not grant cross-origin access, even to other localhost ports.

The native host allows top-level navigation only to the loopback editor URL it
was launched with, including its path and query. Fragment changes are allowed;
new windows are blocked. The host checks `WebMessageReceived.Source` against the
same URL before processing native commands or forwarding messages. It starts the
outbound relay only after successful editor navigation and sends editor state
only while that document is current.

The document bridge owns the DSL snapshot. The DSL drawer formats that snapshot only while open, and an edited draft keeps the revision actually shown. Canvas messages own scene and selection; a page scene carries its options and document revision together. `ui_delta` carries changed inspector/tree fields; a full projection resets its sequence base. Widget rows outside the scroll viewport are not instantiated. Preview replay runs at background priority in design mode; a generation is marked current only after the real framebuffer is blitted for the active page, revision and resource scope.

## Scenario lifecycle

`application.scenario_session.ScenarioSession` owns recorded/imported scenarios,
replay progress, results, difference reports, session-local request mappings and
the guard that prevents replay actions from being recorded again.

Its `ScenarioRuntime` callbacks expose only the capabilities needed for replay:

| Capability | Owner |
| --- | --- |
| Read the current project, page and running state | Editor service |
| Enter run mode and collect a checkpoint | Editor service |
| Capture/reset and restore runtime state | Editor service |
| Execute an action using the replay's request mapping | Editor service |
| Decide replay order, stop on differences, export reports | Scenario session |
| Refresh preview after replay changes | Editor service |

Runtime backups remain opaque to the scenario session. The session neither
imports `EditorService` nor receives the service object. The service keeps its
existing `_scenario_*` forwarding methods for command dispatch and compatibility.
Commands continue to use the service's existing command lock; this extraction
does not introduce another scheduler or synchronization boundary.

`tests/python/test_scenario_session.py` covers the session using an in-memory runtime, including
restoration, recording suppression, differences, document isolation and request
mapping isolation. `tests/python/test_editor_host.py` checks transport response ordering and a
desktop adapter that has access only to the public service methods.

## Project publication

`application.project_changes` binds a proposal to a document identity and revision. GUI hot edits share the domain's widget validation and commit only the changed paths. A successful batch creates one revision; a no-op, stale proposal or validation error does not. Selection and run-mode state are not persisted by a proposal.

CLI `generate` / `tune` and desktop export use `application.project_export.prepare_export` to generate in private staging, verify sources, reconcile legacy ownership and compute the expected changes. Desktop export prepares outside the command lock and checks the captured document, revision and on-disk input again before publishing. Exporting does not save a dirty desktop document. `tune` publishes the changed DSL last; unchanged DSL retains its original formatting and timestamps. Treat direct calls to the lower-level Python emitters as build primitives for private output directories, not as the transactional editor/CLI entry point.

`infrastructure.publication` uses a per-user OS lock and a recovery journal in `%LOCALAPPDATA%/LVGLGui/publication` on Windows, separate from autosave drafts. Originals and staged replacements are kept on the target's volume. The editor and CLI recover pending work before using the same document or output tree. A locked rollback or an independently modified target stops recovery with a diagnostic; keep both the journal and the indicated backups, release the lock or resolve the conflicting content, then retry. Other processes do not see an instantaneous cross-file snapshot; a failed publication may leave empty newly created directories.

The ownership receipt `.agent-gui/export-ownership.json` belongs to the editor, not to the generated firmware. Existing `user/` code and unrelated files are not owned. Resolve an ambiguous legacy region or foreign target by moving the hand-written code to a known user-owned location or choosing a fresh export directory. Do not edit an ownership receipt to authorize overwrites.

First save and Save As use the same transaction for the DSL and all referenced original images. A target image with different bytes is a resource conflict, not permission to overwrite the document. Unsaved imports live under the recovery session, not the shared image library; restoring a draft restores its staged originals before handing ownership to the new session. The active `ProjectAssets` token scopes preview URLs, decoded bytes and the LVGL host. Changing project or confirming a migration invalidates the old namespace even if the widget tree and document revision are unchanged.

Each running editor holds an OS lock on its recovery session. Other windows cannot offer, restore, dismiss or delete that session. A crash releases the lock. Restoring an inactive session copies its originals and persists the replacement draft **before** deleting the source; if persistence fails, the old session remains recoverable. Launching or rebuilding the SDK host does not terminate another editor process.

Close uses separate identifiers for the native window request and each request/reply message. A dirty confirmation belongs to that document and revision. Only the backend’s matching acknowledgement releases the native window; a browser cancellation, failed save or superseded confirmation cannot discard another revision.

Run `python scripts/verify_editor_workflow.py --publication` for the real Windows save/export workflow. The verifier checks the revision acknowledged by the UI, the edited text on disk and in the emitted C page, and the original hand-written hook bytes.

## Editor operations

`canvas_web/command_registry.js` supplies shared action definitions, availability,
shortcuts and busy state to the toolbar and searchable command palette. Text
inputs retain their own undo/redo; save and preview shortcuts remain available
while editing, except during IME composition.

`EditSession` waits for property acknowledgements before changing mode or starting
native validation. The preview entry also sends an explicitly edited DSL draft
through `flush_edits`; invalid or concurrently changed drafts remain visible and
block the operation. Stopping native validation does not require valid input.

The `CommandClient` and `EditSession` sources live in `frontend/src/`. Types
describe the existing v2 wire fields and DOM adapter boundary; they do not add
runtime work to a request. The editor, Node tests and frozen package all use the
same generated scripts in `canvas_web/`. The WebView2 workflow dispatches
composition events to verify shortcut suppression and revision ordering; this
does not replace hands-on testing with a system IME.

The page panel stores its preferred height and collapsed state in the desktop
workspace settings. Its rendered height may shrink temporarily in small windows
without overwriting the saved preference.

Run `python scripts/verify_editor_workflow.py` for real WebView2 interaction
evidence. Each invocation uses an isolated data directory and retains its fixture,
command checks, browser errors and screenshot, including reports from failures.

Native validation reuses complete SDL2 paths from the discovered runtime before
considering the writable cache. Each request retains its own cancellation token;
cancelled workers must not publish progress, failures or a simulator process into
a newer request. SDL2 downloads use private staging directories so overlapping
requests cannot delete or overwrite another download.

For packaged runtime regression coverage, run
`python scripts/verify_editor_workflow.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --native-validation --locked-sdl-cache`.
This holds a Windows file lock on an isolated legacy SDL2 download cache while
the editor builds, starts and stops the native simulator using bundled tools.

Windows native validation uses `CREATE_NO_WINDOW` for compiler/font helpers,
process discovery/cleanup and simulator launch. This suppresses console windows
while keeping the SDL/Win32 simulator window visible and build diagnostics in
the editor log.
