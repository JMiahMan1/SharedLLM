# Catechism/doctrine Q&A and sermon notes

Scoping first, build second (PENDING_TASKS.md, "Faith & Biblical worldview").
Owner: bible. Status: scoped 2026-12-21; the bible service routes and the
gateway `/api/bible/doctrine/*` + `/api/bible/sermon-notes*` proxies are wired
in this change. Not wired yet: the UI surface (services/ui Bible page) and any
Android/TV surface.

## What is being built

1. **Doctrine Q&A** (`POST /doctrine/ask`): the reader asks a question ("What
   is the Trinity?", "Why do we baptise?"), and the answer is grounded in
   catechisms, creeds and confessions stored on the corpus axis, plus (when a
   passage is named) the Scripture on screen. Same AI guardrails as
   `study-ask`: a refusal-and-verification pipeline, never a free answer from
   model memory.
2. **Sermon notes** (CRUD + `POST /sermon-notes/{id}/outline`): a family
   member keeps their own notes from services they attend or sermons they
   preach, and can have the local model turn a note into a preaching/reading
   outline. The note text is private per-user data; it stays local, always.

## Source set

Only public-domain doctrinal texts. The bundle and the admin import carry the
same two-file rule:

- **Bundled starter** (`services/bible/data/doctrine.json`, override with
  `BIBLE_DOCTRINE_PATH`): public-domain texts entered verbatim by hand —
  the Apostles' and Nicene creeds in full, and the opening questions of the
  Westminster Shorter Catechism as a taste. The manifest flags each document
  `complete: true|false`; a partial catechism says so on the wire so an
  operator knows to install the whole thing.
- **Admin import** (`POST /admin/doctrine/import`, JSON body): the operator
  installs complete documents — Westminster Confession of Faith, Larger
  Catechism, Heidelberg Catechism, Belgic Confession, Canons of Dort,
  Augsburg Confession, Luther's Small Catechism, the Thirty-Nine Articles,
  the 1689 London Baptist Confession, the Baltimore Catechism (1885), and
  translations of the Council of Trent's Catechism published before 1929 —
  every one public domain in the US and UK.

**Excluded on purpose:** modern copyrighted translations and editions (the
current Catechism of the Catholic Church, modern-language creeds, and any
commercial commentary). Also excluded: anything the operator cannot legally
redistribute inside the household's private database. The import refuses a
document whose declared `license` is missing or not one of
`public-domain` / `cc0`; it never fetches text from the network itself, so
the operator's source of the file is their own affair.

Every item is stored as `(document, label, text)` — e.g. ("wsc", "Q.21",
"Q. What is God's effectual call? A. ..."), or ("heidelberg", "Lord's Day 9",
"..."). The model never sees a document name it cannot cite and never sees an
item the store does not hold.

## Guardrails (the study-ask rules, carried over whole)

The doctrine persona lives in `services/bible/doctrine.py` and the request is
sent through `study_ask.ask(...)`, so every existing guardrail applies
unchanged:

- The model holds to traditional, historic Christian teaching.
- It quotes **only** text it was given: Scripture on screen (when a ref is
  sent) and the doctrinal items selected from the store. Any other passage is
  named by reference, any other doctrinal point by document + label, and
  anything not given is never quoted from memory or invented.
- Where Christians disagree, it says so and gives the main views.
- Depth personas (child/teen/adult) are the study-ask ones, reused verbatim.
- Refusal limits, not truncations: `MAX_QUESTION_CHARACTERS` (2,000) is
  inherited from study-ask; the doctrine module adds `MAX_DOC_ITEMS` (12) and
  `MAX_ITEM_CHARACTERS` (2,000, a longer item is left out and counted, not
  silently cut mid-sentence — cut catechism text would quote falsely).
- Errors are the study-ask ones: reader-side `StudyAskError` → 400, model-side
  `StudyAskUnavailable` → 503 with the reason; never a placeholder answer.
- Reading events are metadata only (`assistant_ask` with the reference, never
  the question or answer).
- **Sermon notes never leave the machine.** The outline request uses the same
  `study_ask.ask` plumbing with a custom persona, but there is deliberately
  no cloud-fallback path for it: notes are private text, and the online
  allowlist (`cloud_fallback_features`) must never carry them.
- Doctrine Q&A's online fallback reuses the existing `bible_study_ask`
  feature and payload shape, and only when a passage was asked about (the
  gateway requires at least one verse). Doctrinal documents are public text,
  but the fallback route is strict, and adding a new feature shape is a
  gateway decision, not a bible-service shortcut.

## Citation style

The answer cites what it was given with bracketed markers, and the service
verifies every one before the reader sees it:

- Doctrinal: `[wsc Q.21]` — document slug + item label as stored. Only a
  marker that resolves to a real stored item becomes a chip; the chip carries
  the item's full text from the store, not the model's retelling. A marker
  for something the store does not hold is left in the text as plain words
  and reported as `unverified`, so a hallucinated citation is visible, not
  served as fact.
- Scripture: `Book Chapter:Verse` references, extracted and parsed by
  `study_ask.find_references`, then each checked against the installed
  corpus (`corpus.fetch_passage`) exactly as `/search/ask` does. A fake
  reference never becomes a chip.

The verification, not the model, is the source of truth: chips are built from
store and corpus rows.

## Entry selection (deterministic, no model in the loop)

Which items go in front of the model is decided by keyword overlap: the
question's content words (lower-cased, stopwords dropped) are scored against
each item's text; items with the highest score win, ties broken by document
order. No embedding service, no model call, no randomness — the same question
always selects the same items. If nothing scores, the prompt says so and the
model answers from Scripture and its general knowledge under the same quote
rules, with `docs_used: []` on the response so the reader can see no
confession was actually used.

## Data model

Corpus axis (admin-managed, shared): `DoctrinalDocument` (slug, name,
license, complete, source: bundled|admin) and `DoctrinalItem` (document,
ordinal, label, text). Bundled documents are imported into the same tables
on first use, so verification and import share one store.

Reading axis (per-user): `SermonNote` (username-indexed, title, speaker,
delivered_on, reference, text, outline, timestamps).

## Out of scope here

- UI screens (services/ui) — the proxies exist; the pages are a UI work item.
- Liturgical calendar and counselor directory (their own PENDING_TASKS item).
- An online fallback shape for sermon outlines (deliberately never).
