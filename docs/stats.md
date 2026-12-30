# DogStatsD

Send metrics, events and service checks to the Datadog Agent over UDP. The default destination is `127.0.0.1:8125`. The Agent forwards observations to Datadog and holds the API key. The [standalone client](compatibility.md#dogstatsd-client) adds an explicit lifecycle, aggregation and custom packet writers.

## Send a batch

This example uses a dedicated service, environment and source. In a running application, keep the client and reuse a batch per worker.

```blood
pub fn main() fails { datadog.Error } {
    provide { std.sys.Host } {
        let client = datadog.Client.start(datadog.Config {
            service: "blood-example",
            env: "blood-sandbox",
            source: "blood-example",
            namespace_prefix: "example.",
        })?
        let stats = client.stats()?
        let start = std.sys.Clock.now()
        stats.incr("orders", ["region:eu"])?
        stats.gauge("queue_depth", 3.0, [])?
        stats.histogram("order_items", 6.0, [])?
        stats.distribution("order_total", 23.7, ["currency:eur"])?
        stats.set("active_stores", "store-1", [])?
        stats.since("batch_ms", start, [])?
        stats.event(datadog.Event {
            title: "Batch complete",
            text: "All example orders processed",
            aggregation_key: "example-batch",
            alert_type: .Success,
        })?
        stats.service_check(datadog.ServiceCheck {
            name: "example.worker.ready",
            status: .Ok,
            message: "Ready for another batch",
        })?
        client.flush_stats(mut stats)?
    }
}
```

## Choose a metric

| Call | Agent interpretation |
| --- | --- |
| `count(name, delta, tags)`, `incr(name, tags)`, `decr(name, tags)` | Signed integer change, plus one, or minus one |
| `gauge(name, value, tags)` | Latest absolute value |
| `histogram(name, value, tags)` | Distribution of values aggregated on each Agent |
| `distribution(name, value, tags)` | Distribution aggregated across hosts in Datadog |
| `timing(name, ms, tags)`, `since(name, start_ns, tags)` | Nonnegative milliseconds, optionally computed from a monotonic clock reading |
| `set(name, member, tags)` | Unique string members in the Agent's flush interval |

Metric names include the literal `namespace_prefix`. Include a trailing period if desired. The complete name must begin with an ASCII letter, contain only ASCII letters, digits, periods or underscores, and fit in 200 bytes. The prefix applies only to metrics. Each record gets service, source, configured environment, version and global tags followed by its local tags. Per-record tags cannot redefine `service`, `source`, `env` or `version`. Use low-cardinality values for tags.

### Sample or pack observations

```blood
let kept = stats.sampled("requests", .Count(1), ["route:cart"], 0.25)?
stats.packed("latency", [.Timing(1.25), .Timing(2.5), .Timing(3.0)], [])?
```

`sampled` uses `std.sys.Random`, returns whether it queued the record, and encodes the sampling probability for the Agent. A probability of zero drops every observation and one retains every observation. Counts, histograms, distributions and timers support sampling. The tracing sample rate is independent.

`packed` puts multiple numeric observations of a single kind into one line. All values share the same tags. If any value is invalid or the line exceeds the packet limit, the entire call fails. For pre-aggregated observations, use `count_at(name, delta, tags, unix_seconds)` or `gauge_at(name, value, tags, unix_seconds)`. Supply a positive Unix timestamp in the past. The library checks its numeric range and leaves clock validation to the Agent.

### Events and checks

Events require a nonempty title and text. The optional `Event.source_type` overrides `Config.source` for the event record. Set `priority` to `.Normal` or `.Low` and `alert_type` to `.Info`, `.Success`, `.Warning` or `.Error`. Service checks support `.Ok`, `.Warning`, `.Critical` and `.Unknown`. Both support `hostname`, `tags` and an optional `timestamp` in Unix seconds. Zero asks the Agent to supply the event or check time. The encoder escapes newlines, counts UTF-8 bytes after escaping, and rejects delimiter injection in metadata.

### Container metadata

```blood
stats.set_origin(datadog.StatsOrigin {
    container_id: "in-12345",
    cardinality: .Some(.Low),
})?
```

The example uses a cgroup inode. Supply actual metadata from your container runtime, including `external_data` if provided by the Datadog Admission Controller. Origin settings affect future observations until changed or cleared with `stats.set_origin(datadog.StatsOrigin {})?`. Enable client origin detection on the Agent. See the [DogStatsD protocol](https://docs.datadoghq.com/developers/dogstatsd/datagram_shell/) for Agent requirements.

| Optional feature | Minimum Agent 7 version |
| --- | --- |
| Value packing | 7.25 |
| Container ID | 7.35 |
| Pre-aggregated timestamps | 7.40 |
| Container ID or inode with `ci-` or `in-` prefix | 7.51 |
| External data | 7.57 |
| Tag cardinality | 7.64 |

## Delivery and failure handling

Flush periodically and before shutdown. Each batch holds at most `max_packets` UDP datagrams (64 by default). Each packet carries as many whole newline-separated records as fit in `max_packet_bytes` (1432 by default). A full batch returns `Error.Full` without losing earlier records. Flush it and retry the rejected call. Oversized records return `Error.Invalid` and events also have an 8 KiB limit. Keep packet sizes within both the network MTU and the Agent receive buffer.

A successful UDP send means the local socket accepted the datagram. UDP provides no delivery acknowledgement. If a send fails, the unsent packets remain in the batch. For an alternate transport or an offline test, use `datadog.Stats.batch(config)?` and inspect the borrowed strings in `stats.packets()`. Call `stats.discard(n)` after sending the first `n` packets or `stats.clear()` to drop them all.

## Blood runtime gauges

Call this from a representative worker at a regular reporting interval, then flush the batch as usual.

```blood
let sample = datadog.Runtime.snapshot(std.perf.rss_bytes(), std.perf.peak_rss_bytes())
stats.runtime(sample)?
```

The host application supplies optional current and peak process RSS in bytes. Call `datadog.Runtime.snapshot()` without arguments to omit both. The snapshot also reads the calling thread's cumulative allocation count, allocated bytes and buffer copy count. These counters measure work since the thread started. They do not measure live heap size. Use a single consistent worker per metric series.

The gauge names are `runtime.blood.rss_bytes`, `runtime.blood.peak_rss_bytes`, `runtime.blood.thread.heap_allocs`, `runtime.blood.thread.heap_bytes` and `runtime.blood.thread.buffer_copies`. Unavailable RSS readings are omitted. The configured namespace prefix and tags apply to all five.
