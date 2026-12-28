// Transactional registration confirmation email.
// Provider: Resend (https://resend.com) when RESEND_API_KEY + EMAIL_FROM are configured.
// If they are not configured the email is recorded as "pending" — the registration itself
// still succeeds (the confirmation screen is the primary confirmation) and the operator
// sees the pending state in the inbox. No résumé is ever attached.

const SUPPORT_EMAIL_DEFAULT = 'musharraf@mkazi.live'

export function supportEmail(env = process.env) {
  return (env.CAREERS_SUPPORT_EMAIL || env.VITE_SUPPORT_EMAIL || SUPPORT_EMAIL_DEFAULT).trim()
}

export function confirmationEmail(record, env = process.env) {
  const firstName = String(record.full_name || '').trim().split(/\s+/)[0] || 'there'
  const support = supportEmail(env)
  const site = (env.CAREERS_SITE_URL || 'https://mk-careers.vercel.app').replace(/\/$/, '')
  const subject = `We received your registration (${record.reference}) — Careers by Musharraf`
  const text = [
    `Hi ${firstName},`,
    '',
    'Thank you for registering with Careers by Musharraf. We have received your details and your résumé.',
    '',
    `Your registration reference: ${record.reference}`,
    '',
    'What happens next:',
    '1. Musharraf reviews your registration personally — usually within two working days.',
    '2. If a pilot place is available and your profile is a fit, you will get an email to book a short call.',
    '3. We may ask for a little more information (roles, salary range, notice period) before we start.',
    '4. Applications are only submitted after you approve them separately. Registration does not guarantee employment.',
    '',
    `Questions? Reply to this email or write to ${support}.`,
    `Privacy notice: ${site}/privacy`,
    '',
    'Careers by Musharraf',
  ].join('\n')
  const html = `<div style="font-family:-apple-system,Segoe UI,system-ui,sans-serif;color:#20201E;line-height:1.6;max-width:560px">
  <p>Hi ${escapeHtml(firstName)},</p>
  <p>Thank you for registering with <b>Careers by Musharraf</b>. We have received your details and your résumé.</p>
  <p style="font-size:15px">Your registration reference: <b style="font-family:ui-monospace,monospace">${escapeHtml(record.reference)}</b></p>
  <p><b>What happens next</b></p>
  <ol>
    <li>Musharraf reviews your registration personally — usually within two working days.</li>
    <li>If a pilot place is available and your profile is a fit, you will get an email to book a short call.</li>
    <li>We may ask for a little more information (roles, salary range, notice period) before we start.</li>
    <li>Applications are only submitted after you approve them separately. Registration does not guarantee employment.</li>
  </ol>
  <p>Questions? Reply to this email or write to <a href="mailto:${escapeHtml(support)}">${escapeHtml(support)}</a>.<br>
  <a href="${escapeHtml(site)}/privacy">Privacy notice</a></p>
  <p>Careers by Musharraf</p>
</div>`
  return { subject, text, html, to: record.email, from: env.EMAIL_FROM || '', replyTo: support }
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
}

/**
 * Send the confirmation email for a freshly stored record.
 * Returns { status: 'sent'|'pending'|'failed', provider, id?, reason? } — never throws.
 */
export async function sendConfirmationEmail(record, env = process.env, fetchImpl = fetch) {
  const apiKey = (env.RESEND_API_KEY || '').trim()
  const from = (env.EMAIL_FROM || '').trim()
  if (!apiKey || !from) {
    return { status: 'pending', provider: 'resend', reason: 'email_not_configured' }
  }
  const msg = confirmationEmail(record, env)
  try {
    const res = await fetchImpl('https://api.resend.com/emails', {
      method: 'POST',
      headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ from, to: [msg.to], reply_to: msg.replyTo, subject: msg.subject, text: msg.text, html: msg.html }),
    })
    let body = null
    try {
      body = await res.json()
    } catch {
      body = null
    }
    if (!res.ok || !body?.id) {
      return { status: 'failed', provider: 'resend', reason: body?.message || `http_${res.status}` }
    }
    return { status: 'sent', provider: 'resend', id: String(body.id) }
  } catch (error) {
    return { status: 'failed', provider: 'resend', reason: String(error?.name || 'network_error') }
  }
}
