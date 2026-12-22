# Qwengine telemetry on the existing workstation

14 December 2026. The active Qwengine build exposes health, models and completions. Its request statistics go to the server log. The native metrics route returns 404.

The existing vmagent LLM job now scrapes `127.0.0.1:9847/metrics` every 15 seconds. The GPU job and remote write destination are unchanged. The local deployment setting `AIOBS_LLM_METRICS_TARGET` matches. The Qwengine process and vmagent kept their original PIDs throughout. The only new listener is loopback-only.

## Files and behavior

- `gpu-box/qwengine_metrics.py` is installed as `/opt/aiobs/qwengine_metrics.py` in Ubuntu on WSL. Its systemd unit is `aiobs-model-metrics.service` in `/etc/systemd/system`, enabled with vmagent. On a rebuilt workstation, install these two files and verify the adapter before pointing vmagent at it. The original full deployment script does not copy the adapter.
- The adapter runs as a dynamic, unprivileged user. It reads numeric lifecycle records on demand, verifies model health and identity, and starts counters when it attaches. No request text, response content or request IDs leave the host. A changed PID starts a fresh series of counters. When Qwengine is absent, a supported engine's native Prometheus output can pass through. That path passed a fixture test.
- The private Inference Detail dashboard now reads Qwengine series under their own names. Queue depth, KV cache usage, queue time and inter-token latency have no reliable readings in this build. Missing readings stay blank. The main dashboard and GPU dashboard were unchanged.
- Both private preview and live dashboard rendered at 1920 and 1440 pixels. The two test completions matched the measured six tokens and two requests. All 394 existing tests and five adapter tests passed. No commits or pushes.

## Recovery

The original WSL scrape configuration is backed up on the workstation. Validate any replacement with vmagent's dry run, reload its loopback endpoint and check both targets before removing the adapter. The previous Grafana file is backed up on the VPS. The tested preview was moved out of provisioning. Restoring the previous scrape target while this model is active brings back the original 404.
