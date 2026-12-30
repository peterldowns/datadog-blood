# SQL tracing

Install `datadog` from `core/`, `datadog.tracer` from `tracer/`, and `datadog.sql` from `sql/` at the same revision. Install `Instrument` alongside your database adapter and a tracer scope. The example uses Blood's `sql.Recorder` test double. The same middleware wraps `sql.sqlite` and `sql.pg`.

```blood
namespace app

fn update_stock() needs { sql.Db } fails { sql.Error } {
    let _ = sql.exec("UPDATE inventory SET stock = $1", [sql.int(5)])?
}

fn handle_request() needs { datadog.Spans, sql.Db } fails { datadog.Error, sql.Error } {
    let request = datadog.Spans.begin("catalog.request")?
    defer { datadog.Spans.end(request) ?? () }
    update_stock()?
}

pub fn main() fails { datadog.Error, sql.Error } {
    provide { std.sys.Host } {
        let config = datadog.Config.trace_from_env()?
        let tracer = datadog.tracer.Tracer.start(config)?
        provide {
            datadog.tracer.Scope(move tracer),
            sql.Recorder(.Postgres),
            datadog.sql.Instrument(config, .Postgres, .None),
        } {
            handle_request()?
            datadog.tracer.Control.stop()?
        }
    }
}
```

With `.None` as the instrument's parent, SQL attaches to the current span in the job. Outside an active span, an SQL operation starts its own trace. Completed traces go to `datadog.tracer.Control` for flushing. The application's data-access function needs only `sql.Db`.

The active span follows the running Blood job. Use `datadog.Spans.current()` to capture a context for explicit propagation across jobs or processes. This follows the same parent-selection model as [Go's `StartSpanFromContext`](https://github.com/DataDog/dd-trace-go/blob/v2.12.0/ddtrace/tracer/context.go#L208) and [Rust OpenTelemetry's active context](https://docs.rs/opentelemetry/latest/opentelemetry/trace/trait.Tracer.html).

If you manage trace fragments yourself, provide `datadog.Spans.Absent` alongside `Instrument`. It records standalone SQL traces in `datadog.sql.Recorder`. Passing `.Some(parent)` to `Instrument` also selects that recorder and uses the supplied parent for each fragment. Drain it before leaving the scope and submit the fragments through your exporter.

The middleware records queries, execs, `RETURNING` calls, batches, scripts, transaction begin/commit/rollback, SQLite foreign-key transaction setup, and savepoint calls that reach the backend. It forwards batches in one call to keep backend locking and pipelining intact. Prepared-statement execution keeps its original cache ID. `Query.prepare`, explicit connection setup, and application-side row decoding occur outside the traced service methods. Any connection acquisition or cache preparation within an adapter's execution is part of that call's duration.

Spans default to fixed resource labels such as `query`, `exec`, or `rollback`. Call `datadog.sql.Recorder.set_statement_resources(true)` within the instrumented scope to use the driver SQL for subsequent single-statement spans. This is the resource field used by the Go integration. Enable it for application-controlled, parameterized SQL. Literal values and comments already present in the statement string are included when this option is enabled. Bound parameters and results stay out of spans. Failed spans report the `sql.Error` variant and a fixed message. `Config.max_traces` bounds the active and queued traces in the tracer or the standalone SQL recorder. Capacity and recording failures increment `Recorder.dropped()` while the underlying database call keeps its original result. With `trace_enabled = false`, SQL calls pass through and no spans are queued.

Install `Instrument` with the backend before entering any `sql.InTx` scope. Keep all nested `sql.InTx` layers on the application side of `Instrument` so they can share the private savepoint coordination hooks in Blood 0.0.26. The middleware traces backend-facing savepoint calls in this arrangement. Driver registration, pool statistics, DSN tagging, and Database Monitoring comment propagation from the Go integration remain open. [Datadog Go SQL integration v2.12.0](https://pkg.go.dev/github.com/DataDog/dd-trace-go/contrib/database/sql/v2@v2.12.0)
