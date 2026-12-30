# Contributing

- Honest scope first: a backend claim needs a dummy test inside the exact
  scope claimed, plus independent QC. "Tested once, scoped" is the bar;
  do not widen any locked manifest field (scope/license/tier/pin/hash/
  upstream/forbidden/proven_runs/...) without that evidence — the
  validator locks them all on purpose, and a locked-value change must
  update `manifest.json` and the `LOCKED` table in `5t3d.py` together.
- Never bundle backend source, binaries, or model weights. Backends stay
  external and pinned via `install.py`.
- GPL/HOLD/internal/conditional tiers stay labeled as they are.
- Run `python3 -m unittest discover -s tests -v` before sending changes.
