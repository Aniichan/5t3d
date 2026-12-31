# Examples

One tiny self-contained scene, exact commands, real local outputs.
Bob/Sculta public artifacts are linux-x86_64 only; on other
platforms supply `--source` a build matching the pin yourself.

```bash
python3 install.py bob       # pinned public upstream artifact, hash-verified
python3 install.py sculta    # pinned public upstream .tar.gz, member extracted
python3 5t3d.py status --json

python3 5t3d.py bob examples/tiny.pipe --out out/
# -> out/scene.glb + out/scene.png (320x180, spp 8; --width/--height/--spp to change)

python3 5t3d.py sculta examples/tiny.pipe --out out-sculta/
# -> out-sculta/scene.glb
```

Both executors refuse to run unless the binary is
INSTALLED-VERIFIED (pinned size + SHA-256 + version probe), refuse
symlink outputs, and refuse to overwrite without `--force`.
Outputs are magic-checked (GLB `glTF`, PNG signature) before being
renamed into place; a failed run claims no output.

Scene scripts are code: run only scripts you trust. Sculta runs
with `--strict --no-fs`. Bob scripts may use scene verbs
(`world`/`light`/`camera`/`render`) that Sculta rejects, which is
why `tiny.pipe` is geometry only.
