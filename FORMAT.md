# The export format (v1)

The iPhone app writes to its iCloud Drive folder, `Documents/`:

- `v1/<day>-<number>.jsonl.deflate`: JSON lines, raw deflate (`zlib.decompress(data, -15)`). A day's file grows during the day; an earlier day's file never changes. Read the files in name order.
- `status.json`: the phone's last sync (`last_sync`, Unix seconds), record count, time zone, errors by type, and Health characteristics. `limited_since` (Unix seconds) is present when the person shares only part of their history with the app (iOS 27, "Past 30 Days"); a reader must then say that the record is partial.

Chunks can arrive before the first export finishes. A reader can import them as they arrive. Until `status.json` has a valid `last_sync`, the Mac cannot confirm a completed export. If a read fails, `errors` describes the failure and `last_sync` keeps the previous successful time or is absent if no export has finished yet.

A reader keeps one row per `id`. Reading a file twice changes nothing.

## Lines

| `k` | What it is | Fields |
|---|---|---|
| `q` | one quantity sample | `t` Health type, `id`, `s` and `e` (start and end, Unix seconds), `v` value, `u` unit, `src` and `srcName` (the app or device that wrote it), `dev`, `m` metadata. A sample that holds many values adds `n`, `min`, `max` and `series` (`[time, value]`). |
| `c` | one category sample (sleep stage, mindful session, symptom) | as `q`; `v` is Health's category value |
| `w` | one workout | `activity`, `duration` (seconds), `stats` by Health type (`sum`, `avg`, `min`, `max`, `u`), `events`, `activities`, `m` |
| `route` | the GPS route of a workout | `points`: `[time, lat, lon, altitude, speed, accuracy]` |
| `mind` | a State of Mind entry | `kind`, `valence`, `labels`, `associations` |
| `ecg` | an ECG summary (no voltages) | `classification`, `avgHeartRate`, `hz`, `n` |
| `rings` | one day of Activity rings; its `id` is the date | `day`, `moveKcal`, `moveGoalKcal`, `exerciseMin`, `exerciseGoalMin`, `standHours`, `standGoalHours` |
| `del` | a record deleted on the phone | `id`. The id stays deleted even if its record arrives later. |
| `days` | starts a run of day totals for one type | `t`, `from`, `to` (dates). The reader drops this type's totals in the range, then takes the `day` lines that follow. |
| `day` | Health's own total for one day of one quantity type | `t`, `day`, and `sum` (a type that adds up) or `avg`, `min`, `max` (one that does not), `u` |

## Why `day` exists

Several devices record the same activity. When a watch, a phone and a ring each count the same walking, a sum of the raw step samples is about three times the true number. Only Health knows which source counts for which minute. So the phone asks Health for each day's statistics (`HKStatisticsCollectionQuery`, the numbers the Health app shows) and writes them as `day` lines. After new or deleted records of a type, the phone asks again from the earliest day that changed and writes the range again.

A reader must use `day` lines for any daily number, and raw samples for a value at a time of day or for one source's own numbers.

## Units

A unit comes from the quantity type (Health names it) and never from the phone's region: lengths are `m`, body mass `kg`, energy `kcal`, temperature `degC`, speed `m/s`, volume `mL`. A percent is a 0-1 fraction. Every line that has a value carries its unit.

## Gaps

The phone keeps one anchor (HealthKit's bookmark) per type and asks for everything after it, so a gap of an hour or a month fills the same way. An anchor moves only after its lines are in a file. After a change to what a line holds, the app raises `Sync.revision`: each phone then drops its anchors and files and exports again from the start, and a reader replaces each record by its id.

Not in the export: clinical records (a separate Apple entitlement), medications and vision prescriptions (iOS asks for each object), ECG voltages, heartbeat series, audiograms.
