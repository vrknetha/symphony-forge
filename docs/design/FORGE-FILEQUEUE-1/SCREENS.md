# Screens: combine two queued items, and undo

The owner saw these designs on the design page on 7 Dec 2026 and said yes to them.
Page: https://claude.ai/artifact/L1MhNFKaAFfG39fCr4YJWZ
Item names, numbers and times are sample data.

Owner choice (7 Dec 2026): Forge combines without asking, tells the owner, and one command undoes it.

Images: t-combine-1.png (notice), t-combine-2.png (undo)


Rule: Forge combines without asking when both items are unbuilt, together change at most five code files and change no interface. It tells you, and you can undo with one command. It asks only when you set `combine = "ask"` in forge.toml.

Notice and `forge next` line:
```
Combined 2 items into one pull request:
  Stopped items show the real reason
  Show the first failing test in the builder brief
3 code files, no interface change. Both stay in the queue, linked to that pull request.
Undo: forge fix split "Show the first failing test in the builder brief"
```

```
$ forge fix split "Show the first failing test in the builder brief"
Split. "Show the first failing test in the builder brief" is its own fix again, at its old place (4).
The pull request keeps only "Stopped items show the real reason".
```
After the build started, the split item restarts from main with its own branch; the pull request keeps the other item's work.
After the pull request merged: "Already merged. Both items are delivered by that pull request. Nothing to split."
