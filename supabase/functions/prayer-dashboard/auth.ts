// Checks that `initData` was signed by Telegram for our bot.
// https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app

const enc = new TextEncoder();
const MAX_AGE_S = 24 * 60 * 60;

async function hmac(key: Uint8Array, text: string): Promise<Uint8Array> {
  const k = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, enc.encode(text)));
}

/** The Telegram user id, or null if the signature is wrong or too old. */
export async function telegramUser(initData: string, botToken: string, nowS = Date.now() / 1000): Promise<number | null> {
  const fields = new URLSearchParams(initData);
  const given = fields.get("hash") ?? "";
  fields.delete("hash");
  const text = [...fields].map(([k, v]) => `${k}=${v}`).sort().join("\n");
  const sum = await hmac(await hmac(enc.encode("WebAppData"), botToken), text);
  const expected = Array.from(sum, (b) => b.toString(16).padStart(2, "0")).join("");

  // Compare every character, so the time taken says nothing about the hash.
  let diff = given.length ^ expected.length;
  for (let i = 0; i < expected.length; i++) diff |= expected.charCodeAt(i) ^ given.charCodeAt(i);
  if (diff !== 0) return null;

  const age = nowS - Number(fields.get("auth_date"));
  if (!(age < MAX_AGE_S)) return null;
  try {
    const id = JSON.parse(fields.get("user") ?? "").id;
    return Number.isSafeInteger(id) ? id : null;
  } catch {
    return null;
  }
}
