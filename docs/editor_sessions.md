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
Existing bridge traffic retains its preview preparation and font-mount behavior.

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

`test_scenario_session.py` covers the session using an in-memory runtime, including
restoration, recording suppression, differences, document isolation and request
mapping isolation. `test_editor_host.py` checks transport response ordering and a
desktop adapter that has access only to the public service methods.

## Editor operations

`canvas_web/command_registry.js` supplies shared action definitions, availability,
shortcuts and busy state to the toolbar and searchable command palette. Text
inputs retain their own undo/redo; save and preview shortcuts remain available
while editing, except during IME composition.

`EditSession` waits for property acknowledgements before changing mode or starting
native validation. The preview entry also sends an explicitly edited DSL draft
through `flush_edits`; invalid or concurrently changed drafts remain visible and
block the operation. Stopping native validation does not require valid input.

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
