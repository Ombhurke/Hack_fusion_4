/**
 * LokSuno Voice browser controller using the official @elevenlabs/client SDK.
 *
 * Security invariants:
 * - Requests microphone permission ONLY after explicit user interaction and consent.
 * - Explicitly sets WebSocket transport (`connectionType: "websocket"`) for signed URLs.
 * - Handles end/disconnect cleanly even DURING async SDK startup (zero orphan mic or session).
 * - Binds conversationId to the server on connect so signed callbacks correlate even with zero tool calls.
 * - Never displays, logs, or stores signedUrl or secret capabilities in browser storage.
 * - Never fabricates a terminal provider outcome; the signed ElevenLabs callback remains authoritative.
 */

export const ELEVENLABS_CLIENT_ESM_URL =
  "https://cdn.jsdelivr.net/npm/@elevenlabs/client@1.45.0/+esm";

const ALLOWED_STATES = new Set([
  "idle",
  "connecting",
  "listening",
  "speaking",
  "ending",
  "ended",
  "error",
]);

function stopStream(stream) {
  if (!stream || typeof stream.getTracks !== "function") return;
  for (const track of stream.getTracks()) {
    try {
      track.stop();
    } catch (_) {
      // Best-effort hardware release.
    }
  }
}

export function createBrowserVoiceController({
  getAuthToken,
  getOptions,
  onState,
  fetchFn = (...args) => fetch(...args),
  getUserMedia = (constraints) => navigator.mediaDevices.getUserMedia(constraints),
  loadSdk = () => import(ELEVENLABS_CLIENT_ESM_URL),
  onAfterChange = () => {},
} = {}) {
  let state = "idle";
  let conversation = null;
  let micStream = null;
  let sessionId = null;
  let starting = false;
  let ending = false;
  let cancelled = false;
  let notifiedEnd = false;
  let conversationId = null;
  let generation = 0;

  function emit(next, detail = "") {
    state = ALLOWED_STATES.has(next) ? next : "error";
    if (typeof onState === "function") {
      onState({
        state,
        detail,
        active: state === "connecting" || state === "listening" || state === "speaking",
        busy: starting || ending,
        conversationId,
      });
    }
  }

  async function notifyServerEnd(id, { keepalive = false } = {}) {
    if (!id || notifiedEnd) return;
    notifiedEnd = true;
    const token = typeof getAuthToken === "function" ? getAuthToken() : "";
    try {
      await fetchFn(`/voice/browser/sessions/${encodeURIComponent(id)}/end`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        keepalive,
      });
    } catch (_) {
      // Server TTL also revokes capability if tab dies abruptly.
    }
  }

  async function bindServerConversation(id, cid) {
    if (!id || !cid) return;
    const token = typeof getAuthToken === "function" ? getAuthToken() : "";
    try {
      await fetchFn(`/voice/browser/sessions/${encodeURIComponent(id)}/bind`, {
        method: "POST",
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ conversation_id: cid }),
      });
    } catch (_) {
      // Tool calls also bind conversation_id atomically when invoked.
    }
  }

  async function cleanup({ nextState = "ended", detail = "", keepalive = false } = {}) {
    if (ending) return;
    ending = true;
    cancelled = true;
    const activeConv = conversation;
    const activeStream = micStream;
    const activeSessionId = sessionId;
    conversation = null;
    micStream = null;
    sessionId = null;
    conversationId = null;

    emit("ending", "Releasing microphone and closing session.");
    stopStream(activeStream);

    if (activeConv && typeof activeConv.endSession === "function") {
      try {
        await activeConv.endSession();
      } catch (_) {
        // Continue revoking server capability even if socket already closed.
      }
    }

    await notifyServerEnd(activeSessionId, { keepalive });
    ending = false;
    starting = false;
    emit(nextState, detail);
    try {
      onAfterChange();
    } catch (_) {}
  }

  async function start() {
    if (
      starting ||
      ending ||
      conversation !== null ||
      state === "connecting" ||
      state === "listening" ||
      state === "speaking"
    ) {
      return { started: false, reason: "already_active" };
    }
    const opts = typeof getOptions === "function" ? getOptions() : {};
    if (opts.consentConfirmed !== true) {
      emit("error", "Check the fresh consent box before starting a browser voice call.");
      return { started: false, reason: "consent_required" };
    }
    const token = typeof getAuthToken === "function" ? getAuthToken() : "";
    if (!token) {
      emit("error", "Open the console from the launcher first.");
      return { started: false, reason: "unauthorized" };
    }

    const myGen = ++generation;
    starting = true;
    cancelled = false;
    notifiedEnd = false;
    conversationId = null;
    emit("connecting", "Requesting microphone permission...");

    // Step 1: Request microphone permission BEFORE calling backend so denial never consumes budget.
    let stream;
    try {
      stream = await getUserMedia({ audio: true });
    } catch (_) {
      if (myGen === generation && !cancelled) {
        starting = false;
        emit("error", "Microphone permission denied or unavailable. No call session was started.");
      }
      return { started: false, reason: "mic_denied" };
    }
    if (cancelled || myGen !== generation) {
      stopStream(stream);
      starting = false;
      return { started: false, reason: "cancelled_during_startup" };
    }
    micStream = stream;

    // Step 2: Request short-lived server-authorized signed URL & complete dynamicVariables.
    let signedUrl = null;
    let dynamicVariables = null;
    try {
      emit("connecting", "Authorizing short-lived browser session...");
      const resp = await fetchFn("/voice/browser/sessions", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          mode: opts.mode || "inbound_intake",
          consent_confirmed: true,
          objective_id: opts.objectiveId || null,
          authorized_phone: opts.authorizedPhone || null,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || "Could not start browser voice session.");
      }
      if (typeof data.signed_url !== "string" || !data.signed_url.startsWith("wss://")) {
        throw new Error("Server returned an invalid session URL.");
      }
      sessionId = data.session_id || null;
      signedUrl = data.signed_url;
      dynamicVariables = data.dynamic_variables || {};
    } catch (err) {
      stopStream(micStream);
      micStream = null;
      starting = false;
      if (!cancelled && myGen === generation) {
        emit("error", err && err.message ? err.message : "Could not authorize browser session.");
      }
      return { started: false, reason: "session_mint_failed" };
    }

    if (cancelled || myGen !== generation) {
      const orphanedSid = sessionId;
      sessionId = null;
      signedUrl = null;
      dynamicVariables = null;
      stopStream(micStream);
      micStream = null;
      starting = false;
      await notifyServerEnd(orphanedSid);
      return { started: false, reason: "cancelled_during_startup" };
    }

    // Step 3: Load official @elevenlabs/client SDK and explicitly use WebSocket transport.
    const activeSid = sessionId;
    try {
      const sdk = await loadSdk();
      if (cancelled || myGen !== generation) {
        signedUrl = null;
        dynamicVariables = null;
        stopStream(micStream);
        micStream = null;
        sessionId = null;
        starting = false;
        await notifyServerEnd(activeSid);
        return { started: false, reason: "cancelled_during_startup" };
      }
      const Conversation = sdk && sdk.Conversation;
      if (!Conversation || typeof Conversation.startSession !== "function") {
        throw new Error("ElevenLabs browser SDK failed to load.");
      }
      const conv = await Conversation.startSession({
        signedUrl,
        connectionType: "websocket",
        dynamicVariables,
        onConnect: (info) => {
          if (cancelled || myGen !== generation) return;
          if (info && typeof info.conversationId === "string") {
            conversationId = info.conversationId;
            void bindServerConversation(activeSid, conversationId);
          }
          emit("listening", "Connected. Speak when ready.");
        },
        onDisconnect: () => {
          if (myGen === generation && (conversation !== null || sessionId !== null || starting)) {
            void cleanup({
              nextState: "ended",
              detail: "Call disconnected. Signed provider callback will record the final outcome.",
            });
          }
        },
        onStatusChange: (statusObj) => {
          if (cancelled || myGen !== generation) return;
          const st = typeof statusObj === "string" ? statusObj : statusObj && statusObj.status;
          if (st === "connecting") emit("connecting", "Connecting audio...");
          else if (st === "connected" && state === "connecting") emit("listening", "Connected. Listening...");
          else if (st === "disconnected" && (conversation !== null || sessionId !== null)) {
            void cleanup({
              nextState: "ended",
              detail: "Call ended. Signed provider callback will record the final outcome.",
            });
          }
        },
        onModeChange: (modeObj) => {
          if (cancelled || myGen !== generation) return;
          const m = typeof modeObj === "string" ? modeObj : modeObj && modeObj.mode;
          if (m === "speaking") emit("speaking", "Assistant is speaking.");
          else if (m === "listening") emit("listening", "Listening...");
        },
        onError: () => {
          if (myGen === generation) {
            void cleanup({
              nextState: "error",
              detail: "Voice connection error occurred. Microphone released and session revoked.",
            });
          }
        },
      });
      signedUrl = null;
      dynamicVariables = null;

      // If operator ended/cancelled while startSession() was still resolving, tear down immediately!
      if (cancelled || myGen !== generation) {
        stopStream(micStream);
        micStream = null;
        sessionId = null;
        starting = false;
        if (conv && typeof conv.endSession === "function") {
          try {
            await conv.endSession();
          } catch (_) {}
        }
        await notifyServerEnd(activeSid);
        return { started: false, reason: "cancelled_during_startup" };
      }

      conversation = conv;
      starting = false;
      if (state === "connecting") {
        emit("listening", "Connected. Listening...");
      }
      try {
        onAfterChange();
      } catch (_) {}
      return { started: true, sessionId };
    } catch (err) {
      signedUrl = null;
      dynamicVariables = null;
      await cleanup({
        nextState: "error",
        detail: err && err.message ? err.message : "Could not connect browser voice call.",
      });
      return { started: false, reason: "sdk_start_failed" };
    }
  }

  async function end({ keepalive = false } = {}) {
    if (!starting && conversation === null && micStream === null && sessionId === null) {
      return { ended: false };
    }
    cancelled = true;
    await cleanup({
      nextState: "ended",
      detail: "Call ended by operator. Signed provider callback will record the final outcome.",
      keepalive,
    });
    return { ended: true };
  }

  return {
    start,
    end,
    getState: () => state,
    isActive: () => conversation !== null || starting,
  };
}
