/**
 * @fileoverview Copying text, including on plain-HTTP deployments where the
 * async Clipboard API does not exist (it needs a secure context).
 */

/**
 * Copies `text` to the clipboard.
 * @param text What to copy.
 * @return Whether the copy succeeded.
 */
export async function copyText(text: string): Promise<boolean> {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through: permission denied or document not focused.
    }
  }
  return legacyCopy(text);
}

/** Copies through a hidden textarea and `execCommand('copy')`. */
function legacyCopy(text: string): boolean {
  const active = document.activeElement as HTMLElement | null;
  // Inside a modal dialog, focus may not leave it, so keep the field there.
  const host = active?.closest('dialog,[role="dialog"]') ?? document.body;
  const field = document.createElement('textarea');
  field.value = text;
  field.setAttribute('readonly', '');
  field.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
  host.appendChild(field);
  field.focus();
  field.select();
  field.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  field.remove();
  active?.focus?.();
  return ok;
}
