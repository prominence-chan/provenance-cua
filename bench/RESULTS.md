# Token benchmark

Tokens of the tool replies an agent reads per task (tiktoken cl100k_base). Stock axline: a real run of its MCP server on the same tasks. Naive loop: one full-screen screenshot per action + 1 (1710x1112 pt Retina screen = ~1534 image tokens each at Claude's limits, ~1049 if downscaled to 1024x768 first).

| task | ok | ran in background | calls | provenance-cua tokens (chars) | stock axline: ok, calls, tokens (chars) | naive screenshots (XGA) |
|---|---|---|---|---|---|---|
| Calculator: compute 789 × 36 | yes | yes | 2 | **228** (655) | ok, 2, 392 (1314) | 4602 (3147) |
| Finder: rename a file in a temp folder | yes | yes | 2 | **325** (1056) | ok, 2, 623 (2033) | 9204 (6294) |
| Finder: new folder with a name | yes | no (one --foreground batch) | 2 | **278** (915) | ok, 2, 527 (1767) | 7670 (5245) |
| TextEdit: type text, save to a temp folder | yes | no (one --foreground batch) | 5 | **329** (1081) | ok, 9, 1920 (6574) | 16874 (11539) |
| System Settings: read the Appearance mode (read-only) | yes | yes | 2 | **550** (1949) | ok, 3, 1282 (4399) | 4602 (3147) |
| **total** | 5 of 5 | 3 of 5 | | **1710** | 4744 | 42952 (29372) |

provenance-cua: 2.8x fewer tokens than stock axline, 25x fewer than the naive screenshot loop (17x vs XGA).
Stock axline brings the app forward and uses the real cursor and keyboard for every task (0 of 5 in the background). Its TextEdit run needed one extra `observe` because its reply after cmd+shift+g didn't show the go-to sheet.
