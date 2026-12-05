/** Sparrow Connect's secure (https) address, and moving there signed in.
 *
 * Opened at the server's own address (an IP and port), Sparrow offers its
 * secure address once Connect has one: it works from anywhere, and Chrome
 * casts to a TV only from an https page. Moving there spends a one-time
 * sign-in code (as a phone's QR code does), so nobody signs in again. */
import { post } from "./api";

let address: string | null = null;

/** Set from the sign-in state (auth/status). */
export function setSecureAddress(value?: string | null) {
  address = value || null;
}

/** The secure address, when this page isn't already on it. */
export function secureElsewhere(): string | null {
  if (!address) return null;
  try {
    return new URL(address).origin === window.location.origin ? null : address;
  } catch {
    return null;
  }
}

/** Open `path` at the secure address, signed in there. The code rides in
 * the part of the address browsers never send to servers. */
export async function openSecurely(path: string) {
  const target = secureElsewhere();
  if (!target) return;
  const page = new URL(path, target).href;
  try {
    const { code } = await post<{ code: string }>("/auth/device-link");
    window.location.assign(`${page}#signin=${encodeURIComponent(code)}`);
  } catch {
    // Without a code it still opens, at the sign-in.
    window.location.assign(page);
  }
}
