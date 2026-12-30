# Datadog for Blood

Datadog for Blood is a native SDK for tracing requests and database queries, posting DogStatsD metrics, and correlating application logs. When a request is slow, you can follow it from the HTTP handler to the query it ran, then open the logs for that same request. The SDK sends traces and metrics to the Datadog Agent and writes correlated logs as JSON.

[Quickstart](#quickstart) · [Install](#install) · [API overview](#api-overview) · [Common use cases](#common-use-cases) · [Web demo](#web-demo-trace-an-http-request-and-its-sql-query) · [Configuration](#configuration)

## Quickstart

This example records a tagged catalog lookup span, increments a DogStatsD counter, and reports a service check. Application code declares the telemetry it needs. `main` provides the clients and flushes them before exit. [Runnable example](examples/services.blood)

```blood
namespace example.services

priv fn record_lookup() needs { datadog.Spans, datadog.Metrics } fails { datadog.Error } {
    let lookup = datadog.Spans.begin("catalog.lookup")?
    defer datadog.Spans.end(lookup)?

    datadog.Spans.tag_current("catalog.result", "hit")?
    datadog.Metrics.metric("catalog.lookups", .Count(1), ["result:hit"], 1.0)?
}

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let tracer = datadog.tracer.Tracer.from_env()?
        let metrics = datadog.statsd.Client.from_env()?
        provide { datadog.tracer.Scope(move tracer), datadog.statsd.Scope(move metrics) } {
            record_lookup()?
            datadog.Metrics.service_check(datadog.ServiceCheck {
                name: "catalog.ready",
                status: .Ok,
            })?
            datadog.tracer.Control.stop()?
            datadog.statsd.Control.close()?
        }
    }
}
```

Use **Blood 0.0.26** and **Clang 16+**. Configure the API key on a local Datadog Agent with APM on TCP `8126` and DogStatsD on UDP `8125`. [Agent setup](docs/agent.md)

Run the example from the repository root.

```sh
blood pkg fetch
DD_SERVICE=blood-services-example DD_ENV=bloodlang-sdk-sandbox blood --frozen run example.services.main
```

Look for `catalog.lookup` in Trace Explorer, `catalog.lookups` in Metrics Explorer, and `catalog.ready` in Check Summary. [Datadog Check Summary](https://docs.datadoghq.com/monitors/manage/check_summary/)

`Spans.begin` makes the span current for the job, so `tag_current` can add details from a helper farther down the call stack. For tests, use `Tracer.memory` and `Client.with_writer` to inspect the trace and packets locally.

## Install

From your application directory, set `repo` to the absolute path of a Git checkout containing the package layout below. Pin the dependency to the revision you want to use.

```sh
repo=/absolute/path/to/datadog-blood
rev=$(git -C "$repo" rev-parse HEAD)
blood pkg add "file://$repo" --name datadog --path core --rev "$rev" \
  --caps Clock,Env,Net,Random,Stdio
blood check
```

For a shared project, use a reachable Git URL and check in `package.blood` and `package.lock`. Add the optional packages from the same revision, using their listed names and paths. Blood requires `BLOOD_PKG_ALLOW_LOCAL=1` when an optional package and its shared dependency are fetched from a local file URL.

## API overview

Use `datadog.Client` if you want one entry point for traces, metrics, and logs. Add a standalone package when you want its own lifecycle or when you want to instrument an existing `sql.Db` provider.

| Package | Path | What it provides |
| --- | --- | --- |
| `datadog` | `core` | Manual spans, Datadog and W3C context, a DogStatsD batch encoder, and correlated JSON logs. [Traces](docs/traces.md) · [Logs](docs/logs.md) |
| `datadog.tracer` | `tracer` | Bounded trace export, an in-memory recorder, and configurable Datadog, W3C, and B3 propagation. [Tracer guide](docs/compatibility.md#manual-tracer) |
| `datadog.statsd` | `statsd` | Metrics, events, and service checks with buffering, aggregation, and UDP or custom writers. [DogStatsD guide](docs/stats.md) |
| `datadog.sql` | `sql` | Scoped tracing around Blood's `sql.Db` for queries, batches, and transactions, with opt-in SQL templates. [SQL guide](docs/sql.md) |

## Common use cases

### Trace a request and correlate its logs

Start a root span for the request and a child span for the work you want to measure. Use a route template such as `/items/:sku` so requests for different items group under the same resource.

```blood
namespace app

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let client = datadog.Client.from_env()?
        let trace = client.trace("http.request")?

        let lookup = trace.child(0, "catalog.lookup")?
        trace.tag(lookup, "catalog.result", "hit")?
        trace.finish(lookup)?

        trace.http(0, "GET", "/items/:sku", 200)?
        client.log(.Info, "Item served", [], .Some(trace.context()?))?
        trace.finish()?
        client.send_trace(trace)?
    }
}
```

For incoming requests that already carry a trace context, use `client.incoming`. For existing `std.Log` calls, install `datadog.Instrument` to capture spans and correlate logs in a scope. [Distributed propagation](docs/propagation.md) · [Scoped logging example](examples/scoped.blood)

### Send metrics, events, and service checks

Use `datadog.statsd.Client` for DogStatsD alone. The second argument to `metric` specifies the metric type and value. `close` flushes buffered packets before shutdown.

```blood
namespace app

pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let metrics = datadog.statsd.Client.from_env()?
        metrics.metric("catalog.lookups", .Count(1), ["result:hit"])?
        metrics.metric("catalog.lookup_ms", .Distribution(2.4), [])?
        metrics.service_check(datadog.ServiceCheck {
            name: "catalog.ready",
            status: .Ok,
        })?
        metrics.close()?
    }
}
```

Use `metrics.event` for an event with a title, text, and tags. Long-running processes can call `flush` periodically. The [DogStatsD guide](docs/stats.md) covers sampling, value packing, and packet limits.

### Trace database calls

Provide `datadog.sql.Instrument` alongside your existing `sql.Db` adapter and a tracer scope. Your data-access functions still need only `sql.Db`. Queries become children of the current span, or start their own trace when the job has no active span. The tracer sends the completed traces together with your other spans.

The SQL layer uses operation names as resources by default. If your statements are parameterized and you want to see their text in Datadog, call `datadog.sql.Recorder.set_statement_resources(true)` inside the scope. Bound parameters stay out of the trace. [SQL guide and working example](docs/sql.md)

The [full telemetry example](examples/main.blood) ties traces, logs, metrics, an event, and a service check together. Run it with `blood --frozen run example.main`.

## Web demo: trace an HTTP request and its SQL query

For a full request path, run the SQLite-backed server against the same Agent.

```sh
blood pkg fetch
DD_SERVICE=blood-web-example DD_ENV=bloodlang-sdk-sandbox blood --frozen run example.web.main
```

In a second terminal, run the smoke script.

```sh
./examples/hit-web.sh
```

The script sends four requests and prints the trace IDs accepted by the Agent. In Datadog Trace Explorer, use **Live Search** with `service:blood-web-example env:bloodlang-sdk-sandbox`. Open an item request and follow `http.request` → `catalog.lookup` → `sqlite.query`. The query resource shows `SELECT sku, name, category FROM items WHERE sku = ?` with the placeholder intact.

[![Datadog waterfall for a 404 item request, showing the HTTP handler, catalog lookup, and parameterized SQLite query](assets/ingested-trace.png)](assets/ingested-trace.png)

*Even a missing item gets a full trace. Datadog shows the 404 response, the catalog lookup, and the SQLite query with its `?` placeholder.*

The server listens at `http://127.0.0.1:8080`. It uses the scoped `Tracing` and `Metrics` services and sends a `web.requests` DogStatsD counter tagged by method, route, and status. Set `BLOOD_WEB_PORT` to change the listener, `DD_TRACE_AGENT_URL` to change the trace destination, or `DD_DOGSTATSD_URL` to direct metrics to another receiver. The [server source](examples/web.blood) shows how the router dispatches to an endpoint and how the catalog service traces the SQLite call.

## Configuration

| Setting | What it controls |
| --- | --- |
| `DD_SERVICE`, `DD_ENV`, `DD_VERSION` | Application identity across signals. |
| `DD_TRACE_AGENT_URL` | Trace intake, defaulting to `http://127.0.0.1:8126`. |
| `DD_DOGSTATSD_URL` | DogStatsD intake, defaulting to `udp://127.0.0.1:8125`. |
| `DD_TRACE_ENABLED` | Trace export. Set it to `false` to turn off export. |
| `DD_TRACE_SAMPLE_RATE` | Fixed head sampling rate from `0` to `1`. |

Set `DD_API_KEY` on the Agent. For the remaining environment variables, propagation formats, and delivery behavior, see the [Agent guide](docs/agent.md) and [propagation guide](docs/propagation.md).

## Verify locally

```sh
blood pkg fetch
blood --frozen check
blood --frozen lint
blood --frozen test --engine native --release
```

For the wire tests, run `python tests/wire.py` with Python 3.10+ and `msgpack` installed. The tests build the examples and decode HTTP trace payloads and UDP metrics using loopback receivers. They verify trace parentage, the SQL template, and how the web server responds when export fails. Both suites run without a Datadog Agent or API key.

## Compatibility

If you're coming from the Go SDKs, the [compatibility matrix](docs/compatibility.md#upstream-coverage) maps the Blood APIs to [datadog-go](https://github.com/DataDog/datadog-go) and [dd-trace-go](https://github.com/DataDog/dd-trace-go), including what still needs an implementation.
