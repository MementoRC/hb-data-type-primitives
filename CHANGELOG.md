# Changelog

## [0.13.4](https://github.com/MementoRC/hb-data-type-primitives/compare/v0.13.3...v0.13.4) (2026-12-08)


### Bug Fixes

* **ci:** apply round-3 fail-closed release tag step ([fa28d1a](https://github.com/MementoRC/hb-data-type-primitives/commit/fa28d1a7c4ec637a9e69a405e912432b353b7e0c))
* **ci:** bootstrap the release tag on first promotion ([#111](https://github.com/MementoRC/hb-data-type-primitives/issues/111)) ([08bc3d0](https://github.com/MementoRC/hb-data-type-primitives/commit/08bc3d09c240c6635e5c2f6619296833ccedc4db))
* **ci:** harden promoted-release tagging per review ([078e5e1](https://github.com/MementoRC/hb-data-type-primitives/commit/078e5e1974c35d8c2e2d9507264a9186d44b77eb))
* **ci:** harden promotion tagging and move Branch Policy to its own workflow ([#108](https://github.com/MementoRC/hb-data-type-primitives/issues/108)) ([27e8632](https://github.com/MementoRC/hb-data-type-primitives/commit/27e8632e690e06647f5fab243f4e4c1a0f023392))
* **ci:** harden the main-only release tagging step ([0effeeb](https://github.com/MementoRC/hb-data-type-primitives/commit/0effeeb63cae22671a88e162bb9f5530914be672))
* **ci:** harden the main-only release tagging step ([3acc989](https://github.com/MementoRC/hb-data-type-primitives/commit/3acc989f0fdaf18a3f15c271ec708c7d0e58cd17))
* **ci:** match release PR title by suffix when relabelling ([88a036f](https://github.com/MementoRC/hb-data-type-primitives/commit/88a036fbfd0749d30771fe8ce4d238de79968346))
* **ci:** tag releases on main via gh release create ([5e0e833](https://github.com/MementoRC/hb-data-type-primitives/commit/5e0e833495a165da456df3b7cb6e75d769defacb))
* **ci:** tag releases on main via gh release create ([2319dae](https://github.com/MementoRC/hb-data-type-primitives/commit/2319daeced85b288624d724e91369dc2c735ddd9))
* **ci:** tag the development parent of the promotion merge ([a7b1cd8](https://github.com/MementoRC/hb-data-type-primitives/commit/a7b1cd8054517e4cdd7e8776be2d621b68935808))
* **ci:** tag the development parent of the promotion merge ([00036c3](https://github.com/MementoRC/hb-data-type-primitives/commit/00036c3a305e0b49799cb18225d21d9b9dd1c25a))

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
