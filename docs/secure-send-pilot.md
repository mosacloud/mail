# Secure Send — pilot plan

Branch: `feat/secure-send` (from `upstream/main` @ 42ff23d6)
Goal: the MVP of *Veiligheid Zonder Omwegen* inside Messages. Before a message leaves, an AI model detects sensitive content and offers a one-click secure route, with the smallest possible patch on upstream.

## 1. What the pilot does

1. The user presses **Send**. If the message has **external** recipients, an AI model checks the subject, body and attachments for sensitive data. Deterministic rules back it up for identifiers an LLM can't verify (BSN 11-proef, IBAN).
2. If something is found, one modal appears:
   > *This message looks like it contains medical information and a BSN, and goes to 1 address outside your organisation (huisarts@praktijk.nl). You have not emailed this address before.*
   > **[Send securely]** · [Send unprotected] · [Back to editing]
3. **Send securely** works like this:
   - Internal recipients (same Messages instance) get the message as usual.
   - Each external recipient gets a notification email with a **generic subject** ("Beveiligd bericht van …") and a personal link instead of the content.
4. The link opens **`https://<mail host>/secure/<token>`**. The recipient signs in with a **mosa recipient account in Zitadel**, using a passkey or an SMS code. They can create that account ahead of time or on first use. Then they read the message and download the attachments in a minimal portal. Links expire after N days (default 30). The content is served from the instance and never travels over SMTP to the external mailbox.
5. **Send securely** is also an option in the existing send dropdown (next to "Send and archive"), so users can choose it without being prompted.

## 2. Decisions taken

| Topic | Decision |
|---|---|
| La Suite encryption | **Not used**, even as a fork (reasoning below) |
| Detection | **AI-first.** The pilot runs on the **HostYourAI-hosted** model. The code only knows an OpenAI-compatible endpoint, so moving to a local model later is a config change |
| Recipient second factor | **Zitadel** (mosa's IdP, `id.mosacloud.eu`): recipient accounts with passkey or SMS. Anyone can set one up ahead of time |
| SMS | **Dutch/EU provider only** (CM.com or Spryng) through Zitadel's HTTP SMS provider. No Twilio |
| Portal URL | `<mail host>/secure/…` (one ingress rule) |
| Notification subject | Generic |
| Upstream | After the pilot. Meanwhile the fork's `main` stays in sync with upstream, so the patch has to stay small |

### Why not La Suite encryption, even as a fork

`suitenumerique/encryption` only encrypts for people with an account at the same IdP who completed onboarding (24-word recovery kit). It has no guest recipients, no releases and no API versioning. We *could* fork it and add a guest operation, but it wouldn't make this pilot safer:

- **Our server writes the notification email, so it knows any link secret.**
- **Messages keeps a plaintext Sent copy** (upstream's instance-trust model, messages#401).

A fork only earns its place when the recipient holds a key the server never sees, e.g. keys unlocked by the recipient's passkey (WebAuthn PRF). That only matters once the Sent copy is protected too, so it's out of scope. The portal reads content through one function (`load_share_content`), so the door stays open.

## 3. Recipient authentication with Zitadel

### Why not a code sent to the same mailbox

A link plus a code to the same address only proves "whoever controls this mailbox right now". It covers forwarding, and with expiry, revoke and the open log it covers "misaddressed and never opened". It does **not** cover:
- **the wrong address**, the #1 cause (CBS: about 1/3 of breaches);
- **a compromised recipient mailbox.**

That takes a factor tied to the intended person. Zitadel gives us that without us building any authentication.

### Design

- **Recipients organisation in Zitadel.** One instance-wide org, "Secure recipients", with self-registration on.
  - Login policy: passkey (passwordless) or password + OTP (SMS, authenticator app); **force MFA**.
  - A passkey is bound to `id.mosacloud.eu`, so **one recipient account works for every mosa sender**, whatever the mail host.
- **Ahead of time.** Anyone (a GP, a ketenpartner) can register and enrol a passkey whenever they like. Organisations can share the sign-up link with their regular partners.
- **Portal login.** A separate OIDC client, `secure-portal`, does an authorization-code + PKCE flow with `login_hint=<recipient email>`.
  - The portal checks the ID token for `email_verified` and `email == share.recipient_email`. A second factor is guaranteed by the org's force-MFA policy; `amr` is checked too once its values are confirmed (Phase 0).
  - No Django user is created and the Messages session is not touched. It uses only the existing `PyJWT` (JWKS) and `requests`.
- **Isolation.** Recipient accounts can't use mosa apps: the `secure-portal` project is the only one granted to that org, and the other apps check project roles.
- **Closing the wrong-address gap (Phase 3).** For a recipient without an account, the modal offers an optional **mobile number**. `secure_send` then pre-creates the Zitadel user through the API, with that phone (marked verified, because the sender vouches for it) and an **OTP-SMS** factor. The first login has to pass an SMS to the number the *sender* knows, so a typo'd email address gets nothing.
- **"Verified" badge.** The scan looks up recipients in the org through Zitadel's user API (service account, cached). The modal shows *verified* for addresses that have an account and *new / not verified* otherwise.
- **SMS.** Zitadel's **HTTP SMS provider** (`POST /admin/v1/sms/http`) posts to a small adapter (about 50 lines, in mosa infra, not in Messages). The adapter calls **CM.com or Spryng**. Their payload is signed with the provider's `signingKey`, which the adapter verifies.

Messages contains no codes, passkeys, SMS or rate limiting for recipient authentication. Zitadel owns all of it.

## 4. Architecture: one new app, a handful of small core hunks

Everything lives in a **new Django app** `src/backend/secure_send/` and a **new frontend feature folder** `src/frontend/src/features/secure-send/`. New files never conflict on rebase. The app has its **own migrations** and its **own AI client**.

No core model changes. Per-domain policy goes in the existing `MailDomain.custom_settings` JSON:

```json
"SECURE_SEND": { "mode": "suggest", "keywords": ["cliëntnummer"], "expiry_days": 30 }
```

`mode`: `off` | `observe` (scan + log, no UI — baseline) | `suggest` | `enforce` (later).

### Core touch points (the whole fork patch)

| # | File | Change | ~Lines |
|---|------|--------|--------|
| 1 | `src/backend/messages/settings.py` (~1474) | `FEATURE_SECURE_SEND`, `SECURE_SEND_AI_*`, `SECURE_SEND_OIDC_*`, `SECURE_SEND_ZITADEL_*`; when enabled, append `"secure_send"` to `INSTALLED_APPS` (same pattern as `django_prometheus`, ~1630) | 20 |
| 2 | `src/backend/messages/urls.py` | include `secure_send.urls` (API + `/secure/`) when enabled | 3 |
| 3 | `src/backend/core/api/viewsets/config.py:65` | `ConfigEntry("FEATURE_SECURE_SEND")` + `make api-update` | 3 |
| 4 | `src/backend/core/api/serializers.py:3343` + `viewsets/send.py:160` | optional `secure: bool`; after `prepare_outbound_message`, `secure_send.mark(message)` (same transaction) | 6 |
| 5 | `src/backend/core/mda/outbound.py:814` | `if secure_send.is_marked(message): statuses = secure_send.deliver(external_recipients, message)` else existing `send_outbound_message(...)` | 5 |
| 6 | `src/frontend/.../message-form/index.tsx:938` + dropdown `:1111` | `await secureSendCheck(...)` next to `getSendWarnings`; pass `secure` to `useSendCreate`; add "Send securely" item | ~20 |

Also touched, but trivial or generated:
- the API client regenerated by `make api-update`;
- `features/config/resolve.ts:241` and `hooks/use-feature.ts` (one key each);
- English source strings via `npm run i18n:extract`, Dutch via **Crowdin**.

Outside this repo (mosa infra):
- ingress `path: /secure` → backend;
- the Zitadel org, project, `secure-portal` client and service account (the operator already automates org/client creation);
- the SMS adapter.

### `secure_send` app

```
secure_send/
  models.py        SecureShare, SecureSendEvent
  detection/       ai.py · rules.py · attachments.py · __init__.py (scan())
  zitadel.py       find_recipient(email) · create_recipient(email, phone)   (Phase 3)
  api.py           POST scan/ · POST events/<id>/decision/
  delivery.py      mark() · is_marked() · deliver()
  portal/          views.py (landing, OIDC login/callback, view, download) + templates/
  emails/          notification template (nl, en)
  management/commands/secure_send_eval.py
  tests/
```

**Models:**
- `SecureShare` holds:
  - `message` FK — deleting the sent message revokes it;
  - `recipient_email`, `token_hash`;
  - `expires_at`, `revoked_at`, `opened_at`, `open_count`.
- `SecureSendEvent` records `mailbox`, `mode`, finding **categories + counts**, `external_count`, `new_address`, `verified_count`, `decision`, `model`, `latency_ms`. **Never content or addresses.** These rows are the KPI data.

**Detection (`scan()`):**
1. **AI (primary).** It uses the app's own small `openai.OpenAI` client with `SECURE_SEND_AI_BASE_URL/MODEL/API_KEY`, pointing at HostYourAI for the pilot. That keeps it separate from `AIService` (hard-wired to `AI_*`, 60 s timeout) and from the summary model.
   - The prompt (nl/en) asks for JSON `{sensitive, categories[], confidence}`. Categories: medical, BSN/ID, financial, minors/youth care, criminal record, plus the domain's `keywords`.
   - Hard budget of about 4 s.
2. **Rules (support + fallback).** BSN with 11-proef, IBAN mod-97, DOB patterns, domain keywords. They are always merged into the AI result, and they stand alone if the AI times out.
3. **Attachments:** text from txt/csv/html, docx (stdlib `zipfile` + XML) and PDF (`pypdf`, new dependency), truncated to the model's context. Scanned or image PDFs are a known gap.
4. If there are no external recipients, return immediately; no content goes to the model. Recipients are classified with `check_local_recipient(create_if_missing=False)`.

**Model selection.** `manage.py secure_send_eval <dataset.jsonl> --model …` runs `scan()` over a labelled set and prints precision/recall per category and p50/p95 latency. It compares 3–4 small open-weight models on HostYourAI using a **synthetic** Dutch medical and municipal set. The winner becomes the pilot model.

**Scan API.** `POST /api/v1.0/secure-send/scan/` takes `{mailboxId, subject, textBody, to/cc/bcc, attachmentBlobIds}`. It returns `{eventId, mode, sensitive, findings:[{category,count}], externalRecipients:[{email, verified, newAddress}]}`. The frontend posts the user's choice to `events/<id>/decision/` (`secure` / `plain` / `cancel` / `not_sensitive`).

**Delivery (`deliver`)**, per external recipient:
1. Create a `SecureShare`, regenerating the token on retry.
2. Build the notification MIME with `jmap_email.compose_email` and sign it with `_sign_mime` (`outbound.py:482`, DKIM on the sender's domain).
3. Pass it to the existing `send_outbound_message({rcpt}, message, mime)` and merge the statuses.

Delivery status, retries and the Sent view keep working unchanged.

**Portal (`/secure/<token>`):**
- `GET` shows "secure message from X — sign in to read". Nothing is consumed on GET, because mail scanners prefetch links.
- Login goes through Zitadel (OIDC + PKCE). Afterwards a short-lived signed cookie, bound to the **recipient email**, lets one sign-in open every share for that address.
- The content view shows:
  - sender, date, subject;
  - the body in a `sandbox` iframe (`srcdoc`, no scripts, strict CSP, no remote images);
  - attachment downloads.
- Content is parsed from the existing sent `message.blob`; no second copy is stored.
- Responses carry `noindex`, `no-store` and `Referrer-Policy: no-referrer`.

### Frontend

`features/secure-send/`:
- `useSecureSendCheck()` → calls `exportContent()` for text, then scan, then modal, and returns `"secure" | "plain" | "cancel"`.
- In `observe` mode it fires the scan without awaiting.
- `SecureSendModal`: a custom `<Modal>` with three actions, a per-recipient *verified / new* label and, in Phase 3, an optional mobile-number field. `confirmationModal` only does yes/no; precedent is `modal-mailbox-reset-password`.

The check runs **after** the existing warnings and **before** the send lock, so cancelling has nothing to undo. It shows a spinner during the AI call (4 s cap).

## 5. Phases

| Phase | Delivers | Exit criterion |
|---|---|---|
| **0. Groundwork** (wk 1–2) | flag, app skeleton, settings, config entry. **Zitadel spike:** recipients org + `secure-portal` client + force-MFA, passkey self-registration, HTTP SMS provider → CM.com/Spryng adapter, record the real `amr` values. **Non-code:** DPA with HostYourAI and the SMS provider; DPIA / works-council check at Cello and Sittard | flag off ⇒ zero behaviour change; a test recipient gets an SMS through the adapter during a Zitadel login |
| **1a. Model selection** (wk 1–3) | `scan()` (AI + rules + attachments), synthetic labelled set (nl), `secure_send_eval` on HostYourAI | model picked on recall/precision/p95 |
| **1b. Observe** (wk 3–5) | scan API, `SecureSendEvent`, silent composer call | deployed at pilot domains; **baseline** = % external mail with sensitive data sent plain; real p95 latency |
| **2. Suggest + secure delivery** (wk 5–10) | modal (incl. "new address"), dropdown item, `mark`/`deliver`, notification mail, portal at `/secure/` with Zitadel login, expiry | end-to-end with real mail to an external mailbox and a real Zitadel recipient (passkey); pilots switched to `suggest` |
| **3. Harden** (wk 10–14) | sender-supplied mobile → pre-created Zitadel user with OTP-SMS, *verified* badge, sender-side "sent securely / opened" + **revoke**, false-positive tuning from `not_sensitive`, pre-scan on autosave if p95 is too slow, `enforce` mode | KPIs below; go/no-go by the user committee |
| **4. Upstream** (after pilot) | offer hooks #4/#5 (and possibly the app) to `suitenumerique/messages` | fork patch shrinks to "install app" |

Later or optional:
- secure reply from the portal;
- UZI/Zorg-ID or eHerkenning as an IdP in the recipients org (Zitadel can federate);
- "verified TLS route": skip the portal when the recipient's MX has DANE/MTA-STS.

**Branching.** Work happens on `feat/secure-send`, which is based on `upstream/main` so the eventual upstream PR stays clean. Each phase is merged into the fork's `main` to reach mosa-dev and the pilots. The fork's `main` keeps tracking upstream through the regular rebase-upstream flow, and hunks 1–6 get a rule there.

## 6. KPIs → where the numbers come from

| CIF KPI | Measured by |
|---|---|
| −90% sensitive mail sent unprotected | `SecureSendEvent`: `observe` baseline vs `suggest` share of `decision=plain` |
| ≥85% "no delay" | UX survey (Daan) + `latency_ms` p95 + decision time |
| False positives | `decision=not_sensitive` rate per category |
| >95% detection accuracy | `secure_send_eval` on the labelled set |

## 7. Gap vs. the CIF project plan

| Plan item | Pilot |
|---|---|
| Local AI detection | ⚠️ AI-first on a hosted small model (HostYourAI); a local endpoint is a config change |
| Encrypted sending | ⚠️ secure link; content stays on the instance. No E2EE, deliberately (§2) |
| 2FA | ✅ Zitadel: passkey or SMS (NL/EU); sender-supplied mobile closes the wrong-address gap |
| Self-learning model | ⚠️ category-level feedback signal plus an eval set to retune against |
| Files / Nextcloud / video | ❌ out of scope; `scan()` is reusable for Drive later |
| Upstream La Suite | Messages: after the pilot |

## 8. Risks

- **Real mail content goes to HostYourAI during the pilot.** Needs:
  - a processor agreement (DPA) with EU hosting and no retention or training on prompts;
  - a DPIA that names it.

  Only messages with external recipients are sent there.
- **Zitadel HTTP SMS provider:** a community report (Zitadel 4.12, Login V1) says it wasn't called during the MFA SMS step. That's why Phase 0 includes a spike to prove it before we rely on it.
- **Recipient accounts on the mosa IdP:** isolate them in their own org and project, so mosa apps reject them.
- **Phishing look-alike:** the notification is DKIM-signed from the sender's own domain and uses a fixed, plain template. The portal sends users to the familiar Zitadel login, and passkeys are phishing-resistant.
- **Small-model quality on Dutch medical text:** the eval harness decides before the pilot, and rules catch the identifiers.
- **AI latency or availability:** 4 s cap and a rules fallback. Observe mode measures p95 before any user waits on it.
- **Scanning employees' mail:** only categories and counts are stored. DPIA and works-council check go in Phase 0.
- **Upstream drift on hunks 4–6:** they're tiny and sit next to stable code.

## 9. Still open

1. CM.com or Spryng? Where does the SMS adapter run (alongside the operator, or a tiny service in the identity cluster)?
2. One instance-wide "Secure recipients" org (recommended: one account for all mosa senders), or one per tenant?
