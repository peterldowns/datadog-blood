# Correlated logs and Blood's standard logger

Use `client.log` for explicit logging. It writes a single JSON line to stdout. Use `client.log_json` with identical arguments to render just the JSON object for a custom sink. Neither function sends logs to the trace port. Configure an [Agent log collector](agent.md#an-isolated-smoke-test) to forward the stream.

```blood
let ctx = trace.context(index)?
client.log(.Info, "Order loaded", [
    .Str("region", "west"),
    .Int("items", 3),
    .Bool("cached", true),
], .Some(ctx), "checkout")?
```

The first two arguments are required. Fields, context and logger name are optional. The level is one of `.Trace`, `.Debug`, `.Info`, `.Warn` or `.Error`. Attributes support `.Str`, `.Int`, `.Uint`, `.Float` and `.Bool`.

- `timestamp` is Unix time in milliseconds. `status` is the lowercase level. `message` and `logger.name` describe the event.
- `service`, `env`, `version`, their `dd.*` equivalents, `ddtags` and `ddsource` come from the client configuration. Set the collector source explicitly to match. Agent-level tags and processing pipelines can affect how fields appear in Datadog.
- `dd.trace_id` is a 32-digit lowercase hexadecimal string for a 128-bit trace, or a decimal string for a 64-bit trace. `dd.span_id` is an unsigned decimal string. Both are omitted when no valid context is supplied. Preserve these as strings in any intermediate processing.
- Application fields live under `attributes`. The first occurrence of a key wins and non-finite numbers become JSON null. Newlines inside strings are escaped. No baggage or headers are copied into log records.

## Capture existing std.Log calls

The [scoped program](../examples/scoped.blood) installs `datadog.Instrument` for a lexical scope. Application functions can keep their existing `needs { std.Log }` signature.

```blood
provide { datadog.Instrument(client, .Info) } {
    std.Log.with_span("checkout") {
        std.Log.info("Checking basket")
        std.Log.with_span("validate") {
            std.Log.info("Validation complete", [.Int("items", 2)])
        }
    }
    let batch = datadog.Recorder.take_traces()
    client.flush_traces(mut batch)?
}
```

The provider filters calls below the minimum level. It writes logs immediately and records spans in memory. A `with_span` failure marks the span as an error. For custom error fields, call `span.end_with(.Error, [.Str("error.type", "Timeout"), .Str("error.msg", "read timed out")])`. Span fields of integer and float types become numeric metrics. Text and boolean fields become tags. Invalid or reserved span fields are ignored.

Parenting follows the current job. On a fork, capture `let parent = span.context()` and pass it to `std.Log.span_at(.Info, "worker", parent, "run")` in the child. Passing no parent starts a separate trace in that job. Keep a span's linear handle on its original thread and close it under the same provider that opened it. For cross-process propagation, `datadog.Recorder.current()` returns an optional `datadog.Context` snapshot. Explicit `Trace` values remain independent of the provider. Bridge them with `trace.context(index)?.log_context()` for standard log calls.

`Recorder.take_traces()` transfers all completed traces to the caller. A trace becomes ready after every open span finishes, including children that outlive their parent. Taking traces under the mutex and sending them outside it keeps network waits out of concurrent logging. Drain periodically and once more before the provider leaves scope. Remaining data is dropped at scope exit. `Recorder.dropped()` reports failed span operations and stdout writes, including capacity refusals. Check the result of each explicit export separately.

See [Datadog log and trace correlation](https://docs.datadoghq.com/tracing/other_telemetry/connect_logs_and_traces/) for pipeline setup.
