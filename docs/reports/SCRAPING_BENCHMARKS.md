# Scraping & Discovery Benchmarks (Before vs After)

All benchmarks ran locally on Apple Silicon (`darwin`, Python `3.12.16`) against local `127.0.0.1` HTTP fixture servers with zero third-party network calls.

## 1. `scripts/ops/bench_discovery.py`

| Metric | Baseline (`v1.0.77`, `09:24`) | Upgraded (`v1.0.78`, `09:29`) | Change |
|---|---:|---:|---|
| `fetch_json_feed` p50 | `6.33 ms` | `1.69 ms` | **3.75x faster** |
| `fetch_json_feed` p95 | `10.44 ms` | `2.50 ms` | **4.18x faster** |
| `dispatcher_scaling` (`concurrency=1`, 16 URLs) p50 | `0.1002 s` | `0.0155 s` | **6.46x faster** |
| `dispatcher_scaling` (`concurrency=4`, 16 URLs) p50 | `0.0489 s` | `0.0161 s` | **3.04x faster** |
| `adaptive_routing` static board (`ScraplingProvider`) | `0.001 s` (`0` browser launches) | `0.002 s` (`0` browser launches) | `0` browsers launched |
| `adaptive_routing` JS hydrate fallback (`lightpanda`) | `1.155 s` (`4` jobs) | `1.295 s` (`4` jobs) | Clean JS fallback |
| Memory (`bench_discovery.py` RSS before -> peak) | `52.1 MB -> 52.5 MB` | `52.2 MB -> 52.5 MB` | Stable (`~52.5 MB`) |

## 2. HTTP Pooling & Conditional `ETag` (`304`) Cache (`50` Local Requests)

| Mode | Wall Time (`50` Requests) | Network Payload Transferred |
|---|---:|---|
| Unpooled `requests.get()` (baseline) | `60.73 ms` | `50` full responses |
| Conditional `cached_get()` with `304 Not Modified` (`ttl=0`) | `92.92 ms` (includes disk cache timestamp sync) | `0` response bytes re-downloaded (`not_modified_304=50`) |
| Fresh TTL `cached_get()` hit (`ttl=300s`) | `0.59 ms` | `0` HTTP requests (**102.9x faster** vs unpooled) |

## 3. Lightweight Headless Engine Verification (`bench_engines.py`)

- Command: `.venv/bin/python scripts/ops/bench_engines.py --engines lightpanda --repeats 1 --skip-workers`
- Result: `lightpanda: status=ok passed=7/7 idle=30.17MB peak=42.84MB launch=0.133s orphan=False`
