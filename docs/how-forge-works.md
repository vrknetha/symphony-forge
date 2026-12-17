# How Forge works

This page walks through the ten stages of Forge in order, from an idea to a released change. Each stage answers the same five questions: what happens, who does it and on which model, what you do, what can stop it and what happens next, and where to look.

## 1. Idea

- **What happens:** `forge start` normally picks a **fix** (a small change to five or fewer code files with no interface change). A new interface or a larger feature gets a **story** (a planned change that needs a written plan before building).
- **Who does it and on which model:** A read-only explorer agent sorts the idea. It uses the `explore` model set for the repository's non-design builder family.
- **What you do:** Describe the problem in your own words. Say "later" to save the idea for later. Forge chooses the path for you.
- **What can stop it and what then:** If Forge cannot tell what the problem is, it saves one **discovery** question. Your answer lets the agent start again.
- **Where to look:** Read the reason printed by `forge start`. Later, `forge next` shows the idea and any unanswered question.

Details: [The two lanes](guide.md#the-two-lanes)

## 2. Plan

- **What happens:** A story plan says what will change, why it matters, how you will know it works, and which parts builders can work on independently.
- **Who does it and on which model:** The background runner (the Forge process that manages work automatically) starts a planner from the non-design builder family. The planner uses that family's **design model** to write the plan.
- **What you do:** You can close the chat. The runner prepares the plan and sends a notice when it needs a decision or your approval.
- **What can stop it and what then:** A missing screen design or product decision can stop the story. Supply the design or answer the question so planning can continue.
- **Where to look:** `forge next` points to the story plan. The plan's Notes section keeps questions, answers, and choices made during planning.

Details: [How a story runs](guide.md#how-a-story-runs)

## 3. Cold read

- **What happens:** A second agent reads the plan before you approve it. It looks for gaps, such as whether "export search results" means every match or only the current page.
- **Who does it and on which model:** With both tools enabled, Forge normally picks the other model family and keeps that reader for repairs. New repositories use Codex Terra at max effort or Claude Sonnet at high effort.
- **What you do:** The planner answers routine findings. You decide when a proposed answer changes what users get.
- **What can stop it and what then:** Blocking findings start another read. At the round limit, open story findings become checks that builders must prove. Newly raised serious harm can earn one extra read.
- **Where to look:** The story's `plans/<KEY>.read.md` file holds the findings. The plan's Notes section explains what changed and why.

Details: [The cold read bar](guide.md#the-cold-read-bar)

## 4. Your approval

- **What happens:** You approve **What changes for you** and **Done when** (the list of results that show the work is finished). Builders can refine internal details under those promises without another approval.
- **Who does it and on which model:** Only the owner can approve. No model approves a plan. The chat records your decision. A fix skips story planning and approval.
- **What you do:** In Claude Code, approve in Plan Mode. In a regular Codex chat, type the displayed approval line. Codex Plan Mode can ask you directly.
- **What can stop it and what then:** A wrong approval code or a changed promise leaves the story waiting. Read the current wording and use its matching approval line.
- **Where to look:** `forge next` shows the waiting story, the plan to read, and the exact approval prompt.

Details: [How a story runs](guide.md#how-a-story-runs)

## 5. Build

- **What happens:** Each ready part gets its own Git **branch** (a separate line of work) and its own folder. The runner fills free builder and test places as earlier parts finish.
- **Who does it and on which model:** Codex, Claude, or Antigravity runs the build using the configured build, design, or lightweight fix model. Codex can use an in-chat helper or its app server. Claude uses its agent software when installed, or a helper in Claude Code.
- **What you do:** You can leave the build running. The runner can answer up to two builder questions per item from the repository, the approved plan, or recorded decisions.
- **What can stop it and what then:** If those sources leave a choice open, Forge asks you. That item waits while unrelated ready work continues.
- **Where to look:** `forge next` shows free places and the runner's next action. `forge board` opens a local status page showing the work in progress.

Details: [Workers and conversations](guide.md#workers-and-conversations)

## 6. Review

- **What happens:** A fix gets one full review. A story part normally gets up to two. For problems in normal use, **Gain** measures how much a repair helps, **Work** measures its cost, and **Harm** measures what breaks if it stays. Harm 4–5 or Gain 5 blocks the merge. Smaller findings can be fixed now, saved for later, or recorded.
- **Who does it and on which model:** Autoreview (Forge's automated code review step) runs the review. With both tools enabled, Codex reviews Claude and Antigravity builds. Codex builds also default to Codex. New repositories use Terra at max effort for Codex review.
- **What you do:** You can choose a different reviewer family for your clone in `forge.local.toml`. An explicit choice must be independent of the builder.
- **What can stop it and what then:** Later rounds revisit earlier findings and new urgent defects. At the round limit, ordinary findings become follow-ups. An urgent defect or an unmet promise can need your decision.
- **Where to look:** The **pull request** (the proposed change waiting to join the default branch) shows each finding's severity and whether it blocks the merge.

Details: [How Forge weighs a note](guide.md#how-forge-weighs-a-note)

## 7. Tests

- **What happens:** Pull requests normally run related tests. With `test_select = "small"`, Forge's pytest picker runs changed tests, tests named as proof, and required basic tests.
- **Who does it and on which model:** No model runs the tests. The repository's test command runs on the laptop or in GitHub's automated checks (**CI**, continuous integration). Test results come from that command.
- **What you do:** You approve switching to small test sets. Keep the full test suite nightly and before release. In laptop mode, `forge next` prompts you when the daily run is due.
- **What can stop it and what then:** Forge can rerun identified failing pytest cases on the default branch. If **all** of them fail there too, affected items wait for one shared fix, then resume after it merges.
- **Where to look:** Read the pull request for its checks. A failed full run appears under **Needs you** on the board with a link to the run.

Details: [Closing](guide.md#closing)

## 8. Merge

- **What happens:** Once the review clears and required checks pass, Forge marks the pull request ready to join the default branch.
- **Who does it and on which model:** A person merges by default. No model is needed. With `merge = "agent"` on the default branch, the runner uses `forge merge` to check and merge it.
- **What you do:** In human mode, open the ready pull request and click **Merge**. The runner notices the merge and starts newly unblocked work.
- **What can stop it and what then:** A failed full run on the default branch holds story merges. A repair fix can still merge. A passing full run clears the hold.
- **Where to look:** `forge next` lists ready pull requests. After the last part merges, `forge next` and the board show the story's outcome.

Details: [Merging a ready item](guide.md#merging-a-ready-item)

## 9. Release

- **What happens:** A **release tag** names a version in Git. A merged change waits for a tag that includes it.
- **Who does it and on which model:** The maintainer pushes the tag. Forge uses Git history to list what ships. Forge's own maintainers also publish the release notes from the tagged commit.
- **What you do:** When releasing, check both lists printed at tag push: the changes in this version and the ideas still open.
- **What can stop it and what then:** The tag must point to a commit in the default branch's first-parent history. Use a cut commit with its own passing full suite and checked release notes.
- **Where to look:** Open **Releases** on the board for the next release's contents and readiness, plus earlier tagged releases.

Details: [Releasing Forge](guide.md#releasing-forge)

## 10. Ideas tracked until shipped

- **What happens:** Ideas can be saved for later, waiting for an answer, on the roadmap, planned, approved, in progress, held, or merged and awaiting release.
- **Who does it and on which model:** Forge works out each state from Git and the local ideas file. No model is needed. A release tag tells Forge which merged changes have shipped.
- **What you do:** You choose whether to start, hold, or drop stalled work. A partly merged story can be held for later.
- **What can stop it and what then:** After three days without progress on approved or started work, an active runner can send one reminder per day. The reminder leaves the decision with you.
- **Where to look:** A new coordinator chat shows open counts by state, held titles, and the number awaiting release. It names up to three stalled items. `forge next` gives the full list.

Details: [Forge commands](commands.md)
