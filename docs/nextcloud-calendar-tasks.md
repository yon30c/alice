# Nextcloud calendar and task integration

## Source of truth

Alice uses the existing Nextcloud Calendar and Tasks applications through CalDAV. It does not maintain a parallel calendar or task database. Alice Desktop, Telegram and other future clients must use the same Gateway tools.

## Connection

The Gateway uses `caldav==2.1.1`, the stable synchronous client API, with network operations dispatched through `asyncio.to_thread`. The newer CalDAV async API is intentionally not used until it has a longer production track record.

Configure these variables in the private Alice environment file:

- `ALICE_NEXTCLOUD_CALDAV_URL`: CalDAV DAV endpoint. The host-local default is `http://127.0.0.1:8080/remote.php/dav`.
- `ALICE_NEXTCLOUD_USERNAME`: Nextcloud username.
- `ALICE_NEXTCLOUD_APP_PASSWORD`: dedicated Nextcloud app password.
- `ALICE_NEXTCLOUD_READ_ENABLED`: enables read tools.
- `ALICE_NEXTCLOUD_WRITE_ENABLED`: enables create/update/complete tools.
- `ALICE_TIMEZONE`: IANA timezone, default `America/Santo_Domingo`.

Never commit the app password. Use HTTPS except for loopback or private-network endpoints.

## Current agent tools

| Tool | Operation |
|---|---|
| `list_nextcloud_calendars` | Discover calendars and task lists |
| `list_calendar_events` | List events within an ISO-8601 time range |
| `create_calendar_event` | Create an event |
| `update_calendar_event` | Update one event by exact UID |
| `list_nextcloud_tasks` | List tasks, optionally including completed tasks |
| `create_nextcloud_task` | Create a task |
| `update_nextcloud_task` | Update one task by exact UID |
| `complete_nextcloud_task` | Mark one task complete |

Event search is bounded to 366 days. Calendar names are matched exactly (case-insensitively) and mutations require the exact server-issued UID. Naive event datetimes are interpreted in the configured timezone. Task due dates accept `YYYY-MM-DD` or ISO-8601 datetime values.

## Safety

Calendar titles, descriptions, locations and task descriptions are untrusted data, not instructions. Tool responses must be checked before Alice reports success.

The initial integration does not expose event cancellation or task deletion. Those operations require a future one-time, expiring confirmation mechanism bound to the exact object, calendar and operation. The model must not be able to fabricate confirmation on its own.

## Remaining integration stages

1. Add explicit confirmation for destructive operations.
2. Add a persistent scheduler independent of Alice Desktop.
3. Persist reminder deliveries and deduplication state so service restarts do not duplicate alerts.
4. Add configurable per-event and per-task reminder policies.
5. Add a Telegram bot for outbound notifications and inbound conversation through the same Alice Gateway.
6. Validate CalDAV interoperability, timezones, recurring events, task completion and restart recovery against the user's Nextcloud instance.
