# hb-data-type-primitives

[![CI](https://github.com/MementoRC/hb-data-type-primitives/actions/workflows/ci.yml/badge.svg)](https://github.com/MementoRC/hb-data-type-primitives/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/MementoRC/hb-data-type-primitives)](https://codecov.io/gh/MementoRC/hb-data-type-primitives)
[![PyPI version](https://badge.fury.io/py/hb-data-type-primitives.svg)](https://badge.fury.io/py/hb-data-type-primitives)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

Common data type primitives (validated models) for Hummingbot sub-packages.

## Overview

This package provides validated data type primitives — enums, dataclasses, and Pydantic
models — used across Hummingbot sub-packages. It is a future sibling dependency for
`hb-connector-utils` and `hb-event-bus`.

> **Scaffold notice**: This repository is in initial standardization state. The
> `data_type_primitives` module contains only the package scaffold. Domain code will
> be added in subsequent PRs.

## Installation

Install from conda-forge with pixi:

```bash
pixi add hb-data-type-primitives
```

## Usage

```python
import data_type_primitives
```

## TAPE format

`data_type_primitives.tape` defines `hb-tape`, a JSON-lines market-data recording format
(stdlib + pydantic only).

- **File**: one JSON object per line, UTF-8. Paths ending in `.gz` are gzip-compressed.
- **Line 1** is the header: `{"kind":"header","format":"hb-tape","version":1,"minor":0,"created_ts_ns":...,
  "recorder":...,"venue":...,"trading_pair":...,"delta_semantics":"absolute","extra":{}}`. Readers reject a
  missing header, another `format`, or another major `version`. Unknown fields are ignored, so tapes
  from a newer `minor` stay readable.
- **Data records** (discriminated by `kind`): `book_snapshot`, `book_delta`, `quote`, `trade`. Common
  fields: `venue`, `trading_pair`, `recv_ts_ns`, `exch_ts_ns` (optional), `seq`, `venue_seq` (optional).
- **Units**: all timestamps are integer nanoseconds since the Unix epoch (`recv_ts_ns` is local receive
  time). `seq` is recorder-assigned and monotonic per `(venue, trading_pair, kind)`; `venue_seq` is the
  venue's own update id. Prices and sizes are Decimals encoded as JSON strings, never floats. `side` is
  `"BUY"` or `"SELL"`.
- **Delta semantics**: `book_delta` quantities are ABSOLUTE sizes at a price level; `0` deletes the level.
- **Gaps**: `TapeReader(path).read(emit_gaps=True)` and `merge_tapes(..., emit_gaps=True)` yield a
  `TapeGap` marker immediately before the record that revealed a `seq`, `venue_seq` or `out_of_order`
  gap; `scan_gaps(path)` returns the same findings as a `GapReport`.

```python
from data_type_primitives.tape import TapeReader, TapeWriter, merge_tapes

with TapeWriter("btc.jsonl.gz") as writer:
    writer.write(record)
for record in TapeReader("btc.jsonl.gz", trusted=True):  # trusted skips validation
    ...
```
