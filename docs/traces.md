# Traces and spans

Use one `datadog.Trace` per request or job. The local root has index `0` and every call to `child` returns a stable index in that trace. Keep these indices local. To cross task or process boundaries, pass a [context](propagation.md).

## Instrument a request

This example builds the wire payload without a network connection. To deliver it with the library, pass the finished trace to `client.send_trace(trace)?`. The client handles encoding.

```blood
pub fn record_request(config: datadog.Config) -> Vec<u8>
    needs { std.sys.Clock, std.sys.Random } fails { datadog.Error } {
    let trace = datadog.Trace.start(config, "http.request")?
    trace.tag(0, "component", "checkout")?

    let lookup = trace.child(0, "postgres.query")?
    trace.sql(lookup, "postgresql", "SELECT total FROM carts WHERE id = ?")?
    // Run the lookup here.
    trace.metric(lookup, "db.row_count", 1.0)?
    trace.finish(lookup)?

    trace.event(0, "cart.loaded")?
    trace.http(0, "GET", "/carts/:id", 200)?
    trace.finish()?
    trace.payload()?
}
```

Use a stable operation name such as `postgres.query`. Group requests by route template and use parameterized statements. The library does no redaction of SQL, tags, errors, stacks or event fields. Avoid secrets, personal data and unbounded resource names.

Each span records a Unix start time and measures elapsed time using the monotonic clock. If a timer already measured the work, call `finish_timed(index, unix_start_ns, duration_ns)` in place of `finish`. Both values must fit together in the nonnegative signed 64-bit nanosecond range.

## Annotate work

| Call | Effect |
| --- | --- |
| `trace.resource(i, name)?` | Change the resource label from its initial operation name. |
| `trace.service(i, name)?` | Override the configured service for this span and future descendants. |
| `trace.span_type(i, name)?` | Set a Datadog type such as `cache`, `worker` or `custom`. |
| `trace.tag(i, key, text)?` | Add or replace a string tag in `meta`. |
| `trace.metric(i, key, number)?` | Attach a finite float to this span. Use [DogStatsD](stats.md) for standalone metrics. |
| `trace.error(i, kind, message, stack)?` | Mark the span failed and set `error.type`, `error.msg` and optional `error.stack`. |
| `trace.http(i, method, route, status)?` | Set HTTP server tags, resource and type. Flag 5xx responses. Pass `false` as the last argument for clients, where 4xx and 5xx count as errors. |
| `trace.sql(i, system, statement)?` | Set the resource, database system, SQL type and client kind. |
| `trace.span(i)?` | Copy the span for inspection, including IDs, timings, tags and metrics. The copy cannot change the recorded span. |

String and numeric attributes with the same key replace one another. The `_dd.` prefix, `_sampling_priority_v1` and the unified keys `service`, `env`, `source` and `version` are reserved. Use `trace.service` to set a service explicitly. Set a failure on each span where it is relevant. For example, a failed attempt followed by a successful retry can leave the parent successful.

### Events and links

Use `trace.event(i, name)?` for a timestamped milestone or add a third argument of type `Map<str, str>` for text fields. To specify a Unix nanosecond timestamp and richer types, use `event_at`.

```blood
let fields: Map<str, datadog.EventValue> = Map.new()
fields.insert("attempt", .Int(2))
fields.insert("retryable", .Bool(true))
fields.insert("wait_ms", .Float(2.5))
fields.insert("regions", .Strings(["east", "west"]))
trace.event_at(0, "retry", std.sys.Clock.wall().ns, fields)?
```

Scalar variants are `Text`, `Bool`, `Int` and `Float`. Homogeneous arrays use `Strings`, `Bools`, `Ints` and `Floats`. For fan-in, call `trace.link(i, other_context)?` once per causal input. An optional third argument of type `Map<str, str>` describes that link. Links preserve the current span's parent. Native `span_events` and `span_links` require an Agent version supporting those fields. Older Agents may ignore them.

## Continue a distributed trace

```blood
let trace = match datadog.extract(request_headers) {
    .Some(parent) => datadog.Trace.resume(config, "http.request", parent)?
    .None => datadog.Trace.start(config, "http.request")?
}
let outbound = trace.child(0, "http.client")?
let headers = trace.context(outbound)?.inject()
// Attach headers to the outgoing request.
trace.finish(outbound)?
trace.finish()?
```

The context carries the high and low trace ID, current span ID, sampling priority, origin, propagated tags and baggage. The local root adds the high 64 bits in `_dd.p.tid`. Baggage stays out of the span's tags unless explicitly copied. Incoming headers can contain untrusted values. Restart the trace at an untrusted boundary if callers must not influence sampling or trace identity.

## Sampling and export

At the default sample rate of `1.0`, new traces start with automatic keep priority. A lower configured rate applies the [Datadog Knuth hash](https://github.com/DataDog/dd-trace-go/blob/main/ddtrace/tracer/sampler.go) to the low 64 bits of the trace ID. The decision is consistent for the entire trace. Resumed traces inherit the remote priority. If a W3C parent has an all-zero low trace ID, the v0.4 transport cannot represent it as a parent. The library starts a fresh trace, copies baggage and records a link to the original context. To force a decision, call `trace.keep()?` or `trace.keep(false)?` before propagating any context. A context already handed out is a snapshot.

| Priority | Decision |
| --- | --- |
| -1 | User reject |
| 0 | Automatic reject |
| 1 | Automatic keep |
| 2 | User keep |

The Agent receives rejected traces too so that it can compute APM statistics. This client does not adjust rates from Agent response bodies. The Agent controls final ingestion.

Each span must finish exactly once. Trying to mutate a finished span or start a new child under it returns `Error.Closed`. Already started children can finish after their parent. Exceeding `config.max_spans` (including the root), 128 events or 128 links per span, or 128 fields per event or link returns `Error.Full`. Unknown span indices and attempts to export open spans return `Error.Invalid`.

`trace.payload()?` encodes one complete trace as a v0.4 MessagePack batch. Use `datadog.trace_payload(traces)?` to encode multiple complete traces together. Both leave the original data untouched. Re-sending the same batch can duplicate telemetry.
