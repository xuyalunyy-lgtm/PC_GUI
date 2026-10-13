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
