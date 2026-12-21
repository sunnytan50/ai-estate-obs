# AI Estate reporting day and Astra midnight tests

The owner selected Asia/Dubai for the dashboard and existing Mac collector. The dashboard and Today calculation now use Dubai midnight. The standalone collector sets its own process time zone before loading state. Leave Tokscale scanner.bucketTimezone at Asia/Dubai. No OS, browser or schedule setting was changed.

Astra 6.3 speed and daily value now use the same request date as the installed Tokscale 4.14 parser. A turn starts the first request. The prior distinct token event starts the next. Keep using the completion timestamp for diagnostic tags. Recheck this behavior when upgrading Tokscale. Only the provisional previous day is eligible for the extra Astra speed refresh.

Version 44 is live. Both preview and live dashboard passed the 1440 and 1920 checks from different browser zones. All seven lanes healthy. The full suite passed 394 tests. The 735-case synthetic settings matrix and the 12,000-event replay passed. Both Dubai days and the seven-day and month-to-date views reconciled for Astra tokens and API value. Frozen ledger records remained identical. No full backfill.

Historical window limitation: custom ranges with an endpoint between about 00:00 and 00:40 Dubai on 12 Dec can use a pre-fix intraday sample. Use the complete day for that transition. The fixed open-day endpoint is correct. The live fixes are local relative to e69673d. Leave the unrelated plist and older handoff separate.
