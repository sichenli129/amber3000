// =============================================================================
// NULL/SECTOR — theme.js (loaded 1st of 5)
// Bootstrap for the chat UI scripts: the shared window.Amber namespace, the
// core DOM references + tiny helpers every later file uses, and the shard
// theme system. Split out of the old monolithic chat.js (2026-07 cleanup) —
// load order + who-provides-what are documented at the top of chat_main.js.
// =============================================================================
window.Amber = window.Amber || {};
console.log('[Amber theme.js] loaded ✓');

// Core chat DOM references (shared by chat_stream / task_mode / chat_main).
const input    = document.getElementById('input');
const send     = document.getElementById('send');
const messages = document.getElementById('messages');

// Active agent identity — read from <body> data attributes EACH time we need
// them (not cached as const) because shard switching mutates these without a
// page reload.
function getAgentName()        { return document.body.dataset.agentName  || 'shard'; }
function getAgentKanji()       { return document.body.dataset.agentKanji || '?';     }
function getActiveShard()      { return document.body.dataset.activeShard || 'Ivy'; }

// -----------------------------------------------------------------------------
// Helpers
// -----------------------------------------------------------------------------
const nowTime = () => new Date().toTimeString().slice(0, 8);
const escapeHTML = (s) => s.replace(/[&<>"']/g, c => (
  {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]
));
// Escape then preserve newlines as <br> so Ivy's line breaks render correctly
const renderText = (s) => escapeHTML(s).replace(/\n/g, '<br>');

// -----------------------------------------------------------------------------
// Theme system — write a shard's color palette into the :root CSS variables.
// -----------------------------------------------------------------------------
// Pairs with the :root { --bg-deep: ...; --acid: ...; ... } block in style.css.
// Wire-up: called by the contact-card click handler (chat_main.js), once we POST
// to /api/switch-shard and the backend returns the new shard's theme.
//
// Usage:
//   applyShardTheme({
//     "--bg-deep":   "#FAF6EE",
//     "--acid":      "#C9A04E",
//     ...
//   });
//
// Behavior:
//   - Any key starting with "--" is written to document.documentElement.style.
//   - Non-"--" keys are ignored (lets theme.json carry meta like "name").
//   - Missing keys are LEFT ALONE — so a partial theme override is safe.
//     The values that don't appear in the theme keep whatever the previous
//     theme (or the default :root in CSS) had set them to.
// -----------------------------------------------------------------------------
function applyShardTheme(theme) {
  if (!theme || typeof theme !== 'object') return;
  const root = document.documentElement;
  let count = 0;
  for (const [key, value] of Object.entries(theme)) {
    if (typeof key === 'string' && key.startsWith('--') && typeof value === 'string') {
      root.style.setProperty(key, value);
      count++;
    }
  }
  console.log(`[theme] applied ${count} variables`, theme.name ? `(${theme.name})` : '');
}

Amber.applyShardTheme = applyShardTheme;
