// Backups (checks pinged by borgmatic & co.): how their times and states are shown
import { language, t } from './i18n.svelte.js';

/** green, yellow or red for each state (see backend/checks.py) */
export const COLOR = { ok: 'ok', running: 'warn', new: 'idle', late: 'bad', failed: 'bad' };

/** 75 → "1 min 15 s", 3700 → "1 h 1 min" */
export function duration(s) {
  if (s == null) return '';
  s = Math.round(s);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 && s < 600 ? ` ${s % 60} s` : ''}`;
  if (s < 86400) return `${Math.floor(s / 3600)} h${Math.floor((s % 3600) / 60) ? ` ${Math.floor((s % 3600) / 60)} min` : ''}`;
  return `${Math.floor(s / 86400)} g${Math.floor((s % 86400) / 3600) ? ` ${Math.floor((s % 86400) / 3600)} h` : ''}`;
}

/** unix time → "5 min fa" / "ieri 03:12" / "12 nov 03:12" */
export function when(ts) {
  if (ts == null) return t('backup.never');
  const d = new Date(ts * 1000), now = new Date();
  const ago = (now - d) / 1000;
  if (ago < 60) return t('backup.just_now');
  if (ago < 6 * 3600) return t('date.ago', { v: duration(ago - (ago % 60)) });
  const time = d.toLocaleTimeString(language.locale, { hour: '2-digit', minute: '2-digit' });
  const day = new Date(now); day.setHours(0, 0, 0, 0);
  if (d >= day) return t('backup.today_at', { time });
  if (d >= day - 86400000) return t('backup.yesterday_at', { time });
  return `${d.toLocaleDateString(language.locale, { day: 'numeric', month: 'short' })} ${time}`;
}

/** "ogni 24 h, tolleranza 2 h" */
export const schedule = (c) => t('backup.schedule', { period: duration(c.period), grace: duration(c.grace) });

/** bytes → "12 KB" */
export const size = (n) => (n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);
