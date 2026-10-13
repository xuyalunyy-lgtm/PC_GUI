/* Request correlation and edit-aware dispatch, independent of DOM and transport. */
(function (global) {
  "use strict";

  function create(options) {
    const send = options.send;
    const editSession = options.editSession;
    const schedule = options.setTimeout || global.setTimeout.bind(global);
    const cancel = options.clearTimeout || global.clearTimeout.bind(global);
    const now = options.now || Date.now;
    const timeoutMs = options.timeoutMs == null ? 120000 : options.timeoutMs;
    const waiters = new Map();
    let requestSequence = 0;

    function nextRequestId() {
      return "req-" + (++requestSequence) + "-" + now();
    }

    function resolveResult(result) {
      if (!result || result.request_id == null) return false;
      const waiter = waiters.get(result.request_id);
      if (!waiter) return false;
      waiters.delete(result.request_id);
      cancel(waiter.timer);
      waiter.resolve(result);
      return true;
    }

    function dispatch(action, transmit) {
      try {
        const result = editSession ? editSession.dispatch(action, transmit) : transmit();
        return Promise.resolve(result).catch(function (error) {
          return { ok: false, error: String(error && error.message || error) };
        });
      } catch (error) {
        return Promise.resolve({ ok: false, error: String(error && error.message || error) });
      }
    }

    function command(name, payload, isActive) {
      return dispatch(name, function () {
        if (isActive && !isActive()) return { ok: false, cancelled: true };
        send({ type: "command", name: name, payload: payload || {} });
        return { ok: true, sent: true };
      });
    }

    return {
      nextRequestId: nextRequestId,
      command: command,
      commandAsync: function (name, payload) {
        const request_id = nextRequestId();
        const body = Object.assign({}, payload || {}, { request_id: request_id });
        return new Promise(function (resolve) {
          const timer = schedule(function () {
            resolveResult({ ok: false, error: "操作超时", request_id: request_id, timeout: true });
          }, timeoutMs);
          waiters.set(request_id, { resolve: resolve, timer: timer });
          command(name, body, function () { return waiters.has(request_id); }).then(function (result) {
            // Validation failure completes the request now, without a two-minute timeout.
            if (!result.ok) resolveResult(Object.assign({}, result, { command: name, request_id: request_id }));
          });
        });
      },
      intent: function (intent) {
        const payload = Object.assign({}, intent || {});
        return dispatch(payload.type, function () {
          options.sendIntent(payload);
          return { ok: true, sent: true };
        });
      },
      resolveCommandResult: resolveResult,
    };
  }

  global.CommandClient = { create: create };
})(window);
