# Distributed tracing

On entry to a trusted service, pass request headers as a `Map<str, str>`. Header names are case insensitive. Start a new trace when no valid parent was sent.

```blood
pub fn incoming(config: datadog.Config, headers: Map<str, str>) -> datadog.Trace
    needs { std.sys.Clock, std.sys.Random } fails { datadog.Error } {
    if datadog.extract(headers) is .Some(parent) {
        return datadog.Trace.resume(config, "http.request", parent)?
    }
    datadog.Trace.start(config, "http.request")?
}
```

For an outbound request, get the **client span's context** before dispatch. Set the returned HTTP headers on the request, replacing any existing values. Finish the span when the response arrives.

```blood
let index = trace.child(0, "http.client")?
let context = trace.context(index)?
context.baggage.insert("region", "us east")
let headers = context.inject()
// Dispatch the request using headers.
trace.finish(index)?
```

`trace.context(index)` returns a snapshot. Changes to its baggage apply to requests sent with that snapshot. It is safe to hand the snapshot to another task and resume a trace there. `context.log_context()` returns an optional `std.log.SpanContext` for Blood's standard logger.

## Choosing headers

| Call | Behavior |
| --- | --- |
| `context.inject()` | Emit Datadog, W3C Trace Context and nonempty W3C baggage |
| `context.inject_with(.Datadog, false)` | Emit only Datadog headers |
| `context.inject_with(.TraceContext, true)` | Emit W3C trace headers and baggage |
| `datadog.extract(headers)` | Prefer Datadog, fall back to W3C, read baggage |
| `datadog.extract_with(headers, .Both, false)` | Accept both trace formats and discard baggage |

The style is `.Both`, `.Datadog` or `.TraceContext`. The boolean independently enables W3C baggage. A missing or invalid identity returns `.None`. Duplicate case variants of a recognized header are rejected. If both formats identify the same trace and parent, extraction retains other vendors' W3C state and trace flags. Conflicting identities stay separate and Datadog wins.

- Datadog uses unsigned decimal `x-datadog-trace-id` and `x-datadog-parent-id`. The upper 64 bits of the trace ID travel in `_dd.p.tid` inside `x-datadog-tags`. A valid W3C ID with an all-zero low word can only propagate via W3C. `x-datadog-sampling-priority` defaults to 1 when absent. The remaining supported fields are `x-datadog-origin` and propagated `_dd.p.*` tags. The tags header is limited to 512 bytes.
- W3C uses `traceparent` and `tracestate`. The `dd` member carries sampling priority, most recent Datadog span, optional origin and propagated tags. The sampled bit takes precedence over a conflicting priority. Invalid state is ignored. Limits are 32 members, 256 bytes per value and 512 bytes total.
- Baggage values are percent encoded. Limits are 64 entries and 8192 bytes. Invalid entries are skipped, the first value for a duplicate key wins and member properties are discarded. Baggage requires a valid trace context. Legacy `ot-baggage-*` headers are unsupported.

## Trust boundaries

A caller can choose the trace ID, sampling decision, propagated tags and baggage. Start a fresh trace at an untrusted boundary or explicitly filter headers there. Never use propagated data for authorization. Keep credentials and personal data out of baggage. Only send tracing headers to trusted destinations.

See [Datadog propagation formats](https://docs.datadoghq.com/tracing/trace_collection/trace_context_propagation/), [W3C Trace Context](https://www.w3.org/TR/trace-context/) and [W3C Baggage](https://www.w3.org/TR/baggage/).
