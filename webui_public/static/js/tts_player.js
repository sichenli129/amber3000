// =============================================================================
// NULL/SECTOR — tts_player.js (loaded 2nd of 5)
// Streaming TTS: sentence-boundary detection + the 3-slot parallel request
// queue with strictly ordered playback. Split out of chat.js (2026-07 cleanup).
//
// createTTSSession() returns a fresh per-reply session (the state used to be
// local variables inside sendMessage — one reply, one session):
//   session.feed(token)  → accumulate a streamed token; complete sentences are
//                          sent to /api/tts immediately
//   session.flush()      → force-flush any trailing text without punctuation
//   session.suppress()   → server flagged no_tts (e.g. PLAZA read) → stay silent
// =============================================================================

function createTTSSession() {
  const TTS_SPLIT        = /([。！？!?…]+|\.{3,})/;
  const TTS_MAX_PARALLEL = 3;       // stay under ElevenLabs' 5 concurrent limit
  let ttsBuf             = '';
  let ttsSlots           = [];      // ttsSlots[i] = Audio object or null (not yet ready)
  let ttsNextSend        = 0;       // index of next sentence to send
  let ttsNextPlay        = 0;       // index of next sentence to play
  let ttsPlaying         = false;
  let ttsActiveRequests  = 0;       // currently in-flight fetch count
  let ttsQueue           = [];      // pending {sentence, slot} waiting for a free slot
  let ttsSuppressed      = false;   // server said no_tts (e.g. PLAZA feed dump) → stay silent

  function tryPlaySlots() {
    if (ttsPlaying) return;
    if (ttsNextPlay >= ttsSlots.length) return;
    const audio = ttsSlots[ttsNextPlay];
    if (!audio) return;           // not ready yet — wait
    if (audio === 'skip') { ttsNextPlay++; tryPlaySlots(); return; }
    ttsPlaying = true;
    ttsNextPlay++;
    audio.onended = () => {
      ttsPlaying = false;
      URL.revokeObjectURL(audio.src);
      tryPlaySlots();
    };
    audio.play().catch(() => { ttsPlaying = false; tryPlaySlots(); });
  }

  function _fireTTSRequest(clean, slot) {
    ttsActiveRequests++;
    fetch('/api/tts', {
      method:  'POST',
      headers: {'Content-Type': 'application/json'},
      body:    JSON.stringify({text: clean})
    })
    .then(r => r.ok ? r.blob() : null)
    .then(blob => {
      if (!blob) { ttsSlots[slot] = 'skip'; tryPlaySlots(); }
      else {
        const url   = URL.createObjectURL(blob);
        const audio = new Audio(url);
        ttsSlots[slot] = audio;
        tryPlaySlots();
      }
    })
    .catch(() => { ttsSlots[slot] = 'skip'; tryPlaySlots(); })
    .finally(() => {
      ttsActiveRequests--;
      if (ttsQueue.length > 0) {
        const next = ttsQueue.shift();
        _fireTTSRequest(next.clean, next.slot);
      }
    });
  }

  function sendToTTS(sentence) {
    if (ttsSuppressed) return;      // this reply is flagged no_tts (e.g. PLAZA read)
    const clean = sentence.replace(/\[EMOTION:\w+\]/gi, '').trim();
    if (!clean) return;
    const slot = ttsNextSend++;
    ttsSlots.push(null);          // reserve slot in order
    if (ttsActiveRequests < TTS_MAX_PARALLEL) {
      _fireTTSRequest(clean, slot);
    } else {
      ttsQueue.push({clean, slot}); // hold until a request finishes
    }
  }

  function flushTTSBuf(force = false) {
    const parts = ttsBuf.split(TTS_SPLIT);
    let rebuilt = '';
    for (let i = 0; i < parts.length; i++) {
      rebuilt += parts[i];
      if (i % 2 === 1 && rebuilt.trim()) {
        sendToTTS(rebuilt);
        rebuilt = '';
      }
    }
    ttsBuf = force ? (rebuilt.trim() ? (sendToTTS(rebuilt), '') : '') : rebuilt;
  }

  return {
    feed(token) { ttsBuf += token; flushTTSBuf(); },
    flush()     { flushTTSBuf(true); },
    suppress()  { ttsSuppressed = true; },
  };
}

// One-shot speech (farewells etc.) — no session, no ordering, fire and forget.
function speakOnce(text) {
  const clean = (text || '').replace(/\[EMOTION:\w+\]/gi, '').trim();
  if (!clean) return;
  fetch('/api/tts', {
    method:  'POST',
    headers: {'Content-Type': 'application/json'},
    body:    JSON.stringify({text: clean}),
  })
  .then(r => r.ok ? r.blob() : null)
  .then(blob => { if (blob) new Audio(URL.createObjectURL(blob)).play().catch(() => {}); })
  .catch(() => {});
}

Amber.createTTSSession = createTTSSession;
Amber.speakOnce        = speakOnce;
