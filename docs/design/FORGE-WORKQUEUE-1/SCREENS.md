# Screens: one work queue

The owner saw these designs on the design page on 7 Dec 2026 and said yes to them.
Page: https://claude.ai/artifact/L1MhNFKaAFfG39fCr4YJWZ
Item names, numbers and times are sample data.

Owner choice (7 Dec 2026): on phone width the board's small buttons are 40 px tall instead of 24 px.

## Now page, Queue view (new)

Images: queue-1-desktop.png, queue-1-phone.png

- A Stages / Queue switch on the Now page, with All, Story parts and Fixes filters.
- One row per item: its place, title, kind, a state tag (Building, Can start now, In review,
  Waiting, Needs you, Testing together, Held, Merged) and one line: the next automatic step,
  or what blocks it, or what the owner must do.
- An item the owner moved shows "Moved by you". Items tested together share a group mark.
- The page only shows the order. A line says to change it in the terminal with
  `forge next --move <item> --before <other>`.

## Now page, Stages view (changed)

Images: queue-2-desktop.png, queue-2-phone.png

- As it is today, plus the Stages / Queue switch.

## Terminal: see the queue and move an item

Images: queue-3-desktop.png, queue-4-desktop.png, t-queue-1.png, t-queue-2.png


View: `forge next --queue`. Move: `forge next --move <item> --before <other>` or `--after <other>`. No new command.

```
$ forge next --queue
9 items · Forge starts the highest item that can start

 1 Run Forge tests faster and offline           building · part 1 of 3
 2 Simplify agent calls…                        in review · round 2
 3 Install optional Forge features on demand    waiting for a free place
 4 One work queue with an order…                needs you: answer a question
 5 Forge orders queued work…                    waiting for item 1 on tests/conftest.py
 6 Remove forge migrate                         planning
 7 New stories branch from the local default    merged · removing its folder
 – Keep builds running in AWS…                  held by you on 2 Dec
```

```
$ forge next --move FORGE-FILEQUEUE-1 --before FORGE-TESTSETUP-1
Moved "Forge orders queued work that changes the same files" from 5 to 1.
It still waits for item 2 on tests/conftest.py, so Forge starts item 3 next.
```
`forge next` shows the first five rows and "forge next --queue shows all 9".
