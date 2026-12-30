# blood-datadog

A native [Blood](https://github.com/anomalyco/blood) client for the Datadog Agent. Instrument a request explicitly or install a scoped provider for existing `std.Log` calls. The only package dependency is Blood's first-party `msgpack` encoder. No OpenTelemetry runtime, C bindings or code generation are required.

| Signal | API | Delivery |
| --- | --- | --- |
| [APM](docs/traces.md) | `client.trace`, `trace.child`, `trace.http`, `trace.sql`, events, links, errors and sampling | MessagePack over HTTP to the Agent's `/v0.4/traces` |
| [Distributed context](docs/propagation.md) | `client.incoming`, `context.inject`, `datadog.extract` | Datadog and W3C headers, 128-bit trace IDs and baggage |
| [Metrics](docs/stats.md) | Counters, gauges, histograms, distributions, timers, sets, runtime gauges | Batched DogStatsD over UDP |
| [Events and checks](docs/stats.md#events-and-checks) | `stats.event` and `stats.service_check` | DogStatsD event and service check records |
| [Logs](docs/logs.md) | `client.log`, `client.log_json` and `datadog.Instrument` | Correlated JSON lines for an Agent file or container collector |

## Install

Use Blood **0.0.26** with Clang 16 or later on a supported native target. Blood is pre-alpha. This workspace pins the tested compiler. Follow [Blood's installation instructions](https://github.com/anomalyco/blood#get-started) to put `blood` on PATH.

From your application's package directory, set `repo` to the absolute path of this Git checkout. The following command pins its current commit.

```sh
repo="/absolute/path/to/blood-datadog"
blood pkg add "file://$repo" --name datadog --path core --rev "$(git -C "$repo" rev-parse HEAD)" \
  --caps Clock,Env,Net,Random,Stdio
blood check
```

A local file URL is machine-specific. For teams, use your own reachable Git URL in the same command. Commit the application's `package.blood` and `package.lock`. The library does not require filesystem, process or scheduler capabilities. Its concurrency tests use the scheduler.

## Record a request

[Configure a local Agent](docs/agent.md) for APM, DogStatsD and log collection. Set `DD_SERVICE`, `DD_ENV`, `DD_VERSION` and `DD_SOURCE` on the application. The API key belongs on the Agent. The library never reads it.

```blood
namespace app

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let client = datadog.Client.from_env()?
        let stats = client.stats()?
        let trace = client.trace("http.request")?
        trace.http(0, "GET", "/items/:id", 200)?

        let lookup = trace.child(0, "cache.get")?
        trace.tag(lookup, "cache.result", "hit")?
        trace.finish(lookup)?

        client.log(.Info, "Item served", [.Bool("cached", true)], .Some(trace.context()?))?
        trace.finish()?
        stats.incr("shop.requests", ["route:items", "status:200"])?
        client.flush_stats(mut stats)?
        client.send_trace(trace)?
    }
}
```

The example propagates export failures so they are visible. In a request handler, decide how to report telemetry errors independently of application errors. Reuse a client, batch completed traces with `client.flush_traces(mut pending)?`, and flush metrics before exit. No background worker survives the call.

If your code already calls `std.Log.info`, `std.Log.span` or `std.Log.with_span`, see the [scoped example](examples/scoped.blood). The provider handles parent selection, timing, status and log correlation. Explicit spans and headers follow the [Go tracer's manual model](https://docs.datadoghq.com/tracing/trace_collection/dd_libraries/go/?tab=manualinstrumentation). The [Rust guide](https://docs.datadoghq.com/tracing/trace_collection/dd_libraries/rust/) describes the equivalent operations through OpenTelemetry.

## Run the examples

```sh
blood pkg fetch
blood run example.main
blood run example.scoped.main
```

These commands send synthetic data to loopback Agents. Both use `env:bloodlang-sdk-sandbox` and `service:bloodlang-sdk-smoke` with source `bloodlang-sdk-smoke`. [The full example](examples/main.blood) takes optional `DD_TRACE_AGENT_PORT` and `DD_DOGSTATSD_PORT` overrides. It simulates a downstream HTTP boundary in memory, writes one JSON line, and submits two related trace chunks alongside application and runtime metrics, a service check and an event. The [Agent guide](docs/agent.md) covers collection, search and isolation.

## Verify without Datadog

```sh
blood --frozen check
blood --frozen lint
blood --frozen test
blood --frozen test --engine native --release
mkdir -p build
blood --frozen build example.main -o build/smoke
```

Use `blood test` with its default engine selection or native mode. Host services, sockets and task scheduling require native execution. The tests need no API key or running Agent. Fetch the locked dependency once before using `--frozen`.

An optional independent receiver test requires Python 3.10+ and the Python `msgpack` package. Run `python tests/wire.py`. It builds a Blood application, captures its loopback traffic, decodes the MessagePack independently, matches the log IDs and checks the UDP packet tags. It also tests fragmented replies, redirects, throttling, server errors, truncation, large headers and a stalled peer.

## Scope

This is a community library for manual instrumentation and Blood's standard logging service. It has no Orchestrion compiler pass, automatic framework patches, continuous profiler, AppSec agent or remote configuration. Transport targets a trusted local Agent over HTTP and UDP. The Agent handles encryption to the Datadog site and computes APM statistics. Sampling uses explicit priorities or a fixed rate. The client ignores feedback rates in Agent responses. See [configuration and delivery semantics](docs/agent.md#application-settings) before deploying.
