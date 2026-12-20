# Screenshots

All screenshots were rendered offscreen (`QT_QPA_PLATFORM=offscreen`) from a live test home using real Borg, Hermes, and Bridge runs on 2026-12-20. They are stored as WebP (quality 86) to keep the repository small. Image dimensions are unchanged: 1480x940 for the main window and 940x880 for the Setup dialog. The screenshots were not viewed on a physical monitor.

| Screenshot | What it shows |
| --- | --- |
| ![Personal empty state](screenshots/01-personal-empty.webp) | Personal empty state with live service checks |
| ![Personal run](screenshots/02-personal-conversation.webp) | A real Personal run returning `PERSONAL READY` |
| ![Coding Build run](screenshots/03-coding-build-conversation.webp) | A verified Coding Build run on the demo project |
| ![Run Timeline](screenshots/04-run-timeline.webp) | Real Hermes events and approval decisions |
| ![Changes](screenshots/05-changes.webp) | Applied patch diff from Tim's Bridge |
| ![Artifacts](screenshots/06-artifacts-verified.webp) | Check result marked VERIFIED from real exit code 0 |
| ![Setup live checks](screenshots/07-setup-live-checks.webp) | Coding live checks: Hermes, provider, and Bridge all LIVE |

Asset optimization: the seven original PNG files totaled 1,359,613 bytes (1.36 MB). The seven WebP files total 586,756 bytes (0.56 MB), a reduction of 772,857 bytes (56.8%). All markdown references point to the WebP files.
