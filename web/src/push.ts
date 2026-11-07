/**
 * @fileoverview Service worker registration and Web Push subscription.
 */

type Authed = <T>(path: string, options?: {method?: string; body?: unknown}) => Promise<T>;

/** Whether this browser can receive Web Push at all. */
export function pushSupported(): boolean {
  return typeof window !== 'undefined' && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

/** Registers `/sw.js`; failures are ignored (the app works without it). */
export function registerServiceWorker(): void {
  if (!('serviceWorker' in navigator) || import.meta.env.DEV) return;
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => undefined);
  });
}

/** Decodes a base64url VAPID key into the bytes `subscribe` expects. */
export function decodeKey(key: string): Uint8Array<ArrayBuffer> {
  const padded = (key + '='.repeat((4 - (key.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** The current browser's push subscription, if any. */
export async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

/**
 * Asks for permission, subscribes this browser and registers it with the
 * server.
 *
 * @throws Error with a user-facing message when permission is denied.
 */
export async function enablePush(authed: Authed): Promise<void> {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('浏览器未允许通知，请在网站设置里打开');
  const reg = (await navigator.serviceWorker.getRegistration()) ?? (await navigator.serviceWorker.register('/sw.js'));
  await navigator.serviceWorker.ready;
  const {key} = await authed<{key: string}>('/api/push/key');
  const sub =
    (await reg.pushManager.getSubscription()) ??
    (await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: decodeKey(key)}));
  await authed('/api/push/subscribe', {body: sub.toJSON()});
}

/** Unsubscribes this browser locally and on the server. */
export async function disablePush(authed: Authed): Promise<void> {
  const sub = await currentSubscription();
  if (!sub) return;
  await authed('/api/push/unsubscribe', {body: {endpoint: sub.endpoint}});
  await sub.unsubscribe();
}
