// Sticky Shift / Ctrl for the phone keyboard (pure functions, unit-tested in tests/js).
const SHIFTED = { "1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
  "-": "_", "=": "+", "[": "{", "]": "}", "\\": "|", ";": ":", "'": "\"", ",": "<", ".": ">", "/": "?", "`": "~" };

function ctrlChar(ch) {
  if (/^[a-zA-Z]$/.test(ch)) return String.fromCharCode(ch.toUpperCase().charCodeAt(0) & 0x1f);
  const special = { " ": "\x00", "@": "\x00", "[": "\x1b", "\\": "\x1c", "]": "\x1d", "^": "\x1e", "_": "\x1f", "?": "\x7f" };
  return special[ch] ?? ch;
}

/**
 * Applies the armed modifiers to ONE typed character. Multi-character input (paste, escape
 * sequences, IME composition) is passed through untouched and does not consume the modifiers.
 * @returns {{data: string, used: boolean}} `used` = the one-shot modifiers should be released.
 */
export function applyModifiers(data, mods) {
  if (!(mods.ctrl || mods.shift) || [...data].length !== 1) return { data, used: false };
  if (mods.ctrl) return { data: ctrlChar(data), used: true };       // Ctrl wins over Shift
  if (/^[a-z]$/.test(data)) return { data: data.toUpperCase(), used: true };
  return { data: SHIFTED[data] ?? data, used: true };
}

/** Splits big pastes so every websocket message stays well under the server's limits. */
export function chunk(text, size = 3000) {
  const out = [];
  for (let i = 0; i < text.length; i += size) out.push(text.slice(i, i + size));
  return out;
}
