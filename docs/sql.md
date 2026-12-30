# SQL tracing

Install `datadog` from `core/` and `datadog.sql` from `sql/` at the same revision. Use the Blood `sql` package and your database adapter in the application. The example uses `sql.Recorder`, a test double shipped with `sql`. The same middleware wraps `sql.sqlite` and `sql.pg`.

```blood
namespace app

pub fn main() fails { datadog.Error, sql.Error } {
    provide { std.sys.Host } {
        let config = datadog.Config.trace_from_env()?
        let agent = datadog.TraceAgent.resolve(config)?
        let request = datadog.Trace.start(config, "catalog.request")?
        let parent = request.context()?
        let traces = provide { sql.Recorder(.Postgres), datadog.sql.Instrument(config, .Postgres, .Some(parent)) } {
            let _ = sql.exec("UPDATE inventory SET stock = $1", [sql.int(5)])?
            datadog.sql.Recorder.take_traces()
        }
        request.finish()?
        traces.push(move request)
        agent.send(traces.view_of())?
    }
}
```

Pass the adapter's dialect when creating the layer. Use `.None` to start independent SQL traces or `.Some(parent)` to record children with the supplied trace ID, parent span ID, and sampling decision. Each operation completes a one-span trace fragment. Drain `datadog.sql.Recorder.take_traces()` before leaving the scope. Use `TraceAgent.send` for trace-only export or `Client.flush_traces` with an existing client. Keep the drained vector if export fails and retry it as you would any other trace batch.

The middleware records queries, execs, `RETURNING` calls, batches, scripts, transaction begin/commit/rollback, SQLite foreign-key transaction setup, and savepoint calls that reach the backend. It forwards batches in one call to keep backend locking and pipelining intact. Prepared-statement execution keeps its original cache ID. `Query.prepare`, explicit connection setup, and application-side row decoding occur outside the traced service methods. Any connection acquisition or cache preparation within an adapter's execution is part of that call's duration.

Spans default to fixed resource labels such as `query`, `exec`, or `rollback`. Call `datadog.sql.Recorder.set_statement_resources(true)` within the instrumented scope to use the driver SQL for subsequent single-statement spans. This is the resource field used by the Go integration. Enable it for application-controlled, parameterized SQL. Literal values and comments already present in the statement string are included when this option is enabled. Bound parameters and results stay out of spans. Failed spans report the `sql.Error` variant and a fixed message. `Config.max_traces` bounds completed and in-flight recordings. Capacity and recording failures increment `Recorder.dropped()` while the underlying database call keeps its original result. With `trace_enabled = false`, SQL calls pass through and no spans are queued.

Install `Instrument` with the backend before entering any `sql.InTx` scope. Keep all nested `sql.InTx` layers on the application side of `Instrument` so they can share the private savepoint coordination hooks in Blood 0.0.26. The middleware traces backend-facing savepoint calls in this arrangement. Driver registration, pool statistics, DSN tagging, and Database Monitoring comment propagation from the Go integration remain open. [Datadog Go SQL integration v2.12.0](https://pkg.go.dev/github.com/DataDog/dd-trace-go/contrib/database/sql/v2@v2.12.0)
