# Screens: runner terminal view

The owner saw these designs on the design page on 7 Dec 2026 and said yes to them.
Page: https://claude.ai/artifact/L1MhNFKaAFfG39fCr4YJWZ
Item names, numbers and times are sample data.

Owner choice (7 Dec 2026): the view opens with `forge next --watch`; there is no new command.

Images: t-run-1.png (work is running), t-run-2.png (something needs you),
t-run-3.png (nothing running), t-run-4.png (Forge did not answer)


Opens with `forge next --watch` (no new command). Closes with q or Ctrl+C. Closing the view stops nothing. It refreshes every 5 seconds. Same words and order as the Claude Code pane (FORGE-PANE-1).

Work is running:
```
Forge · symphony-forge · this laptop                 18:52
Nothing needs you.

BUILDING
● Run Forge tests faster and offline
  Part 1 of 3 · Round 1 · 12 min · editing tests/conftest.py
● Simplify agent calls and speed up documentation reviews
  Part 1 of 5 · Round 2 · 4 min · running checks

TESTS
● Show late orders  in sippo
  Round 2 · 212 of 640 tests · 3 min

REVIEW
● Catch more test failures before they reach main
  Round 1 · 9 min

WAITING
○ One work queue with an order the owner can change
  Waiting for a free place · 2 min

Builds and reviews 3 of 4 · Tests 1 of 2
q close · Ctrl+C close
```

Something needs you (shown at the top, in bold):
```
2 items need you
1 Install optional Forge features on demand
  Plan ready for approval. Approve it in your coordinator chat.
2 Forge orders queued work that changes the same files
  Question: can you add the terminal flow for combining items?
```

Nothing running:
```
Nothing is running. Nothing needs you.
Last merge: Remove forge migrate, 14 min ago.
```

Forge did not answer:
```
Last update 2 min ago. Forge did not answer.
```

Narrow terminal: titles end with "…"; each run is still two lines; the meters line drops.
