# Go SDK compatibility

The Blood packages provide native DogStatsD and manual APM APIs. Full repository parity remains open. The coverage below uses two tagged upstream releases for comparison. [datadog-go v5.9.1](https://github.com/DataDog/datadog-go/tree/v5.9.1/statsd) and [dd-trace-go v2.12.0](https://github.com/DataDog/dd-trace-go/tree/v2.12.0).

## DogStatsD client

Install `datadog` from `core/` and `datadog.statsd` from `statsd/` at the same revision.

```blood
namespace app

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let metrics = datadog.statsd.Client.from_env()?
        metrics.enable_aggregation(512)?
        metrics.metric("checkout.orders", .Count(1), ["route:checkout"])?
        metrics.metric("checkout.latency", .Distribution(12.5), [], 0.25)?
        metrics.close()?
    }
}
```

The client aggregates full-rate counts, gauges and sets until the next explicit flush. The bound applies to pending count and gauge contexts and distinct set members. A call that exceeds the bound returns `Error.Full`. Timestamped metrics, sampled observations and packed values go directly to the packet queue. `packed` accepts a caller-applied rate and encodes it on the wire without drawing another random sample. Each pack must fit one packet.

`Client.with_writer(config)?` pairs with a caller-provided `PacketSink` and `flush_to` or `close_to`. The client retains unsent packets after a writer error. The caller owns the writer and its lifetime. `Client.noop()?` discards observations before encoding. `telemetry()` reports observation and write counts to the caller.

For a scoped client, install an existing `Client` with `datadog.statsd.Scope(move client)`. Application functions can then declare `needs { datadog.Metrics }`. `datadog.statsd.Control` configures, flushes, and closes that same client. For offline or alternate delivery, construct the client with `Client.with_writer` and use `Control.take_packets()` to drain one staged batch at a time. The explicit client API also supports `flush_to` and `close_to` with a `PacketSink`.

## Manual tracer

Install `datadog` from `core/` and `datadog.tracer` from `tracer/` at the same revision.

```blood
namespace app

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let tracer = datadog.tracer.Tracer.from_env()?
        if tracer.trace("checkout.request")? is .Some(trace) {
            trace.http(0, "GET", "/checkout", 200)?
            trace.finish()?
            tracer.submit(trace)?
        }
        tracer.stop()?
    }
}
```

Use `tracer.incoming(name, headers)?` to continue a request and `tracer.inject(context)` to propagate an outgoing parent. `DD_TRACE_PROPAGATION_STYLE` sets the common formats, and `DD_TRACE_PROPAGATION_STYLE_EXTRACT` and `DD_TRACE_PROPAGATION_STYLE_INJECT` override each direction. Formats include `datadog`, `tracecontext`, `baggage`, `b3` or `b3multi` for B3 multi-header, and `b3 single header` for B3 single-header. Use `none` to disable propagation in a direction. Extraction uses the first valid parent in the configured order. Baggage can travel independently of the parent.

Call `flush` during operation or `stop` at shutdown. The tracer keeps the queued batch after a failed Agent request. `take_traces` transfers the queue to the caller, including when an oversized batch needs to be split. `Tracer.memory(config)` shares the manual span API and collects finished traces for assertions via `take_traces`.

Install an existing `Tracer` with `datadog.tracer.Scope(move tracer)` to use `needs { datadog.Tracing }` in application functions. The provider handles creation, propagation, and span timing. The caller retains the span and parent context. `datadog.tracer.Control` manages export, shutdown, and draining memory recordings. The same scope provides `datadog.Spans` for execution-scoped parenting. Start a request with `Spans.begin_request` or start an operation with `Spans.begin`, then finish the handle with `Spans.end`. Call `Spans.tag_current(key, value)` to update the current span without passing a handle. This is a no-op when no span is active. Instrumented SQL calls follow that same current span. [Scoped tracing and metrics example](../examples/services.blood)

## Upstream coverage

| Upstream feature | Blood coverage |
| --- | --- |
| DogStatsD metric, event and service-check records | Counts, gauges, histograms, distributions, timers, sets, sample rates, pre-sampled packs, timestamped counts and gauges, events and service checks. Names and tags follow the Blood client's stricter validation. |
| DogStatsD buffering, aggregation and direct sampling | Bounded packet queue, full-rate count/gauge/set aggregation and explicit flush. Extended per-context histogram, distribution and timing aggregation, periodic workers and background queue modes remain open. |
| DogStatsD endpoints and client lifecycle | UDP, custom packet sink, no-op client and retryable close. Built-in Unix datagrams, Unix streams and Windows named pipes remain open. |
| DogStatsD tag and client telemetry options | Namespaces, common and per-record tags, manually supplied origin fields and cardinality, and local lifecycle counters. Automatic cgroup and entity-ID discovery, per-call cardinality, wire telemetry, and separate telemetry destinations remain open. |
| Manual APM, context and instrumentation tests | Local and distributed spans, typed events, links, status, tags, timing, configurable Datadog/W3C/B3 carriers, log correlation and memory collection. Configurable multi-context linking and Go's global tracer and context APIs have no Blood equivalent here. |
| APM Agent delivery and sampling | HTTP v0.4 export, explicit priorities, fixed-rate head sampling and Agent-side statistics. Unix socket export, dynamic Agent rates, rule-based and single-span sampling, partial flush, client-side statistics, telemetry and remote configuration remain open. |
| `database/sql` instrumentation | Scoped [Blood SQL tracing](sql.md) covers statements, batches, scripts, transactions and backend-facing savepoints via `sql.Db`. Driver registration, pool statistics, DSN tagging and Database Monitoring propagation remain open. |
| Go framework integrations, Orchestrion and OpenTelemetry | Opt-in `std.Log` instrumentation and manual HTTP/SQL span helpers. The Go integration collection, compiler instrumentation and the OpenTelemetry API bridge remain open. |
| Profiler, crashtracker and AppSec | Continuous profiling, crash reporting, application security and runtime protection remain open. Blood runtime gauges are available through the shared package. |
| Data Streams Monitoring, CI Visibility, LLM Observability and OpenFeature | Dedicated SDKs for these products remain open. |
