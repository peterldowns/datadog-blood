# Agent setup and delivery

Install [Datadog Agent 7](https://docs.datadoghq.com/agent/) on the same host or in a trusted sidecar. Configure the Agent's API key and site using your secret manager. Keep credentials out of application variables, images, log records, examples and source control. An application needs only the Agent addresses and its own telemetry identity.

## An isolated smoke test

Use a dedicated Agent configuration for the example. Both programs in `examples/` fix their service, source and environment. A shared production Agent can add host tags and report its own checks. To keep this traffic separate, give the test Agent a dedicated hostname and environment too. The following Agent settings are intended for that dedicated instance.

```yaml
hostname: bloodlang-sdk-smoke
env: bloodlang-sdk-sandbox
bind_host: 127.0.0.1
dogstatsd_port: 8125
apm_config:
  enabled: true
  receiver_port: 8126
logs_enabled: true
```

For a host installation, configure a file input in `conf.d/bloodlang.d/conf.yaml` under the Agent configuration directory. Create the file first and give the Agent read and directory traversal permissions. For containerized services, use [container collection](https://docs.datadoghq.com/containers/docker/log/) and set the same service and source on the collector. Use one collector per stream to avoid duplicates.

```yaml
logs:
  - type: file
    path: /var/log/bloodlang/smoke.jsonl
    service: bloodlang-sdk-smoke
    source: bloodlang-sdk-smoke
    tags:
      - env:bloodlang-sdk-sandbox
      - version:0.1.0
```

Restart the dedicated Agent after configuration changes. Use `datadog-agent status` to check that APM, DogStatsD and log collection are enabled. The Agent must be able to reach your Datadog site.

```sh
mkdir -p build
blood build example.main -o build/smoke
./build/smoke >> /var/log/bloodlang/smoke.jsonl
```

Use a short time window and these filters. Allow time for the Agent to flush. Search live data first if your organization has indexing exclusions or sampling rules.

| Product | What to check |
| --- | --- |
| Trace Explorer | `env:bloodlang-sdk-sandbox service:bloodlang-sdk-smoke`. Open `GET /basket` and look for `postgres.query`, `http.client` and `worker.request`. The root includes the `basket.loaded` event. |
| Log Explorer | `env:bloodlang-sdk-sandbox source:bloodlang-sdk-smoke service:bloodlang-sdk-smoke`. The `Synthetic basket read` record should link to the request trace. |
| Metrics Explorer | `sum:bloodlang_sdk_smoke.requests{env:bloodlang-sdk-sandbox,source:bloodlang-sdk-smoke}.as_count()`. Check `bloodlang_sdk_smoke.request_ms.avg` and the `bloodlang_sdk_smoke.runtime.blood.*` gauges too. |
| Event Explorer | Search for `Blood SDK smoke` with the sandbox environment and source. |
| Service checks | Look for `bloodlang_sdk_smoke.ready` with status OK and the sandbox tags. |

These tests can create billable telemetry, including custom metrics. For a local-only check, run `python tests/wire.py` as described in the [README](../README.md#verify-without-datadog). That receiver binds ephemeral loopback ports and never forwards observations.

## Application settings

`datadog.Client.start(config)?` uses the supplied settings. `datadog.Client.from_env()?` loads the following variables, validates the result and resolves hostnames. To combine the two, obtain `datadog.Config.from_env()?`, change fields and pass it to `Client.start`. DNS is resolved at startup, outside the HTTP timeout. Recreate the client to pick up changes. Literal addresses skip DNS.

| Variable | Config field | Default and behavior |
| --- | --- | --- |
| `DD_SERVICE` | `service` | `blood` |
| `DD_ENV` | `env` | Omitted unless supplied |
| `DD_VERSION` | `version` | Omitted unless supplied |
| `DD_SOURCE` | `source` | `blood`. Library-specific source for events, log JSON and tags. Set the log collector source too. |
| `DD_TAGS` | `tags` | Empty. Comma-delimited tags, or space-delimited if there are no commas. Use `team:checkout,region:east`. |
| `DD_AGENT_HOST` | `agent_host` | `127.0.0.1`. A hostname, IPv4 or IPv6 address. Prefers IPv4 for dual-stack DNS names. |
| `DD_TRACE_AGENT_PORT` | `trace_port` | `8126` |
| `DD_DOGSTATSD_PORT` | `stats_port` | `8125` |
| `DD_TRACE_AGENT_URL` | `trace_url` | Overrides host and port for APM. Example `http://[::1]:8126`. |
| `DD_DOGSTATSD_URL` | `stats_url` | Overrides host and port for metrics, events and checks. Example `udp://127.0.0.1:8125`. |
| `DD_TRACE_ENABLED` | `trace_enabled` | `true`. Accepts true/false and 1/0. False disables trace export and automatic `std.Log` span recording. Manual spans remain available for local inspection. |
| `DD_TRACE_SAMPLE_RATE` | `sample_rate` | `1.0`. Fixed head sampling rate, inclusive range 0 through 1. Remote priorities take precedence. |

Endpoint URLs accept only the displayed schemes, a host, an optional port and an optional trailing slash. No credentials, paths, query strings, fragments, TLS or Unix sockets. The SDK does not follow redirects. Keep unencrypted Agent traffic inside the trusted network boundary. Never expose the receiver ports publicly.

`Config` also accepts `namespace_prefix` (literal metric prefix), `timeout_ms` (2000 by default, 1 to 600000), `max_spans` (1000 per trace), `max_traces` (100 active plus ready in the standard recorder, also the maximum per batch), `max_packets` (64) and `max_packet_bytes` (1432). Keep names and tags low cardinality. Service, environment, source and version are reserved. Do not repeat them in `DD_TAGS`. The library rejects invalid settings instead of silently falling back to other endpoints.

## Delivery and error handling

- **APM** sends one HTTP request per batch. A single deadline covers connect, write and reading up to 16 KiB of response headers. A complete 2xx header indicates Agent acceptance. The SDK ignores response bodies and rejects encoded payloads above 10 MB. The Agent calculates APM statistics from submitted traces, including rejected sampling priorities. Sending alone does not guarantee indexing.
- **DogStatsD** emits one UDP datagram per packet. The client removes packets the local kernel accepted. It retains the unsent suffix on failure. Packet loss after submission is undetectable. See [batch limits](stats.md#delivery-and-failure-handling).
- **Logs** use stdout or a custom sink. Check the Agent's file position, collector source, permissions, JSON parsing and exclusion rules if logs are missing. See [log correlation](logs.md).
- **Shutdown** requires flushing any pending metrics and trace batches, including traces in the scoped recorder. There are no persistent sockets or global shutdown hooks.

| Error | Suggested action |
| --- | --- |
| `Invalid { detail }` | Correct the input or finish all spans. Split oversized batches. |
| `Full` | Flush a full batch before retrying an observation. Reduce per-trace detail when a span, event or link limit is reached. |
| `Closed` | Avoid mutating or finishing an already completed span. |
| `Http { status }` | Inspect Agent status. Investigate 4xx responses, rate-limit on 429 and consider bounded backoff on 5xx. |
| `Transport { detail }` | Check DNS, bind addresses, timeouts and local socket access. A timeout after writing can leave delivery uncertain. |

The SDK does not automatically retry ambiguous sends. `client.send_trace(trace)?` and `client.send_traces(batch)?` borrow the data. `client.flush_traces(mut batch)?` clears a vector only on success, including disabled export. Retain it if an explicit retry is appropriate. Consider the cost of duplicate submissions. Never put application secrets, raw customer data or unfiltered HTTP headers in telemetry.

Protocol references include [Datadog Agent APM](https://docs.datadoghq.com/tracing/trace_collection/automatic_instrumentation/), [DogStatsD](https://docs.datadoghq.com/developers/dogstatsd/datagram_shell/), [the Go transport](https://github.com/DataDog/dd-trace-go/blob/aec0aaa4c3c353fd87afdcfb741b54f3045b30b4/ddtrace/tracer/transport.go) and [log collection](https://docs.datadoghq.com/logs/log_collection/).
