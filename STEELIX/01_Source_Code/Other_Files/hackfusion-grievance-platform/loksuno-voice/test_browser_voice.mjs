import assert from "node:assert/strict";
import test from "node:test";
import { createBrowserVoiceController } from "./browser-voice.js";

function makeFakeStream() {
  let stopped = 0;
  return {
    getTracks: () => [{ stop: () => { stopped += 1; } }],
    stoppedCount: () => stopped,
  };
}

test("browser voice happy path: start -> listening -> speaking -> end releases mic and revokes session", async () => {
  const states = [];
  const fetches = [];
  const stream = makeFakeStream();
  let sdkArgs = null;
  let endSessionCalls = 0;

  const ctrl = createBrowserVoiceController({
    getAuthToken: () => "tok_local",
    getOptions: () => ({ mode: "inbound_intake", consentConfirmed: true }),
    onState: (s) => states.push(s),
    getUserMedia: async () => stream,
    fetchFn: async (url, init) => {
      fetches.push({ url, init });
      if (url === "/voice/browser/sessions") {
        return {
          ok: true,
          json: async () => ({
            session_id: "brw_test_1",
            signed_url: "wss://api.elevenlabs.io/v1/convai/conversation?sig=secret_sig",
            dynamic_variables: {
              voice_direction: "inbound",
              voice_transport: "browser_voice",
              voice_consent_required: "false",
              secret__voice_inbound_cap: "cap_secret_never_shown",
            },
          }),
        };
      }
      return { ok: true, json: async () => ({ revoked: true }) };
    },
    loadSdk: async () => ({
      Conversation: {
        startSession: async (args) => {
          sdkArgs = args;
          args.onConnect({ conversationId: "conv_brw_1" });
          args.onModeChange({ mode: "speaking" });
          args.onModeChange({ mode: "listening" });
          return { endSession: async () => { endSessionCalls += 1; } };
        },
      },
    }),
  });

  const started = await ctrl.start();
  assert.equal(started.started, true);
  assert.equal(sdkArgs.signedUrl, "wss://api.elevenlabs.io/v1/convai/conversation?sig=secret_sig");
  assert.equal(sdkArgs.connectionType, "websocket");
  assert.equal(sdkArgs.dynamicVariables.secret__voice_inbound_cap, "cap_secret_never_shown");
  assert.ok(fetches.some((f) => f.url === "/voice/browser/sessions/brw_test_1/bind"));
  assert.equal(ctrl.getState(), "listening");

  // Double-start blocked while active!
  const dup = await ctrl.start();
  assert.equal(dup.started, false);
  assert.equal(dup.reason, "already_active");
  assert.equal(fetches.filter((f) => f.url === "/voice/browser/sessions").length, 1);

  await ctrl.end();
  assert.equal(ctrl.getState(), "ended");
  assert.equal(stream.stoppedCount(), 1);
  assert.equal(endSessionCalls, 1);
  assert.ok(fetches.some((f) => f.url === "/voice/browser/sessions/brw_test_1/end"));

  // No secrets leaked in any emitted UI state!
  const emitted = JSON.stringify(states);
  assert.equal(emitted.includes("secret_sig"), false);
  assert.equal(emitted.includes("cap_secret_never_shown"), false);
  assert.equal(emitted.includes("wss://"), false);
});

test("permission denial never calls backend, never reserves budget, and surfaces error", async () => {
  const states = [];
  let fetchCalled = 0;

  const ctrl = createBrowserVoiceController({
    getAuthToken: () => "tok_local",
    getOptions: () => ({ mode: "inbound_intake", consentConfirmed: true }),
    onState: (s) => states.push(s),
    getUserMedia: async () => {
      throw new DOMException("Permission denied", "NotAllowedError");
    },
    fetchFn: async () => {
      fetchCalled += 1;
      throw new Error("should not be called");
    },
  });

  const res = await ctrl.start();
  assert.equal(res.started, false);
  assert.equal(res.reason, "mic_denied");
  assert.equal(fetchCalled, 0);
  assert.equal(ctrl.getState(), "error");
});

test("missing consent blocks start before microphone prompt or backend request", async () => {
  let micCalls = 0;
  let fetchCalls = 0;
  const ctrl = createBrowserVoiceController({
    getAuthToken: () => "tok_local",
    getOptions: () => ({ mode: "inbound_intake", consentConfirmed: false }),
    getUserMedia: async () => { micCalls += 1; return makeFakeStream(); },
    fetchFn: async () => { fetchCalls += 1; return { ok: true, json: async () => ({}) }; },
  });

  const res = await ctrl.start();
  assert.equal(res.started, false);
  assert.equal(res.reason, "consent_required");
  assert.equal(micCalls, 0);
  assert.equal(fetchCalls, 0);
});

test("SDK start failure stops mic tracks and revokes minted session immediately", async () => {
  const stream = makeFakeStream();
  const endedUrls = [];
  const ctrl = createBrowserVoiceController({
    getAuthToken: () => "tok_local",
    getOptions: () => ({ mode: "inbound_intake", consentConfirmed: true }),
    getUserMedia: async () => stream,
    fetchFn: async (url) => {
      if (url.endsWith("/end")) {
        endedUrls.push(url);
        return { ok: true, json: async () => ({ revoked: true }) };
      }
      return {
        ok: true,
        json: async () => ({
          session_id: "brw_fail_1",
          signed_url: "wss://api.elevenlabs.io/v1/convai/conversation?sig=x",
          dynamic_variables: {},
        }),
      };
    },
    loadSdk: async () => ({
      Conversation: {
        startSession: async () => {
          throw new Error("WebSocket failed");
        },
      },
    }),
  });

  const res = await ctrl.start();
  assert.equal(res.started, false);
  assert.equal(res.reason, "sdk_start_failed");
  assert.equal(ctrl.getState(), "error");
  assert.equal(stream.stoppedCount(), 1);
  assert.deepEqual(endedUrls, ["/voice/browser/sessions/brw_fail_1/end"]);
});

test("end during async SDK startup tears down late-resolved session and mic with zero orphans", async () => {
  const stream = makeFakeStream();
  let resolveStart;
  let endSessionCalled = 0;
  const endedUrls = [];

  const ctrl = createBrowserVoiceController({
    getAuthToken: () => "tok_local",
    getOptions: () => ({ mode: "inbound_intake", consentConfirmed: true }),
    getUserMedia: async () => stream,
    fetchFn: async (url) => {
      if (url.endsWith("/end")) {
        endedUrls.push(url);
        return { ok: true, json: async () => ({ revoked: true }) };
      }
      return {
        ok: true,
        json: async () => ({
          session_id: "brw_cancel_1",
          signed_url: "wss://api.elevenlabs.io/v1/convai/conversation?sig=c",
          dynamic_variables: {},
        }),
      };
    },
    loadSdk: async () => ({
      Conversation: {
        startSession: () => new Promise((resolve) => { resolveStart = resolve; }),
      },
    }),
  });

  const startPromise = ctrl.start();
  await new Promise((r) => setTimeout(r, 10));
  // Operator clicks End call WHILE Conversation.startSession() is still awaiting!
  await ctrl.end();
  assert.equal(ctrl.getState(), "ended");
  assert.equal(stream.stoppedCount(), 1);

  // Now the late SDK promise resolves — it MUST immediately call endSession() and stay ended!
  resolveStart({ endSession: async () => { endSessionCalled += 1; } });
  const startRes = await startPromise;
  assert.equal(startRes.started, false);
  assert.equal(startRes.reason, "cancelled_during_startup");
  assert.equal(endSessionCalled, 1);
  assert.equal(ctrl.getState(), "ended");
  assert.deepEqual(endedUrls, ["/voice/browser/sessions/brw_cancel_1/end"]);
});
