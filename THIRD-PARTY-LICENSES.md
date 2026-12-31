# Third-party backends and licenses

5T3D bundles **none** of these. They are installed externally at pinned
commits/hashes (`install.py`) and keep their own licenses. The MIT license
in this repository covers only the 5T3D orchestrator. Not legal advice.

| Backend | Tier | License | Pin | Notes |
|---|---|---|---|---|
| Bob | core | MIT | `1.3.3` | MIT; installer downloads the pinned public upstream release artifact (linux-x86_64), not redistributed here; keep upstream copyright + license notice if you redistribute it. |
| Sculta | core | MIT (since v0.6.0) | `0.6.0` | MIT since v0.6.0; v0.5.1 and earlier were GPL-3.0-or-later. License is per pinned version. Installer downloads the pinned public upstream release archive (linux-x86_64) and extracts the `sculta` member; not redistributed here; keep upstream copyright + license notice if you redistribute it. |
| RustBlender | optional-gpl | GPL-3.0-or-later | `86f796ebf0c3` | GPL-3.0-or-later as a whole. NOT bundled; install it yourself and meet GPL terms for that component. Blender is a trademark of the Blender Foundation; no endorsement. |
| Rust3D | core | MIT OR Apache-2.0 | `4d1583d75d83` | MIT OR Apache-2.0 (recipient chooses); keep upstream NOTICE/third-party attributions if redistributed. |
| blender-anything | core | MIT | `04adc9f1490c` | MIT. Real Blender (GPL) is a separate program, never linked or bundled here. |
| Material Maker | optional | MIT | `bc8ed144edba` | MIT (source, Godot, bundled bricks); community website assets are per-asset licensed and excluded. Keep Godot/font notices if redistributing builds. |
| Infinigen | internal-output-license-unclear | BSD-3-Clause (code); output license UNCLEAR | `3a33ea7191a9` | Code BSD-3-Clause; OUTPUT license is UNCLEAR. Outputs are internal-only here: do not distribute or use commercially until clarified. GPL submodule not touched. |
| Floorcery | optional | MIT (assets CC0) | `a471b9bd17f8` | MIT, assets CC0; keep MIT notice if redistributed. |
| Mesh2Motion | optional | MIT (assets CC0 default; some variants CC-BY/CC-SA 4.0) | `342da1495689` | MIT code; assets CC0 by default, some variants CC-BY (attribution) / CC-SA 4.0 (share-alike) per asset. Do not generalize CC0. |
| TripoSG | optional | MIT (code+weights; DINOv2 encoder Apache-2.0) | `a2fce33522ce` | MIT code+weights; DINOv2 encoder Apache-2.0. RMBG-1.4 (non-commercial) and FlashVDM/diso are forbidden in this scope. |
| Blosm | optional-gpl | GPL-3.0-or-later (OSM data ODbL+attribution) | `152cdd271286` | GPL-3.0-or-later. NOT bundled; distributing it requires GPL source+license. OSM data is ODbL, attribution required. |
| PartCrafter | hold-commercial | MIT code+weight card; commercial HOLD (encoder exception unclear) | `3d773bf02fad` | MIT code and MIT weight card, BUT commercial/bundling HOLD: an encoder license exception is unclear. Internal evaluation only until clarified. |
| GNM | optional-conditional | Apache-2.0 (code+head weights) | `aa3c1150a8b0` | Apache-2.0 code + head weights (google/gnm-v4). Conditions before wider use: pin script dependencies exactly and complete a full root scan. |
| NeDO | optional | Apache-2.0 code; clean checkpoint is a third-party claim | `b857e4536ba1` | Apache-2.0 code; the clean checkpoint is a third-party claim, provenance NOT proven. No commercial provenance claim. |
| 3D New Era | optional-conditional | MIT OR Apache-2.0 | `c8f6a228751f` | MIT OR Apache-2.0. Residuals are security, not license: query-token auth exists by design, host check covers /mcp only, 13 relevant OSV + 5 unmaintained recorded, not clean. |

**Redistributing an installed Bob/Sculta binary:** the installer
places the binary only -- no upstream MIT copyright/license notice
is installed beside it, and this repository neither bundles nor
republishes either binary (it downloads the pinned artifact
directly from upstream). An installed copy is therefore not
redistribution-ready as-is. Before redistributing a Bob or Sculta
binary (or a substantial portion of one), obtain the upstream MIT
copyright + permission notice for the pinned version -- Bob
`1.3.3` (commit `1eb7333bbe6519fb262b0d6adef35cf2fdd2a074`,
https://github.com/Bndrwe/bob) and Sculta `0.6.0` (commit
`b7079ac750f59270f8466f65af9dbf2e28db71de`,
https://github.com/wrong-nebula/sculta); the same URLs are recorded
per backend in `manifest.json` -- and include that notice with
every copy you distribute.

GPL backends (RustBlender, Blosm) are optional and external: distributing
them triggers GPL source/license duties for those components. PartCrafter
is on commercial HOLD. Infinigen output license is unclear (internal only).
Mesh2Motion assets are per-asset CC0/CC-BY/CC-SA. OSM data is ODbL with
attribution. Blender is a trademark of the Blender Foundation; 5T3D and
RustBlender are not made or endorsed by the Blender Foundation.
