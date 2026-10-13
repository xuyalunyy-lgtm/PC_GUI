/* Editing transaction boundary. UI adapters provide values; this module owns flushing. */
(function (global) {
  "use strict";

  const LEAVE_EDIT_ACTIONS = new Set([
    "set_page", "select", "undo", "redo", "exit_scope", "enter_component",
    // A blur can start a property request before a preview button is clicked.
    // Wait for that request as well as edits still waiting for their debounce.
    "set_run_mode", "start_simulator",
  ]);

  function failure(error) {
    return { ok: false, error: String(error && error.message || error || "属性提交失败"), property_error: true };
  }

  function create(options) {
    const adapter = options || {};
    let flushing = null;

    function report(result) {
      if (adapter.onFailure) adapter.onFailure(result);
      return result;
    }

    function validate() {
      return adapter.validate ? adapter.validate() : null;
    }

    async function flush() {
      let invalid = validate();
      if (invalid) return report(invalid);
      if (adapter.commit) adapter.commit();
      for (;;) {
        let inflight = adapter.getInflight ? adapter.getInflight() : [];
        const pending = adapter.hasPending && adapter.hasPending();
        if (!inflight.length && !pending) break;
        invalid = validate();
        if (invalid) return report(invalid);
        if (!inflight.length && pending) {
          adapter.commit();
          inflight = adapter.getInflight ? adapter.getInflight() : [];
        }
        if (!inflight.length) {
          // A blocked adapter must not leave the browser in a busy loop.
          if (adapter.hasPending && adapter.hasPending()) return report(failure("属性尚未完成提交"));
          break;
        }
        const results = await Promise.all(inflight);
        for (const result of results) {
          if (!result || result.ok === false || result.error) {
            return report(failure(result && (result.error || result.message)));
          }
        }
      }
      invalid = validate();
      if (invalid) return report(invalid);
      return { ok: true, payload: adapter.getPayload ? adapter.getPayload() : {} };
    }

    const session = {
      flushPendingEdits: function () {
        if (!flushing) {
          flushing = flush().catch(function (error) {
            return report(failure(error));
          }).finally(function () { flushing = null; });
        }
        return flushing;
      },

      dispatch: function (action, send) {
        if (!LEAVE_EDIT_ACTIONS.has(action)) return send();
        const needsFlush = flushing || (adapter.needsFlush && adapter.needsFlush());
        if (!needsFlush) return send();
        return session.flushPendingEdits().then(function (result) {
          if (!result.ok) return Object.assign({}, result, { blocked: true });
          return send();
        });
      },
    };
    return session;
  }

  global.EditSession = { create: create };
})(window);
