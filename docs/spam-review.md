# Spam review

## What changes

Helpdesk → **Spam review**, directly below Tickets, is a private email review
queue. Under review, Released, Discarded and Needs attention are separate views.
Reviewers can search subjects/senders, inspect plain text, download private
attachments/the original email and confirm a release or discard decision.

Collection, preview and discard do not create Communications or call a model.
The external Communication processor therefore has nothing to process until a
reviewer releases an email. Discard keeps both the Gmail original and the review
record. No outbound email is sent by this feature.

Release uses the existing Helpdesk inbound parser to preserve headers, body,
attachments and normal reply linking. A new Communication gets its normal current
creation timestamp and original email date. It sorts near the top when ordered by
creation, but by the old date when ordered by communication date. Existing
Communications are reused without modifying their UID or moving their dates.
The release stores actor, time and Communication link on the review record.

Normal automation, including its AI usage, applies after release. This PR does
not change that processor or guarantee that its polling query includes old email
dates. Verify with its owner that it selects newly created, unprocessed records
before activation; a creation-based query can pick up released historical mail.

## Access and activation

Collection is **off by default**. No migrations assign staff roles, change mailbox
folders, import messages, enable collection, or call the external classifier.

1. Deploy to a test/staging site and migrate the Helpdesk app. Migration adds two
   DocTypes and creates the `Spam Reviewer` role; fresh installation creates the
   role before schema sync as well.
2. Assign `Spam Reviewer` to the four agreed existing accounts: Gaby, Cara,
   Arafaat and Philipp. This grants only read access to review records; review
   actions are permission-checked server endpoints. System Managers, Agent
   Managers and Administrator can also review. Do not grant wider admin roles
   merely to allow Spam review. Existing Helpdesk access is still required.
3. In site configuration set `hd_spam_review_accounts` to a JSON object mapping
   **one existing Email Account name per key** to its verified Gmail Spam IMAP
   folder, for example `{"Contracts":"[Gmail]/Spam"}`. The actual folder can vary
   with mailbox locale. Do not add Spam to the Email Account's existing IMAP
   folder table: that would create Communications without review.
4. After the checks below, set `hd_spam_review_enabled` to `true` for the single
   pilot mailbox. Enable the remaining approved supplier mailbox names only after
   reconciliation. Leave Finance, Marketing Contribution and No Reply out of the
   mapping unless separately requested. Disabling the flag stops future jobs;
   a running batch may finish its current bounded work.

Each supplier mailbox uses its existing server-side connection; no credential is
added to source, browser or URL. The inbox collector remains unchanged.

## Collection and recovery

The scheduler enqueues deduplicated long-queue jobs per configured mailbox. A
mailbox lock, a 120-second batch deadline and a 25-second connected socket timeout
bound processing. Each run searches numeric UIDs up to the captured UIDNEXT boundary and captures
at most 20 emails, skipping gaps without walking every deleted UID.
A separate private checkpoint tracks Spam folder UIDVALIDITY/UIDNEXT, independent
of INBOX UIDs, unread flags and Communication dates. The initial checkpoint starts
at UID 1 and imports all messages still retained in Spam in bounded batches;
messages Gmail has already deleted cannot be recovered by this feature.

Gmail is selected read-only and raw messages are fetched with BODY.PEEK. The
collector does not move, delete or mark mail read. Raw messages and their original
attachments are saved in private File records attached to the restricted review
record. Email HTML is converted to text and rendered escaped; it does not load
remote images, links or scripts. Attachment downloads are explicit reviewer-only
requests and remain untrusted supplier files.

Messages over 35 MB produce a Needs attention row for manual Gmail inspection;
they are not automatically fetched or releasable. A failed capture does not move
the checkpoint past that message; successful prior messages remain committed.
Failures are recorded in Error Log without raw email content. Operators must
monitor this log; Slack/email alert delivery is not part of this PR.

Folder/UID/validity identities prevent replay within a mailbox run. Changing
UIDVALIDITY restarts collection; previously released raw-message digests are
matched before another release. Standard Message-ID/account matching also reuses
an existing inbox Communication. Concurrent review actions use row and message
locks and persist the Communication link and decision together. The unchanged
inbox importer does not share these locks: verify inbox/spam overlap during the
pilot. Mail without usable Message-IDs cannot be reliably matched against an
inbox copy from the existing importer. Discard is terminal in this initial version;
there is no bulk release or automatic trusted-supplier bypass.

## Required acceptance checks

- Grant a reviewer and verify list, direct record, file and attachment access;
  confirm an ordinary agent/customer cannot access them via UI or API.
- Put a synthetic supplier email with an attachment in Gmail Spam. Check one
  private review record, no new Communication, no classifier work and no outbound
  email. Confirm the Gmail unread flag and INBOX processing are unchanged.
- Release it: confirm one Communication, original date/body/attachment, fresh
  creation time, reviewer audit and one normal processor claim/ticket. Refresh and
  repeat the release, including concurrent clicks, to confirm reuse.
- Discard another email: no Communication or model call; Gmail original retained.
- Test malformed text/HTML, UIDVALIDITY reset, interrupted capture, oversized mail,
  missing Message-ID and existing inbox duplicates before broader rollout.

Local isolated Python tests and a compiled Vue/JSDOM interaction check cover the
boundaries without contacting Gmail, a model or a Frappe site. These are not proof
of live role/file permissions, native parser hooks, migration or classifier pickup.
A full frontend build requires the matching Frappe checkout and `@framework/ui`
workspace alongside this Helpdesk source; CI includes that build separately.
