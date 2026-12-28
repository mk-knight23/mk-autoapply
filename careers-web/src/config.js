// Build-time configuration for the public site (no secrets).
// The support mailbox is verified deliverable as of 2026-12-28 (smtp.google.com RCPT 250 OK);
// override with VITE_SUPPORT_EMAIL at build time if the address changes.
export const SUPPORT_EMAIL = (import.meta.env.VITE_SUPPORT_EMAIL || 'musharraf@mkazi.live').trim()
export const SITE_URL = (import.meta.env.VITE_SITE_URL || 'https://mk-careers.vercel.app').replace(/\/$/, '')
export const MAX_RESUME_BYTES = 5 * 1024 * 1024
export const INLINE_UPLOAD_LIMIT = 2.5 * 1024 * 1024
