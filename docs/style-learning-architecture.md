# MailPrint: personal writing-style learning — technical architecture

Status: **implemented (phases S0–S6).** Off until the owner switches it on from the MailPrint
page. This document extends `architecture.md`. Decisions D1–D13 there still hold unless this
document says otherwise. See "Implementation notes" at the end for where the code differs
from the design.

**MailPrint** is the product name for this feature: the assistant learns your writing "print"
from the emails you've sent. The rest of this document says "MailPrint" for the feature and
"profile" for what it maintains.

## 1. Goal

Replies should sound like the mailbox owner wrote them, with no dataset upload and no model
training. The system:

- **learns from history.** It reads the owner's sent mail through the existing Gmail OAuth
  connection, and extracts tone, vocabulary, sentence structure, greetings, sign-offs,
  formatting, length and formality.
- **keeps an editable profile.** Everything it learns is held in a structured, versioned
  writing profile that the owner can read and change.
- **uses examples at reply time.** It retrieves the owner's past replies to similar emails and
  gives them to the model as voice examples (RAG).
- **works with little history.** It starts from general LLM ability plus the owner's stated
  preferences, then learns from new sent mail and from corrections.
- **learns from edits.** It compares each AI draft with what the owner actually sent, finds
  recurring edits, and updates the profile once a preference is consistent.
- **adapts to context.** It distinguishes how the owner writes to colleagues, clients,
  customers and friends.

**Approach:** every model call is prompting plus retrieval. There is no fine-tuning, so any
model can be used and the system works on day one. The model behind `LLMProvider` (Groq
gpt-oss today) can be swapped without retraining anything.

### 1.1 Two ways to customise, both always available

The app has two customisation features. They are **not alternatives**: there is no mode switch,
and using one never disables the other. The user can use either at any time, in any order,
and mix them freely.

| Feature | What the user does | What it changes |
|---|---|---|
| **AI settings** (exists today) | Fills in the company profile, products, tone, greeting, sign-off, rules and instructions by hand, or types an instruction in plain language that the interpreter turns into a proposed change | Anything in the configuration |
| **MailPrint** (new) | Clicks **"Set it up for me"**. MailPrint reads their sent mail, fills in their writing style, and keeps learning from new sent mail and from how they edit drafts | Style fields directly; business facts only as suggestions (see below) |

Both features read and write **the same settings**, so there is one source of truth and the
reply writer doesn't care which feature set a value. Rules for how they work together:

1. **The user's own edits always win.** A value set by hand in AI settings is marked as set by
   the user (`source: user`, `locked: true`). MailPrint never overwrites it. If MailPrint's
   evidence disagrees, it shows a suggestion instead, such as "You usually sign off with
   'Thanks', not 'Best regards'. Switch?", which the user can accept or dismiss.
2. **MailPrint fills gaps and maintains its own values.** It can set any style field that is
   empty or that it set itself, and update those as it learns. These updates follow the
   auto-apply and rollback rules in §9.4.
3. **The user can hand a value back to MailPrint.** Each field has "Let MailPrint manage
   this", which unlocks it. "Let MailPrint manage all style" unlocks every style field at once.
   The reverse is just editing the field.
4. **Business facts are suggestions only.** MailPrint may notice facts in sent mail, such as
   prices the user quoted, products they mention or policies they state. These appear as
   suggested additions to the company profile, products or knowledge base. They are never
   applied automatically, because facts decide what the assistant promises to customers.
   Business rules, blocked phrases and automation settings are never changed by MailPrint.
5. **Every value shows where it came from.** A small badge next to each field reads *You* or
   *MailPrint · learned from 214 emails*. Version history records the source of every change:
   `manual`, `interpreter`, `mailprint` or `rollback`. Any change can be rolled back
   regardless of source.
6. **MailPrint can be paused, re-run or reset at any time.** Pausing stops learning but keeps
   the values. **Re-scan** rebuilds from the latest sent mail, still respecting user-set
   values. **Reset** removes everything MailPrint learned and keeps the user's own values.
   Manual AI settings keep working in every MailPrint state.

**Where it lives in the UI:**

- A **MailPrint** page in the sidebar under *Assistant*, next to AI settings and Knowledge
  base. It shows:
  - the **"Set it up for me"** button, which becomes **"Re-scan"** after the first run;
  - scan progress: "Analysing 1,240 of 3,000 sent emails…";
  - the learned profile in plain language ("Warm and direct, 2–4 sentences, opens with
    'Hi {name}', signs off 'Thanks'"), per context;
  - the **"What MailPrint learned"** feed: each change with its evidence and an undo button;
  - pending suggestions, including business facts to add;
  - privacy controls: exclusions, pause, reset.
- **AI settings** stays the manual editor. It shows the same fields with their source
  badges, plus a link to MailPrint.
- **On the dashboard**, a "Let MailPrint set up your assistant" card appears while nothing has
  been configured.
- **For users with little sent mail,** "Set it up for me" opens the 1-minute calibration quiz
  ("which reply sounds more like you?") from §12.1.

## 2. Where this fits in the current system

| Exists today | What this feature changes |
|---|---|
| `GmailProvider` with `gmail.modify` scope | No new scope: `gmail.modify` already allows reading sent mail. New methods: list sent messages, page through history for `SENT`. |
| `sync_mailbox`: History API filtered on `labelId=INBOX`, plus a push watch on `INBOX` | A second history pass for `SENT`, sharing the same cursor. Optionally add `SENT` to the watch labels. |
| `communication_preferences` (one tone, greeting and sign-off per organization) | Becomes the **prior**: the user's stated preferences. The learned profile is layered on top of it. |
| `ConfigVersion` and `InstructionProposal` (versioning, diff, rollback, proposal → apply) | Reused for the style profile and for learned-change proposals. Same UI pattern. |
| `knowledge_chunks` with pgvector HNSW and Jina v3 at 1024 dimensions | A separate `style_examples` table and index with the same embedding stack. |
| `email_drafts.body_encrypted`, overwritten by `approvals.edit()` | **Gap:** the original AI text is lost on edit. A new `draft_revisions` table keeps every version. |
| Drafts saved to Gmail (`DRAFTED`) can be edited and sent from Gmail | **Gap:** we never see the final text. Sent-mail sync matches it back to our draft. |
| LangGraph email pipeline (D4: no checkpointer, idempotent DB-backed nodes) | Two new nodes (`resolve_context`, `style_check`), a richer `retrieve`, and three new background graphs (§9). |
| Celery queue `celery`, Redis locks, beat schedule | Separate queues for real-time, backfill and learning work (§11). |

**Precedence when instructions conflict**, highest first. A learned style can never override
safety or business rules:

1. Safety and policy rails: blocked phrases, never-auto-send categories, grounding rules,
   validator.
2. Business rules and custom instructions (`ai_config`).
3. Fields the user explicitly set or locked in the writing profile.
4. Learned profile: contact override, then context profile, then base profile.
5. Organization communication defaults.
6. Generic model behaviour.

## 3. Recommended approach in one paragraph

Personalise through three layers. The first is an **explicit structured profile**: numbers,
rules and phrases, editable and versioned, injected into the system prompt. The second is
**retrieval of the owner's own replies** to similar past emails, used as voice examples in the
user prompt. The third is **deterministic post-checks** that verify the draft matches the
profile (greeting, sign-off, length range, forbidden phrases), with one regeneration pass if it
doesn't. Learning never retrains a model. It only changes the profile (through evidence-backed,
versioned proposals) and grows the example index. This is cheap, transparent, reversible and
explainable ("we changed your sign-off because you edited it 5 times in 2 weeks"). Fine-tuning
is cold-start-hostile, opaque, expensive per user, and ties the system to one model.

## 4. Gmail integration and email synchronisation

### 4.1 Scope and consent

- **No new scope.** `gmail.modify` already covers `messages.list/get` on `in:sent`.
- **Learning is a separate opt-in.** Connecting Gmail does not switch it on. A "Learn my
  writing style" screen explains:
  - what is read: sent mail from the last N days, configurable, default 365;
  - what is stored: encrypted cleaned text, statistics and embeddings;
  - what is sent to the LLM and embedding providers.

  The `consent_at` timestamp and the chosen settings are stored. Withdrawing consent deletes
  all learned data (§10.4).
- **Exclusions are set before the backfill starts:** Gmail labels (e.g. `Personal/Medical`),
  recipient domains, specific contacts, subject keywords (e.g. "confidential", "payslip").

### 4.2 Initial backfill (resumable, low priority)

```
style.backfill(account)
  messages.list q="in:sent -in:chats -in:drafts newer_than:{lookback}d"   pageToken loop
    -> for each id (batch of up to 50): messages.get format=full
    -> style_ingest graph (§9.2) per message
  checkpoint the page token + counters in style_backfill_jobs after every page
  stop at max_messages (default 3000, newest first) — enough for style, bounded cost
  then enqueue profile_build(account, reason="bootstrap")
```

- **Gmail quota:** the per-user quota is about 250 units/second; `messages.get` costs about 5
  units. Check the current numbers before relying on them. A Redis token bucket per account
  caps the backfill at roughly 20 gets per second and backs off on 429s. The existing
  `_request` retry logic is reused.
- **Runs on the `backfill` queue,** so it never delays incoming mail.
- **Resumable:** a restart continues from the stored `page_token`, and messages already stored
  are skipped by the unique key.
- **Progress shown in the UI:** "Analysed 1,240 of ~3,000 sent emails".

### 4.3 Incremental sync of sent mail

- **One cursor, two passes.** `get_message_history(start, label)` is called once for `INBOX`
  and once for `SENT`. Both return the mailbox's latest `historyId`, so the cursor only
  advances after **both** pages are stored, in the same transaction as today.
- **Inbox messages** follow the existing path (prefilter, then the reply pipeline).
- **Sent messages** go to `style_ingest` on the `learning` queue. They never enter the reply
  pipeline: the prefilter already skips `SENT`.
- **Push is optional.** Learning isn't urgent, so the 2-minute reconcile is enough. Adding
  `SENT` to the `watch` `labelIds` gives faster feedback capture if wanted.
- **Expired cursor:** the existing `HistoryExpiredError` path gains a `SENT` fallback:
  `in:sent newer_than:2d`.
- **Deletions:** `history.messagesDeleted` for `SENT` removes the corpus row and its example.
  The owner deleting a sent email is treated as "forget this".

### 4.4 Matching sent mail back to our drafts

Each sent message gets a `source`, which is what makes feedback learning possible:

| How it was sent | Detection | `source` |
|---|---|---|
| Our `send_draft` / `send_email` | Message id equals `email_drafts.provider_sent_message_id` | `ai_unedited`, or `ai_edited_in_app` if the draft has a user revision |
| Owner opened our Gmail draft, edited it, sent it | Same `threadId` as a draft with `provider_draft_id`; `In-Reply-To` equals the original email's `rfc822_message_id`; sent after the draft was created; `drafts.get` returns 404 (the draft is gone) | `ai_edited_in_gmail` |
| Owner ignored our draft and wrote their own reply | Same thread and `In-Reply-To`, our draft still exists or was deleted, and similarity to our draft is below 0.5 | `ai_rewritten` |
| No AI involvement | none of the above | `user_written` |

## 5. Data processing pipeline for one sent message

```
fetch (format=full)
 → normalise   (existing parse_gmail_message; HTML → text)
 → clean       quoted-reply stripping   ("On … wrote:", "-----Original Message-----", "From: … Sent: …",
                                          ">" lines; localised variants: "Le … a écrit", "Am … schrieb")
               forward stripping         (keep only the owner's text above "---------- Forwarded message")
               signature detection       (trailing block that repeats across ≥30% of the owner's mail,
                                          "--" delimiter, "Sent from my iPhone"); signature stored once per
                                          account, removed from every body
 → filter      drop: no own text left, calendar invites (text/calendar), auto-generated (X-Mailer of known
               tools, Auto-Submitted), mail-merge duplicates (SimHash distance ≤ 3 to ≥5 others),
               user exclusions (labels, domains, contacts, keywords), < 3 words (kept for statistics only)
 → enrich      language (fast model or lingua), recipients → contact rows, context classification (§8),
               link to the email it replies to (In-Reply-To → emails.rfc822_message_id, or fetch the parent
               from the thread and store only a truncated, cleaned summary of it)
 → features    deterministic stylometrics (§6.1) → sent_messages.features
 → embed       reply text and "situation" text (the incoming email it answered), Jina v3 text-matching
 → store       sent_messages + style_examples (if eligible) in one transaction
 → feedback    if source ∈ {ai_edited_in_app, ai_edited_in_gmail, ai_rewritten}: enqueue feedback_learn
 → debounce    increment the account's "new evidence" counter; past a threshold, enqueue profile_build
```

The cleaning step decides quality more than anything else. A wrongly stripped quote would
teach the system *the other person's* style. It needs heavy unit tests over a corpus of real
formats: Gmail web, Gmail mobile, Outlook, Apple Mail, and other languages.

## 6. Style analysis engine

There are two layers. Deterministic statistics are cheap, exact and reproducible. LLM
synthesis captures what statistics can't, such as tone, characteristic phrasing and structure
habits. The LLM's claims are **checked against the statistics** before they are stored.

### 6.1 Deterministic stylometrics (per message, then aggregated)

| Group | Features |
|---|---|
| Length | words, sentences and paragraphs per email (median and IQR); words per sentence |
| Openers | greeting form, templatised (`Hi {first}`, `Hey`, `Dear {title} {last}`, none) → frequency table |
| Closers | sign-off form (`Thanks,`, `Best,`, `Cheers`, none) → frequency table; name placement |
| Register | contraction rate, first person `I` vs `we`, hedging words, exclamation rate, question rate |
| Typography | emoji rate, em dashes vs hyphens, ellipses, ALL CAPS, lowercase sentence starts, double spaces |
| Structure | bullet and numbered-list usage, bold or headers (HTML), one-line replies, inline answers |
| Vocabulary | type/token ratio, top distinctive n-grams vs a general-English baseline, spelling variant (UK/US) |
| Behaviour | reply latency (sent_at minus received_at), thread position |

Aggregates are kept per context and per language. The median and interquartile range of the
last N messages give the **allowed ranges** that `style_check` enforces. Recent messages weigh
more, with a half-life of 120 days.

### 6.2 LLM synthesis (map-reduce, sampled)

1. **Sample** up to 40 messages per context bucket, chosen for diversity: maximal marginal
   relevance over reply embeddings, with a recency bias.
2. **Map:** batches of about 8 messages go to the FAST model, which returns `StyleObservations`
   (tone adjectives, characteristic phrases with counts, structural habits, things never done).
3. **Reduce:** the REASONING model merges the observations and the §6.1 statistics into one
   `StyleProfile` (§7.4).
4. **Verify:** each claim is checked against the statistics. If the model says "uses emojis"
   but the emoji rate is 0, the claim is dropped. A "signature phrase" that appears in less than
   5% of messages is dropped. Each verified field gets `confidence` (from sample size and
   agreement) and `evidence_count`.
5. **Merge** with the existing profile, respecting `locked` fields (§7.4). The result is a
   new version or a proposal (§9.3).

Cost: one bootstrap is about 5 FAST calls and 1 REASONING call per context, roughly 6
contexts. That fits easily in the Groq free tier.

## 7. Database schema (new tables)

All tables carry `organization_id`, follow the existing mixins, and are created through
Alembic. Bodies use Fernet encryption, as today. "Owner" means `email_account_id` in v0. In
v1, add `user_id` for shared mailboxes.

### 7.1 Corpus and examples

```
style_settings                       one row per email_account
  email_account_id  FK unique
  enabled bool, consent_at, lookback_days int=365, max_backfill int=3000
  excluded_labels jsonb, excluded_domains jsonb, excluded_contacts jsonb, excluded_keywords jsonb
  auto_apply_mode  enum(off|low_risk|all) = low_risk
  example_redaction enum(none|cross_recipient|always) = cross_recipient
  signature_text_encrypted text null           -- detected signature, stripped from the corpus

style_backfill_jobs
  email_account_id FK, status enum(queued|running|paused|done|failed)
  page_token, processed int, stored int, skipped int, estimate int, error, started_at, finished_at

sent_messages                        the owner's cleaned sent mail
  email_account_id FK, provider_message_id  UNIQUE(account, provider_message_id)
  provider_thread_id, rfc822_message_id, in_reply_to
  replied_email_id FK emails null              -- when the parent is in our inbox table
  draft_id FK email_drafts null                -- link to our draft when matched (§4.4)
  source enum(user_written|ai_unedited|ai_edited_in_app|ai_edited_in_gmail|ai_rewritten)
  primary_contact_id FK contacts null, recipients jsonb, recipient_count int
  context_key varchar(30), context_confidence float, language varchar(10)
  body_encrypted text                          -- cleaned own text only (no quotes, signature)
  word_count int, features jsonb, simhash bigint
  eligible bool, exclusion_reason varchar(100)
  sent_at timestamptz
  INDEX (account, context_key, sent_at desc)

style_examples                       retrieval units for few-shot (eligible messages only)
  sent_message_id FK unique ON DELETE CASCADE
  email_account_id FK, context_key, language, primary_contact_id
  situation_encrypted text                     -- truncated, cleaned incoming email (≤ 1,500 chars)
  reply_encrypted text                         -- cleaned, optionally redacted reply
  situation_embedding vector(1024)             -- HNSW cosine
  reply_embedding vector(1024)                 -- HNSW cosine (style search, clustering)
  embedding_model varchar(100)
  quality float                                -- user_written 1.0, ai_edited 0.8, ai_unedited 0.3
  sent_at timestamptz
```

Unedited AI sends get `quality = 0.3` and are **excluded from profile synthesis**. Without
this, the model would learn from its own output and drift toward a generic AI voice.

### 7.2 Contacts and relationships

```
contacts
  email_account_id FK, email UNIQUE(account, email), display_name, domain
  relationship enum(colleague|client|customer|vendor|personal|unknown)
  relationship_source enum(inferred|user), relationship_confidence float
  sent_count, received_count, first_contact_at, last_contact_at
  formality float                              -- rolling mean of the owner's formality to this contact
  greeting_hint varchar(100), sign_off_hint    -- e.g. "Hi Sam", "Cheers"
  profile_override jsonb null                  -- per-contact deltas (rarely needed; set by user/learning)
```

### 7.3 Feedback

```
draft_revisions                      fixes the overwrite gap in approvals.edit()
  draft_id FK, revision int UNIQUE(draft_id, revision)
  author enum(ai|ai_regenerated|user_app|user_gmail_final)
  body_encrypted, subject, guidance text null  -- the regenerate instruction, if any

feedback_events                      one per draft outcome
  draft_id FK unique, email_id FK, sent_message_id FK null
  outcome enum(sent_unedited|sent_edited|rewritten|rejected|regenerated|abandoned)
  context_key, contact_id
  metrics jsonb                                -- normalised edit distance, length ratio, chrF,
                                               -- greeting/sign-off changed, sentences added/removed
  analysed_at

edit_observations                    atomic, typed facts mined from one feedback event
  feedback_event_id FK, email_account_id, context_key, contact_id
  kind enum(style|content)                     -- content edits never change the style profile
  feature varchar(50)                          -- greeting | sign_off | phrase_removed | phrase_added |
                                               -- length | formality | contractions | structure |
                                               -- punctuation | opener_sentence | closer_sentence
  value jsonb                                  -- e.g. {"from":"Best regards","to":"Thanks"}
  confidence float, observed_at
  INDEX (account, feature, context_key, observed_at)

style_learning_proposals
  email_account_id, context_key null, contact_id null
  patch jsonb                                  -- JSON-patch against the profile
  rationale text, evidence jsonb               -- observation ids, support, consistency, threads
  risk enum(low|high), status enum(pending|auto_applied|applied|dismissed|expired)
  applied_version int null
```

### 7.4 Profile

```
style_profiles                       current state; one row per (account, context, language)
  email_account_id, context_key null (null = base), language varchar(10) default 'und'
  version int, profile jsonb, field_meta jsonb, stats jsonb, sample_size int
  UNIQUE(account, context_key, language)

style_profile_versions               immutable, like company_profile_versions
  email_account_id, context_key, language, version
  source enum(bootstrap|rebuild|user|feedback|rollback)  -- bootstrap/rebuild/feedback = MailPrint
  snapshot jsonb, diff jsonb, summary, created_by_user_id null, proposal_id null
```

`profile` (Pydantic `StyleProfile`, strict JSON schema like `AiConfig`):

```json
{
  "summary": "Warm, direct, brief. Answers the question in the first sentence.",
  "formality": 2,                                   // 1 casual … 5 formal
  "tone": ["warm", "direct", "pragmatic"],
  "greeting":  {"default": "Hi {first_name},", "variants": [{"when": "first contact", "use": "Hello {first_name},"}]},
  "sign_off":  {"default": "Thanks,", "variants": [{"when": "closing a request", "use": "Cheers,"}]},
  "length":    {"words": [25, 90], "paragraphs": [1, 3]},
  "sentences": {"avg_words": 12, "contractions": "usually", "exclamations": "rare"},
  "formatting":{"bullets": "for 3+ items", "emoji": "never", "dashes": "en-dash"},
  "vocabulary":{"prefer": ["sounds good", "happy to"], "avoid": ["I hope this email finds you well", "kindly"]},
  "structure": ["answer first", "one question per email", "no recap of their email"],
  "spelling": "en-GB",
  "do_not": ["apologise for delays unless asked", "use corporate filler"]
}
```

`field_meta` maps a JSON pointer to
`{source: default|user|inferred|feedback, confidence, evidence_count, locked, updated_at}`.
A field the user edits becomes `locked: true`. Learning may then only *propose* a change to it,
never apply one. This is the main safeguard against learning fighting the user.

## 8. Context recognition

The contexts are a fixed set to start, extensible later: `professional` (default), `colleague`,
`client`, `customer_support`, `vendor`, `casual`. Resolving a context for an outgoing or
incoming message is cheap and explainable:

1. **User override** on the contact (`relationship_source = user`) wins.
2. **Signals,** combined into a score per context:
   - same company domain as the owner → `colleague`;
   - a free-mail domain (gmail.com, outlook.com…) with informal history → `casual`;
   - the existing classifier category (`support_request`, `complaint`, `invoices_payments`) →
     `customer_support` or `client`;
   - the contact's formality and greeting history;
   - the incoming email's own register (an LLM classifier field added to `Classification`).
3. Below 0.6 confidence, fall back to `professional`, and show "context: unsure" in the UI.

**Context profiles are deltas.** A context profile stores only the fields that differ
significantly from the base: the context median sits outside the base IQR, with at least 15
messages in the context. Below that threshold the context simply inherits the base profile.
This prevents overfitting thin contexts.

**Later (Phase S6): discovering contexts.** Cluster `reply_embedding` together with
normalised stylometric vectors (HDBSCAN). The LLM names each cluster and maps it to an
existing context or suggests a new one for the user to confirm.

## 9. LangGraph workflows

All graphs follow D4: no checkpointer, every node persists its own result and is idempotent,
one Celery task per run, and decrypted text exists only in memory.

### 9.1 Reply pipeline (extended)

```
load → screen → classify → resolve_context → route ─(no reply)──────────────────────────────▶ finish
                                                 └→ retrieve ─┬ knowledge (existing)
                                                              └ style examples (new) ─┐
                                              load_profile (resolve layered profile) ◀┘
                                              → generate → style_check ─(fail, 1 retry)→ generate
                                                                        └→ validate → decide → finish
```

- **`resolve_context`** creates or loads the contact, picks the context (§8) and stores it on
  the email.
- **Style retrieval** has two stages:
  1. **Candidates:** top 30 by cosine similarity of `situation_embedding` to the incoming
     email (Jina `text-matching`), filtered to the same account and language, `eligible` only.
  2. **Rerank:** `score = 0.55·sim + 0.20·same_contact + 0.10·same_context + 0.10·quality +
     0.05·recency`, then MMR for diversity. Keep 3 examples (5 when there is little history),
     with a total budget of 1,500 tokens.

  If nothing scores above the threshold, fall back to the 3 most recent `user_written` replies
  in the same context, so the voice is still anchored.
- **`load_profile`** merges the layers: org defaults, then user prefs, then base, then context,
  then contact. The result renders into the prompt as a compact `WRITING STYLE` section. Locked
  fields come first and are worded as "must".
- **`generate` prompt additions:**

  ```
  STYLE EXAMPLES — emails the account owner actually wrote in similar situations.
  Imitate their voice, rhythm, greeting, sign-off and length. Do NOT reuse facts, prices,
  dates, names or commitments from the examples; facts may only come from the company
  profile, rules and knowledge excerpts.
  <<<EXAMPLES … EXAMPLES>>>
  ```

  Examples go inside untrusted-data markers, like email and knowledge text, because they can
  contain residual quoted third-party text.
- **`style_check`** is deterministic and costs no model calls. It checks:
  - the greeting and sign-off match the resolved profile;
  - word count is within the profile range ±25%;
  - no `vocabulary.avoid` phrase is used, and emoji or exclamation use doesn't break a "never"
    rule;
  - **copy guard:** no 8-word sequence overlaps any example, and no number, amount or URL
    appears in the draft that is in an example but not in the KB or incoming email. This
    catches facts leaking from old emails.

  On failure, it regenerates once with the specific fixes. If it fails again, the result is
  "draft for approval" with the issues listed. Style problems never block sending on their own
  (the existing validator still decides), but they do reduce confidence.

### 9.2 `style_ingest` graph (per sent message, `learning` queue)

```
fetch → clean → filter ─(ineligible)→ store_stats_only → END
                  └→ enrich (language, contacts, context, parent link)
                     → features → embed → store
                     → match_draft (§4.4) ─(AI-involved)→ emit feedback_learn
                     → bump_evidence_counter → END
```

### 9.3 `profile_build` graph (bootstrap and periodic rebuild, `learning` queue)

```
gate (consent, ≥ N eligible msgs, debounce: ≥ 25 new msgs or 7 days since last build)
 → aggregate_stats (SQL over sent_messages.features, recency-weighted)
 → sample (MMR per context)
 → map_observe (FAST, batched) → reduce_profile (REASONING)
 → verify_against_stats → merge_with_locks
 → diff vs current → if empty: END
                    → if bootstrap: write version (source=bootstrap)
                    → else: create proposals (risk-classified) → auto-apply low-risk per settings
```

### 9.4 `feedback_learn` graph (per feedback event, `learning` queue)

```
load revisions (AI original, final) → metrics (edit distance, length ratio, chrF)
 → deterministic diff (greeting/sign-off/sentences added-removed/phrases/contractions/length)
 → classify_edits (FAST, structured): each edit → {kind: style|content, feature, value, confidence}
 → store edit_observations
 → content edits → suggest KB / business-rule additions (existing proposal UI), never style
 → aggregate (account, feature, context) over a 60-day window with time decay
 → promote? support ≥ 3 events, ≥ 2 distinct threads, consistency ≥ 70 %, no locked conflict
 → create style_learning_proposal (patch + evidence) → auto-apply if low-risk & allowed
```

**Risk levels.**

| Risk | Changes | Applied |
|---|---|---|
| Low | greeting or sign-off default, add an `avoid` phrase, length range shift ≤ 30%, contraction or emoji rule | Automatically, if `auto_apply_mode` allows; listed in the "What I learned" feed |
| High | formality or tone change, structure rules, removing an `avoid` phrase, anything touching a locked field | Only after the owner approves |

**Guarding against drift.** At most 3 auto-applied changes per account per week. An
auto-applied change that is reverted within 14 days, or followed by opposite edits, gets
rolled back automatically and cooled down for 30 days. Every change is a version, so rollback
is one click.

**Regenerate guidance** ("make it shorter", "less formal") is treated as an explicit
observation with high confidence.

**Strongest negative signal:** the owner rewrote the reply from scratch (`rewritten`). The
pair (AI draft, owner reply) becomes a high-quality example. The context and contact are also
flagged for review: when this happens 3 or more times, the context is probably misclassified.

## 10. Privacy and security

### 10.1 Data minimisation

- **Stored:** only the owner's own cleaned text. Quoted third-party text and signatures are
  removed. The incoming message for an example is stored as a truncated "situation"
  (≤ 1,500 chars).
- **Retention:** style corpus retention is separate from inbox retention. Inbox bodies keep
  their 90 days (D6). Corpus bodies are kept for the lookback window (default 365 days, rolling)
  because they *are* the user's model. Statistics and profiles have no body text and are kept
  until the owner deletes them.
- **Exclusions** (§4.1) apply before anything is stored. Ineligible messages keep only numeric
  features.

### 10.2 Protection at rest and in flight

- **Encryption:** bodies, situations, examples and revisions all use Fernet (the existing
  `Encryptor`). Embeddings are **treated as sensitive**, because embedding inversion can
  partially recover text: they are org-scoped, never exposed by the API, and deleted with
  their source.
- **Logs and observability:** logs never contain email text, as today. Sentry data collection
  stays off. LangSmith is never used on live mail; style evaluation uses synthetic personas
  (§13).
- **Tenancy:** v1 enables Postgres RLS for these tables. Every query is filtered by
  `email_account_id`, so retrieval can never cross mailboxes.

### 10.3 Leakage between recipients

An example written to person A can contain information that must not reach person B. Four
mitigations:

1. Same-contact examples are preferred.
2. With `example_redaction = cross_recipient` (the default), examples sent to someone else
   have names, emails, phone numbers, amounts, dates, URLs and IDs replaced with typed
   placeholders (`{amount}`, `{date}`) before they enter the prompt. The style survives; the
   facts don't.
3. The prompt instruction forbids reusing facts.
4. The `style_check` copy guard catches what slips through.

### 10.4 Owner control

- **Profile page:** shows every field with "learned from N emails", lock and unlock, edit, and
  version history.
- **"What I learned" feed:** each proposal with its evidence. Examples shown there are
  redacted.
- **Exclude this email:** available from the Inbox detail view.
- **Forget everything:** one control deletes the corpus, examples, observations, proposals and
  profiles (keeping the user-set fields) and cancels jobs. The same purge runs on disconnect,
  extending `disconnect()`.

### 10.5 External providers

The text sent to Groq and Jina is the same kind of data the reply pipeline already sends.
Disclose this on the consent screen, and confirm both providers' data-retention and
no-training terms before launch.

### 10.6 Public launch

`gmail.modify` is a restricted scope. Public launch already requires Google verification and a
security assessment. This feature reads more mail, so the data-use explanation in the
verification submission must cover style learning.

## 11. Background processing and scale

| Queue | Tasks | Notes |
|---|---|---|
| `realtime` | `pipeline.process_email`, `pipeline.send_*`, `gmail.sync_account` | The current tasks; highest priority, small concurrency is enough |
| `learning` | `style.ingest_sent`, `style.feedback_learn`, `style.profile_build` | Debounced; one profile build per account at a time (Redis lock) |
| `backfill` | `style.backfill_page` | One page per task that re-enqueues itself, so the work stays resumable and fair across accounts |

- **Quotas and fairness:** a Redis token bucket per account for Gmail calls; a shared bucket
  for Groq requests and tokens per minute; embeddings batched 64 at a time, as now.
- **Backfill is fair across accounts:** each task does one page (≤ 50 messages) and
  re-enqueues itself, so one big mailbox can't starve others.
- **Debouncing:** each sent message increments a counter; `profile_build` runs at ≥ 25 new
  messages or weekly. Feedback learning runs per event, but promotion is aggregated, so it
  stays cheap.
- **pgvector at multi-tenant scale:**
  - Filtering an HNSW search by `email_account_id` can return too few rows. Use pgvector ≥ 0.8
    iterative index scans, or over-fetch (`ef_search` 100+, `LIMIT 30`) and filter.
  - Past roughly 10 million rows, partition `style_examples` by hash of `email_account_id`.
- **Workload size:** about 3,000 messages per user at roughly 1 KB of cleaned text is about
  3 MB per user, plus 2 × 4 KB of embeddings per message. That is small, and Postgres is
  enough well past the first thousand users.
- **Idempotency:** unique keys (`account, provider_message_id`) and (`draft_id`) for feedback;
  every node can be re-run safely, which keeps the current reliability rules.

## 12. Technical challenges and edge cases

| Area | Edge case | Handling |
|---|---|---|
| Cleaning | Quote formats differ by client and language; top-posting vs inline replies | Multi-pattern stripper with a test corpus; for inline replies keep only non-`>` lines; if confidence is low, mark the message ineligible |
| Cleaning | Gmail web signatures and mobile footers ("Sent from my iPhone") | Repeated trailing-block detection; stored once and removed from the corpus |
| Corpus | Mail merges, templates, canned responses | SimHash de-duplication; templates count once |
| Corpus | Sent by other tools from the owner's account (Calendly, invoicing apps) | Header and X-Mailer filters; `text/calendar`; unusually high recipient counts |
| Corpus | AI-sent unedited replies | `quality 0.3`, excluded from synthesis, so the model doesn't learn its own voice |
| Corpus | Very little history (new account, < 10 sent) | Cold-start path (§12.1) |
| Corpus | Huge history (100k sent) | Newest 3,000 only, plus a stratified sample per context |
| Identity | Send-as aliases and delegates writing as the owner | Track the `From` alias; context per alias; delegated mail (`Sender` header ≠ owner) is excluded by default |
| Identity | Shared mailbox (support@) with several writers | v1: one profile per (mailbox, user), with authorship from the `Sender` header or the app user who approved it |
| Language | Owner writes in several languages | Profiles keyed by language; examples filtered by language; style rules stay per language |
| Context | Mixed contexts in one thread; formality shifts within a thread | Context resolved per message; the incoming register influences it |
| Feedback | Edits that are factual corrections, not style | `kind = content` → knowledge-base or rule suggestions, never style |
| Feedback | One-off edits (a bad mood, a special case) | Support ≥ 3 events and ≥ 2 threads before promotion; time decay |
| Feedback | Owner sends from Gmail with heavy edits, or deletes our draft and writes fresh | §4.4 matching; `rewritten` outcome |
| Feedback | Contradictory signals between contexts | Observations are kept per context; promoted only where they are consistent |
| Drift | Style changes over time (new job, new role) | Recency weighting (120-day half-life); periodic rebuild; owner can "reset learned style" |
| Drift | Auto-applied change makes things worse | Weekly cap, revert detection, one-click rollback |
| Privacy | Facts leaking from examples into replies | Redaction, prompt rule, copy guard (§10.3) |
| Privacy | Sensitive categories (medical, legal, HR) in sent mail | Keyword and label exclusions; an optional FAST-model sensitivity screen during ingest marks such messages ineligible |
| Privacy | Owner deletes a sent email in Gmail | History `messagesDeleted` → purge the corpus row and its example |
| Ops | History cursor expires during long downtime | Existing fallback, extended to `SENT` |
| Ops | Backfill interrupted, or the token revoked midway | Resumable job; status `paused` with a reconnect prompt |
| Quality | The prompt has too many rules, so the model ignores some | Profile rendered compactly (≤ 250 tokens); `style_check` enforces the important ones deterministically |

### 12.1 Cold start and progressive learning

| Eligible sent emails | Source of style | Behaviour |
|---|---|---|
| 0–9 | Org defaults + **onboarding calibration**: pick a tone, greeting and sign-off; optionally paste 1–3 of your own emails; answer 5 "which reply sounds more like you, A or B?" pairs (generated with contrasting formality, length and warmth) | Profile fields have `source: user`; no style examples; generic model voice shaped by the explicit preferences |
| 10–49 | Statistics + a light LLM synthesis of the base profile only; low confidence | Statistics-based ranges are used only where confidence ≥ 0.5; 5 examples per reply (fallback: most recent) |
| 50+ | Full pipeline; context profiles appear once a context has ≥ 15 emails | Normal operation |
| Ongoing | Every new sent email and every edit is evidence | Rebuild at 25 new messages or weekly; proposals from feedback |

The A/B calibration is the fastest way to learn preferences when there is no history. Each
choice becomes an observation with `source: user`, so it counts as explicit preference.

## 13. Evaluation and success metrics

- **Live KPIs**, all computed locally and never sent to LangSmith:
  - **edit rate:** the share of AI drafts sent unedited;
  - **edit size:** normalised edit distance and chrF between draft and final, per context;
  - **rewrite rate.**

  The goal is a falling trend per context. A dashboard card shows it.
- **Offline style evaluation:**
  - **Held-out replies:** 10% of the owner's real replies are held out. For each, the
    system generates a reply to the same incoming email and measures stylometric distance to
    the real reply (z-scored feature vector) plus a pairwise LLM judge ("which is more likely
    written by the author of these 5 samples?").
  - **Runs only on the owner's machine,** and only with explicit consent.
- **CI and LangSmith:** use 3–4 **synthetic personas**, each a generated corpus of about 150
  sent emails with distinct, known styles. Assert that:
  - the bootstrap profile recovers the known traits (greeting, sign-off, formality bucket,
    length range);
  - simulated edit streams lead to the expected proposals and nothing else;
  - the copy guard catches planted fact-leak traps.

  This extends `backend/evals` and keeps the existing rule: no live mail in LangSmith.

## 14. Development phases

Each phase can ship on its own and stays behind `style_settings.enabled`.

| Phase | Scope | Exit criteria |
|---|---|---|
| **S0 Foundations** | Alembic tables: `style_settings`, `sent_messages`, `draft_revisions`, `style_backfill_jobs`. Write a revision on every draft create, edit and regenerate (fixes the overwrite gap). `SENT` incremental sync and draft matching (§4.4). Cleaning library (quotes, forwards, signature) with a large unit-test corpus. Consent and exclusions UI. | Sent mail lands cleaned and linked; every AI draft has an original revision; the cleaning tests pass on Gmail, Outlook, Apple Mail and other-language fixtures |
| **S1 Profile v1** | MailPrint page with "Set it up for me", progress and source badges in AI settings; resumable backfill; stylometrics; map-reduce synthesis with stat verification; `style_profiles` with versions, locks and an editable UI; cold-start calibration (questionnaire + A/B); profile rendered into `generate`; deterministic `style_check` | Synthetic personas recover ≥ 80% of the known traits; replies match the greeting, sign-off and length range; the user can edit and lock fields |
| **S2 Style RAG** | `style_examples` and HNSW; situation and reply embeddings; two-stage retrieval with MMR; few-shot prompt block; redaction; copy guard | Held-out stylometric distance improves over S1 by ≥ 25%; zero fact-leak traps pass in evals |
| **S3 Feedback capture** | `feedback_events`; outcomes for app edits, Gmail edits, rewrites, rejects and regenerates; metrics; dashboard card with edit-rate trends | Every draft outcome is recorded; the KPIs are visible |
| **S4 Learning loop** | `edit_observations` (deterministic + FAST classifier, style vs content); aggregation; promotion thresholds; proposals with risk levels; auto-apply, weekly cap, revert detection and rollback; "What I learned" feed; content edits routed to KB and rule suggestions | Simulated edit streams produce exactly the expected proposals; no change touches a locked field without approval |
| **S5 Contexts & contacts** | `contacts` with inferred relationships; `resolve_context` node; context-delta profiles (≥ 15 messages); per-contact greeting hints; context-aware retrieval boosts; context shown and overridable in the UI | Per-context held-out distance beats the base-only profile; context accuracy ≥ 85% on a labelled synthetic set |
| **S6 Discovery & hardening** | Clustering-based context discovery; profiles per language; separate queues and quota buckets; pgvector scale settings; full "forget me" and disconnect purge; sensitivity screen; verification-ready data-use documentation | Load test: backfill of 10 mailboxes × 3,000 messages without hurting real-time latency; the purge leaves no rows behind |

## 15. Open decisions for the owner

1. **Default auto-apply mode:** `low_risk` (recommended: visible feed and one-click rollback)
   or `off`, where every change needs approval.
2. **Example redaction default:** `cross_recipient` (recommended) or `always`, which is
   safest but loses a little style detail.
3. **Corpus retention:** the 365-day rolling window, or a shorter one.
4. **MailPrint for business facts:** keep facts it notices in sent mail as suggestions only
   (recommended, §1.1 rule 4), or let the owner opt in to auto-adding them to the knowledge
   base.
5. **Personal vs company voice:** for a business mailbox, should the learned personal style
   apply to customer-support replies, or should those keep the company voice from AI settings?
   Recommended: personal style everywhere except contexts the owner marks as "use company
   voice". That is a per-context switch in the profile UI.


## Implementation notes

Where the built system differs from, or makes concrete, the design above.

- **Code:** `backend/app/modules/mailprint/` (one module per concern: `cleaning`,
  `stylometrics`, `profile`, `contexts`, `redaction`, `style_check`, `ingest`, `synthesis`,
  `builder`, `retrieval`, `runtime`, `feedback`, `learning`, `suggestions`, `calibration`,
  `discovery`, `service`); API in `app/api/routes/mailprint.py`; jobs in
  `app/workers/mailprint_jobs.py` and `app/workers/tasks/mailprint.py`; UI in
  `frontend/src/app/(dashboard)/mailprint` and `frontend/src/features/mailprint`.
- **Table names** use the `mailprint_` prefix (`mailprint_settings`, `mailprint_sent_messages`,
  `mailprint_examples`, `mailprint_profiles`, `mailprint_profile_versions`,
  `mailprint_contacts`, `mailprint_feedback_events`, `mailprint_edit_observations`,
  `mailprint_suggestions`, `mailprint_backfill_jobs`) plus `email_draft_revisions`.
  Migration `0005`.
- **Pipeline:** a `personalize` node runs after `classify` (only when a reply will be written).
  `generate` checks the draft with `style_check` and retries once with concrete fixes, keeping
  whichever attempt has fewer issues. Style mismatches are shown as non-blocking validation
  notes; `copied_fact` (a number, date or link copied from an unredacted old email that isn't in
  the knowledge base, rules or the conversation) blocks auto-send.
- **Layering:** stored learned layers (base, then context, per language) → AI-settings
  communication values the owner changed by hand (locked) → values set on the MailPrint page
  (locked, win over AI settings). Values still at their defaults in AI settings are not treated
  as choices.
- **Queues:** all `mailprint.*` tasks run on the `learning` queue, served by the `learner`
  container (concurrency 1), so backfills and builds never delay replies. Beat runs
  `process_feedback` every 15 minutes, `maybe_rebuild` hourly (rebuild after 25 new learnable
  emails or weekly) and `discover` weekly.
- **Feedback outcomes** are recorded once per draft: sent from the app (unedited/edited),
  sent from Gmail (detected when the Gmail draft is gone and the sent text is ≥ 50% similar),
  rewritten (a different reply was sent; the stale Gmail draft is deleted and the draft
  cancelled), rejected and regenerated (with the owner's guidance).
- **Promotion** needs the same edit in ≥ 3 drafts across ≥ 2 conversations in 60 days, ≥ 70%
  consistent, with a 30-day half-life. If ≥ 80% of the evidence is in one context, the change
  applies to that context only. A promoted value that equals the "before" of a change applied in
  the last 14 days is treated as the owner reversing it: the change is undone instead.
- **Cold start:** fewer than 3 usable sent emails sets status `needs_calibration`; the page
  opens on the 5-question quiz (formality, length, greeting, sign-off, energy) and accepts
  pasted samples (stored as source `pasted`).
- **Not built yet:** per-context "use company voice" switch (open decision 5), knowledge-base
  suggestions from content edits (they are offered as AI-settings instructions instead), and
  the synthetic-persona eval suite.
