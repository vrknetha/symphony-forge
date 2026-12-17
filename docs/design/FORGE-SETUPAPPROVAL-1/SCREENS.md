# Screens: approve in your terminal, and set up an existing repo

The owner saw these designs on the design page on 7 Dec 2026 and said yes to them.
Page: https://claude.ai/artifact/L1MhNFKaAFfG39fCr4YJWZ
Item names, numbers and times are sample data.

## Approve a plan in your own terminal

Images: t-approve-1.png (approve), t-approve-2.png (plan changed after you saw it)


The coordinator chat shows the plan and says: "To approve, type in your terminal: forge story approve FORGE-COMPANIONS-1".

```
$ forge story approve FORGE-COMPANIONS-1
Install optional Forge features on demand
Read cold twice · last changed today 18:31

What changes for you
- Teams get a smaller core install and keep using the same commands…
- Existing TypeScript and Python starter repos upgrade without manual setup.

Done when
1. First, measure the named components in the released wheel…
2. …

Approve this plan? Forge then starts building its 3 parts. [y/N] y
Approved. Forge builds in the background and tells you when something needs you.
```

Plan changed after you saw it:
```
This plan changed at 18:40, after it was shown to you. Read it again above.
Approve this plan? [y/N]
```
An agent runs it (no keyboard): "Only a person can approve, in their own terminal. Nothing changed."
Nothing waits: "No plan waits for approval under FORGE-X. Plans waiting: <titles>."

## Set up Forge in an existing repo

Images: t-init-1.png


```
$ forge init
Forge read this repo and suggests:
  Tests         npm test        from package.json "test"
  Agent tools   Claude Code     signed in on this machine
  Builders      Claude
  Merge         by a person     you can change this later in forge.toml
  Main branch   main            from GitHub
Keep these? [Y]es / [e]dit one / [c]ancel  y

Forge needs 2 answers it cannot find in your files:
1 Who approves plans?  [1] me  [2] another person: _
2 Does this app have screens people use?  [y/n] _

Forge makes branch forge/adopt and opens a pull request with these settings.
Nothing changes on main until you merge it. Continue? [Y/n]
```
Cancel at any prompt (c, n or Ctrl+C): "Cancelled. Forge changed nothing in this repo."
Edit one: Forge lists the five rows with numbers; you pick one and type the new value.
