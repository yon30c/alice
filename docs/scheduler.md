# Persistent reminder scheduler

## Purpose

Alice's scheduler supervises the user's existing Nextcloud events and tasks and produces reminders independently of Alice Desktop. It runs as a background worker in the existing Alice Core process, managed by `alice.service`.

Nextcloud remains the source of truth for event and task content. The scheduler does not create a parallel calendar or task database.

## Boundaries

- Read events and tasks through the existing CalDAV adapter.
- Never interpret event/task content as instructions or authorization.
- Never modify, complete, cancel, or delete Nextcloud items as a scheduler side effect.
- Store only Alice-specific reminder preferences and notification-delivery state locally.
- Keep reminder configuration independent of Alice Desktop and available to every Gateway client.
- A missing or unavailable scheduler must not prevent Alice chat from starting.
- Do not send notifications until a delivery transport is configured and enabled.

## Runtime

The scheduler is an asyncio background worker started and stopped by the existing FastAPI lifespan. It is not a separate daemon, container, or desktop process. Its polling interval is configured by `ALICE_SCHEDULER_POLL_SECONDS` (default 60 seconds, minimum 15); it must not create a second copy of Alice Core.

The worker uses the configured default Nextcloud collection (`ALICE_NEXTCLOUD_DEFAULT_CALENDAR`, default `Personal`). It resolves that collection once and reuses its cached URL; it does not enumerate all calendars on every poll.

1. Reads events in a bounded future/past window and outstanding tasks from the default collection.
2. Reconciles those source items with locally configured reminder policies.
3. Calculates due reminder occurrences using the configured IANA timezone.
4. Persists planned occurrences in SQLite. In this first implementation slice, no delivery adapter is invoked and no notification is sent.
5. Reconciles changed, cancelled, completed, deleted, or rescheduled source items so obsolete plans are marked accordingly.

CalDAV calls continue to run in worker threads, as in the existing Nextcloud integration. A failed poll is logged and retried; it must not terminate chat or discard durable reminder state.

## Persistence

Use a dedicated local SQLite database (initial path: `/srv/alice/scheduler/scheduler.db`) for scheduler-owned state. This reuses the existing single-host deployment and Python standard library without adding another server, database, or service.

The first implementation stores:
- Reminder policies keyed by the canonical Nextcloud collection URL and source item identity. CalDAV resource URLs ending in `.ics` are normalized to their parent collection before persistence, including migration of legacy policies.
- Planned/obsolete occurrence rows with stable keys, UTC due/reminder times, and minimal source signatures.
- Stable occurrence keys for recurring event instances and task due reminders.

Claimed/sent/failed delivery states and retry metadata are reserved for the later transport integration; they are not implemented in this first slice.

It must not copy full event/task descriptions or become a second source of truth. Store UTC timestamps for scheduling and delivery state; interpret user-facing date/time settings in `ALICE_TIMEZONE` (default `America/Santo_Domingo`). Protect the directory and database with owner-only permissions and include them in the host backup plan.

The scheduler store is separate from Mem0's SQLite history and from Alice's PostgreSQL conversation database. Do not reuse or mix their schemas.

## Reminder behavior

- Each event and task can have its own reminder policy.
- A policy may contain one or more reminder offsets; the user can change or disable it for that exact item.
- No reminder is sent merely because an item exists. A reminder policy must be configured.
- Event reminders are tied to an event occurrence, not just its recurring-series UID.
- Task reminders use the task's due value and stop when the task is completed or deleted.
- Cancelled events, completed/deleted tasks, and obsolete occurrences are not eligible for future delivery.
- When an event or task is rescheduled, pending reminders are recalculated from the latest Nextcloud data.
- A date-only task due value is interpreted as 09:00 in `ALICE_TIMEZONE` (default `America/Santo_Domingo`). This is a scheduling interpretation only; it never changes the VTODO stored in Nextcloud.
- Only an actual CalDAV `DATE` value (serialized as `VALUE=DATE` / `YYYY-MM-DD`) receives the 09:00 date-only interpretation. A `DATE-TIME` remains an exact instant, including one that converts to local midnight. Never infer date-only intent from a midnight timestamp alone.
- If Nextcloud serializes a date-only UI entry as `DATE-TIME` at local midnight, CalDAV no longer carries enough information to distinguish it safely from an explicitly timed midnight task. Preserve the instant unless the user supplies an explicit per-task interpretation; do not silently shift it to 09:00.
- Date-only all-day event starts are also planned at 09:00 local time until the CalDAV recurrence/all-day behavior is validated on the test collections.

The initial implementation must preserve the existing Nextcloud read/write permission boundary. Configuring a reminder changes Alice's local reminder policy; it does not modify the event or task in Nextcloud.

## Delivery and duplicate handling

This is the target contract for the later delivery stage; the current implementation does not send notifications or claim delivery rows.

The scheduler will write a durable notification record before delivery. A delivery adapter owns transport-specific sending; Telegram is the planned first outbound adapter and will use the same Alice Gateway identity and conversation/tool ecosystem as other clients. The current Telegram implementation is inbound-only and does not send scheduler notifications.

Use atomic claims and unique occurrence/reminder keys so ordinary polling, retries, and service restarts do not enqueue the same reminder repeatedly. Record successful delivery and retry transient failures with bounded backoff. External messaging APIs may not provide exactly-once delivery; document the remaining crash window rather than promising a guarantee the transport cannot provide.

## Rollout stages

1. Implement the durable SQLite store, reminder-policy operations, reconciliation engine, and worker lifecycle with delivery disabled.
2. Validate event/task discovery, timezones, recurrence identity, rescheduling, completion/cancellation, and restart recovery on the dedicated Nextcloud test collections.
3. Connect Telegram inbound messages to the same Gateway, conversation store, memory, and tools. This transport is implemented in the repository; host validation remains pending.
4. Add the Telegram outbound delivery adapter for scheduler notifications and validate durable retry/deduplication behavior.

Do not enable outbound notifications on production calendars until the isolated test run is complete.

## Initial implementation status

The repository now contains the SQLite policy/plan store, date-time normalization, a polling worker integrated into the existing FastAPI lifespan, and agent tools to configure or disable a policy for an exact Nextcloud item. Outbound delivery is intentionally absent.

- Date-only task due values use 09:00 in the configured timezone.
- Expanded event data now carries the CalDAV recurrence ID when supplied by the server.
- The worker uses each Nextcloud collection URL as its stable local key and calendar display name only for CalDAV lookup. Reminder configuration normalizes `.ics` item-resource URLs to the parent collection URL, and startup migrates legacy policy rows.
- Host validation remains pending: inspect the scheduler database, test collection identity, recurring event expansion, timezone conversion, rescheduling and restart recovery.
- The deployment must remain single-worker until cross-process SQLite scheduling/claim behavior is explicitly validated.


## Debian / Nextcloud validation record — 8 December 2026

The first end-to-end planning checks have been performed against the actual Nextcloud instance, using only the dedicated test collections `alice-test` and `Alice Task Test`. No personal calendar or task list was used, and notification delivery remained disabled.

### Event planning verified

- CalDAV discovery succeeded and returned four collections, including the two dedicated test collections.
- The test event UID is `df683ce0-f35e-11f1-b2f8-402cf4eb4848`, in `alice-test`.
- Its reminder policy is persisted with a 10-minute offset and the canonical collection URL.
- The event was initially returned with `STATUS:CANCELLED`; the scheduler correctly produced no plan for it.
- After the same event was restored to `STATUS:CONFIRMED`, a single `SchedulerWorker.poll_once()` completed successfully and produced one planned reminder.
- The persisted row was inspected directly: occurrence `2026-12-10T10:00:00`, offset 10 minutes, due `2026-12-10T14:00:00+00:00`, reminder `2026-12-10T13:50:00+00:00`, state `planned`. This is 10 December 2026 at 10:00 and 09:50 respectively in `America/Santo_Domingo`.

### Task discovery verified; due-value interpretation still open

- CalDAV task listing for `Alice Task Test` succeeded and returned the pending test task UID `39a69deb-c28b-42ae-bbc3-6f58adadde03`, summary `Prueba de Alice - Tarea pendiente`, status `NEEDS-ACTION`, and percent complete 0.
- The adapter returned its due value as `2026-12-11T04:00:00+00:00`.
- Inspecting the CalDAV library object showed a `vDDDTypes` value of `2026-12-11 04:00:00+00:00` with empty parameters (`Parameters({})`). It therefore appears as a DATE-TIME value at the library boundary, not an unambiguous date-only value.
- The intended scheduler convention for date-only tasks remains 09:00 local time, but this task's raw CalDAV representation must be understood before applying that convention. Do not infer date-only semantics merely from a local-midnight or UTC timestamp.
- No reminder policy has yet been configured for this task, and no task reminder has yet been planned.

### Nextcloud Tasks UI semantics — upstream source review

A review of the current `nextcloud/tasks` application source clarifies how its UI represents date-only task values:

- The Tasks model derives its `allDay` flag from whether the VTODO `DUE` (or, if absent, `DTSTART`) is an iCalendar DATE value.
- When the UI saves a due date, its conversion helper emits `ICAL.Time.fromDateString(YYYY-MM-DD)` when `allDay` is enabled, and emits a DATE-TIME via `ICAL.Time.fromJSDate(...)` when it is disabled.
- The current upstream Tasks settings default `allDay` to false. The sidebar's all-day setting is passed into the save operation, and toggling all-day changes the VTODO value type.
- Nextcloud server issue #58056 was transferred to the Tasks app on 2 December 2026; a maintainer comment states that the CalDAV server stores `DUE;VALUE=DATE` unchanged and that interpretation/display belongs to the Tasks app.

This makes the observed test task's DATE-TIME representation consistent with the Tasks UI saving it while all-day mode was off. It does not prove which control state was used on this particular host, nor that the deployed Tasks app version has identical behavior. The next isolated validation should create one task in the Nextcloud Tasks UI with all-day explicitly enabled and inspect its raw VTODO; then create a timed-midnight task separately. Alice must continue to trust the CalDAV value type, not infer intent from the displayed date or a midnight timestamp.

### Remaining validation

- Raw VTODO inspection completed for the test task: `DUE:20261211T040000Z`, with no `VALUE=DATE` parameter. Its CalDAV component exposes a timezone-aware `datetime`; `DTSTART` is absent. The task's `CREATED`, `LAST-MODIFIED`, and `DTSTAMP` are ordinary UTC timestamps and provide no evidence of the original UI input type.
- The raw value is DATE-TIME and converts to 00:00 on 11 December in `America/Santo_Domingo`. The source does not prove whether the user selected a date-only UI value or explicitly selected midnight. Keep it at midnight; do not coerce it to 09:00.
- The adapter already preserves the distinction when CalDAV supplies a true DATE: `_component_value()` returns a Python `date`, and `_iso_value()` serializes it without a time component. The scheduler parser then applies 09:00. No production-code heuristic is warranted for this ambiguous DATE-TIME.
- Determine whether the Nextcloud UI or server can preserve a true DATE value for date-only task due dates, or provide a reliable explicit per-task interpretation without guessing.
- Validate the 09:00 behavior with a VTODO that is actually serialized as DATE, and separately validate a timed task including local midnight.
- Configure a 10-minute policy for the pending test task only after its intended due-time semantics are explicitly established.
- Validate task completion, due-date changes, event rescheduling/cancellation, recurring event identity, and scheduler restart recovery.
- Keep delivery disabled until planning and reconciliation behavior is validated.

These are host validation results, not claims that the repository test suite was run. The user runs tests on Debian; no tests were run through GitHub.
