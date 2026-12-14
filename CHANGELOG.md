# Changelog

## [0.13.3](https://github.com/MementoRC/hb-data-type-primitives/compare/v0.13.2...v0.13.3) (2026-12-03)


### Bug Fixes

* address [#91](https://github.com/MementoRC/hb-data-type-primitives/issues/91) Copilot review and [#87](https://github.com/MementoRC/hb-data-type-primitives/issues/87) findings for 0.13.3 ([#93](https://github.com/MementoRC/hb-data-type-primitives/issues/93)) ([be7bf1e](https://github.com/MementoRC/hb-data-type-primitives/commit/be7bf1e3c282624ff9e9b9aa3f1faf85930a5aa8))

## [0.13.2](https://github.com/MementoRC/hb-data-type-primitives/compare/v0.13.1...v0.13.2) (2026-12-01)


### Bug Fixes

* **tape:** harden reader/writer/records per promotion review ([#86](https://github.com/MementoRC/hb-data-type-primitives/issues/86)) ([#88](https://github.com/MementoRC/hb-data-type-primitives/issues/88)) ([4d7c2bd](https://github.com/MementoRC/hb-data-type-primitives/commit/4d7c2bd5659be8a034a86e44c214c201a2854159))

## [0.13.1](https://github.com/MementoRC/hb-data-type-primitives/compare/v0.13.0...v0.13.1) (2026-12-01)


### Features

* **tape:** market-data TAPE recording format (records + JSONL codec/reader) ([#82](https://github.com/MementoRC/hb-data-type-primitives/issues/82)) ([c538c30](https://github.com/MementoRC/hb-data-type-primitives/commit/c538c30dc1a14a57b5405fbc71614e52fedacfab))


### Performance Improvements

* **tape:** decode via TypeAdapter.validate_json; drop unreleased trusted flag ([#85](https://github.com/MementoRC/hb-data-type-primitives/issues/85)) ([0a7afcb](https://github.com/MementoRC/hb-data-type-primitives/commit/0a7afcb111ec5d59e50d296b3ff566caedee45d9)), closes [#84](https://github.com/MementoRC/hb-data-type-primitives/issues/84)
