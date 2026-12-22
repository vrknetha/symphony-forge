# Testing

How the standards page's test rules look on this stack. Read it when your task adds tests or
changes how they run.

Tests check behaviour at the boundary the user touches, never internal record formats or private
calls. A behaviour-preserving refactor must not break a test; use the owning boundary instead.

## The one test command

The root `package.json` runs the lint, type-check, API, hook and browser tests:

```json
{ "scripts": { "test": "corepack pnpm run lint && corepack pnpm run typecheck && corepack pnpm run test:api && corepack pnpm run test:hooks && corepack pnpm run test:browser" } }
```

Nx builds and type-checks `apps/web` and `apps/api`. The API tests use a real Postgres database.
The browser tests use Playwright against the running web app.

Run `COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm test` for lint, type checks and the API, hook
and browser tests. Set forge.toml's `test` to `node scripts/test.mjs --group {group}/{groups}`. This script installs
dependencies and builds the apps. On Ubuntu, run `sudo apt-get update` immediately before
`COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm exec playwright install --with-deps chromium`.
The script starts a fresh test database and app, then runs the root test script.
Forge setup and upgrade write the package refresh into the one `tests` check and the nightly
workflow for Playwright. Run `forge sync` to refresh the workflow at the current Forge version.
Set a separate change command that excludes browser steps:

```toml
test = "node scripts/test.mjs --group {group}/{groups}"
fast_test = "node scripts/test.mjs {base} --group {group}/{groups}"
```

The script's base-argument mode must omit browser tests and their installation, even when shared
settings select all other tests. Its no-base mode must run the full browser suite nightly.
For an existing app, ask the owner before this script or settings change.

## End-to-end tests

Every Done-when item needs an end-to-end test through the real entry point when it changes runtime
behaviour: Forge's own command; for client apps, the running API with a real database and user
flows in a browser through Playwright. Settings, docs, deletions and test-only items are proven by
the check the item names. Fake only third-party services at their edge. Unit tests are only for pure logic with
many cases, never an item's only proof. Review reports an item proven only by unit tests as a P1
`Not done` and never asks for unit tests of helpers.

An item with no UI gets a Supertest test through HTTP when it changes runtime behaviour, against
the running API at `baseUrl` and a real database (see database.md): one per Done-when item, not one
per function. Settings, docs, deletions and test-only items get none; they are proven by the check
the item names. Create its data through the running app's API:

```ts
it('cancels an order that has not shipped and persists the change', async () => {
  const order = await request(baseUrl).post('/api/v1/orders')
    .set(signedInAs(userId)).send({ /* valid order fields */ }).expect(201);
  expect(order.body.data.cancelledAtUtc).toBeNull();
  const res = await request(baseUrl)
    .post(`/api/v1/orders/${order.body.data.id}/cancel`).set(signedInAs(userId)).expect(200);
  expect(typeof res.body.data.cancelledAtUtc).toBe('string');
  expect(Number.isNaN(Date.parse(res.body.data.cancelledAtUtc))).toBe(false);
  const reloaded = await request(baseUrl)
    .get(`/api/v1/orders/${order.body.data.id}`).set(signedInAs(userId)).expect(200);
  expect(reloaded.body.data.cancelledAtUtc).toBe(res.body.data.cancelledAtUtc);
});

it('refuses cancelling another user order and leaves it unchanged', async () => {
  const order = await request(baseUrl).post('/api/v1/orders')
    .set(signedInAs(userId)).send({ /* valid order fields */ }).expect(201);
  expect(order.body.data.cancelledAtUtc).toBeNull();
  const denied = await request(baseUrl)
    .post(`/api/v1/orders/${order.body.data.id}/cancel`).set(signedInAs(otherUserId)).expect(404);
  expect(denied.body.error.code).toBe('ORDER_NOT_FOUND');
  const unchanged = await request(baseUrl)
    .get(`/api/v1/orders/${order.body.data.id}`).set(signedInAs(userId)).expect(200);
  expect(unchanged.body.data.cancelledAtUtc).toBeNull();
});
```

Cover the refusals the story cares about the same way: another account's order gets 404, so its
existence doesn't leak (see security.md), and bad input gets 400.

### Scenarios, assertions and smoke checks

- **Plan scenarios and assertions before coding:** each runtime Done-when item's details name the
  primary end-to-end user or caller scenario, 1–2 realistic mid-flow transition or failure
  scenarios (such as switching a setting, role or provider mid-flow, reloading mid-form, retrying
  after failure, unauthorized access or upgrading live data), and the exact observable assertions.
- **Assert real product outcomes, not hollow signals:** assert user-visible state and persisted
  state after reload or re-query (never only status codes, non-empty checks or mock calls).
  Failure and refusal tests must assert both the clear error or reason and that no partial state
  leaked or changed. For client apps, prefer a multi-step user journey across screens, API and DB
  over disconnected single-step mocks.
- **No internal-module monkeypatching:** never monkeypatch internal module attributes
  (`module.sys`, `module.os`, private module helpers) to simulate behaviour. Such patches hide real
  wiring bugs or go silently false-green across platforms and refactors. Fake only third-party
  services at their edge, keeping the test-only route exception for moving the clock where no real
  API exists.
- **Built-artifact smoke check when selective CI omits it:** when a change edits packaging, build
  configuration, entry points or the app shell/routing, name one built-artifact smoke check in the
  task's `Done-when details` and `Tests` column (for Python packages, install/import and run the
  CLI from a built wheel outside the checkout; for client web apps where selective `fast_test`
  omits browser/build checks, run `pnpm run build` plus a Playwright smoke check against the built
  app, or `node scripts/test.mjs`). The builder runs it locally and records the result in a
  separate `Smoke check:` paragraph before `Proof list:` in the commit body and in the handoff,
  keeping the named runtime test in `Proof list:`. Never add a `check:` line inside `Proof list:`
  for a runtime item (neither replacing nor alongside its named runtime test). Keep existing
  `fast_test` commands unchanged.

## Browser tests

Every user-facing Done-when item gets one Playwright test when it changes runtime behaviour, walking
the flow in a browser against the running app and API. Add or update the test when changing a flow,
including an old flow the story touches for the first time. Follow the
playwright-tests skill (`.codex/skills/playwright-tests/SKILL.md`) when changing the tests or their CI.
Find elements by role and label:

```tsx
await page.getByRole('button', { name: 'Cancel order' }).click();
await expect(page.getByText('Order cancelled')).toBeVisible();
```

Each screen of the app gets one rendered check in the same browser tests. Import `checkScreen` from
`.forge/design/render-check.mjs` and call it once for each listed screen:

```ts
import { checkScreen } from '../../../.forge/design/render-check.mjs';

test('renders orders', async ({ page }) => { await checkScreen(page, { name: 'orders', path: '/orders' }); });
```

It opens the screen in its loaded state, in light and dark, at 1440 pixels. Add `phone: true` when the
brief's `## Answers` gives `Phone view: desktop and phone` or `yes`. It then also checks at 375 pixels.
Leave it out for any other answer or no answer. A new app asks about phone view before the build.
An existing app asks at the next screen change. List every screen when adding the first tests to
a sample-data prototype.
`path` is the address the screen ends on. A hash counts as part of it only when `path` has one.
Sideways overflow, cut text, low contrast or ending on a different screen fails the test.
To set one kind aside for one screen, add `waive: { 'cut-text': '<the reason>' }`.
`checkScreen` saves a screenshot per width in the git-ignored `.forge/screens/` folder. Use only
test data in screenshots. In CI-test repos, leave required tests to pull request CI. Forge's
managed test job uploads `.forge/screens/*.png` when the configured pull request command passes
and writes screenshots. A group that reuses test proof or produces no images uploads nothing.
Review uses images from the matching CI run when available. In local-test repos, review uses
screenshots made after the reviewed commit.

Keep browser tests and each screen's rendered check in the full test command and nightly full
run, outside `fast_test`, even when shared settings select all other tests. This is the default
for Forge's separate browser job. When splitting an adopted app's combined test script, keep its
existing browser steps in the quick command for the pull request check.
On Windows, a builder's bare `forge test` skips separate Playwright or Cypress steps, including
steps reached through one package script. A step that reaches the runner through another file
still runs. Pull request checks, close and full runs keep their configured browser steps.
Pull request CI runs the desktop Playwright project. Nightly runs all projects. Playwright runs in
parallel workers with zero retries: an intermittent failure fails the check. Fix its cause by
waiting for real app state, never by adding a fixed sleep. A minimal config is:

```ts
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  retries: 0,
  use: { baseURL: 'http://localhost:5173' },
});
```

The test command above starts the app with Compose. If the app starts outside Compose, configure
Playwright's `webServer` instead. A Node client's generated `tests` job has a 60-minute cap; split a
suite that outgrows it into groups within the same check.

For an existing app, add a browser test for each new or changed flow. An untouched old flow gets
its test when a story first changes it; do not backfill untouched flows.

Each event handler gets an idempotency test (the same event twice runs once) and a failure test.

## Test data

Each test file owns its data so files can run at the same time. Before a shared reset in
`beforeEach`, await all outstanding jobs, `waitUntil` work, alarms and Durable Objects still
running after a timeout. Reset only that file's data. If a global reset forces serial files,
repair it first and measure again. Never hide leftover work with `INSERT OR IGNORE`, upserts,
random keys, blind retries or a serial suite.

- Each test run uses a fresh database. Seed the database directly only for the initial fresh
  data, one base seed per worker. All other test setup goes through the app's real APIs,
  including admin APIs, user APIs and webhooks. Use a test-only route only for what no real API
  can do, such as moving the clock, and say why in the helper.
- Demo data stays out of tests. Run the demo loader on the demo host only (see demo-data.md).
- Unit tests for pure logic with many cases (a price rule, a date calculation) need no database.
- No sleeps: wait for the thing itself (`findBy...`, an awaited promise).

## Selection and parallel files

Shared setup and helpers must not import the app entry or the whole app: one dependency change
can then select almost every test. Fix those imports, not the list of changed source files.
Selection follows the real import graph. Never drop changed files from `vitest related` or
replace them with area names: that loses integration tests importing an API through its index.

Keep a table of slow tests (harness, build and bundle checks) and each test's input paths. Run
them on a pull request only when an input changes, and always nightly. A test that starts scripts
has no import to follow: list its inputs and explicitly select it when they change. Excludes use
`**/<file>` because each Vitest project collects from its own root. Feed the gate's excludes into
the Vitest config's `exclude`, not `--exclude`, which related and per-project runs can ignore.

Select each test file once per CI job. Do not run a whole project's files again as related tests;
still select other projects' related files. Selection tests run the whole chain, from the CI
wrapper's document-only decision to the inner picker, including executable documents and
contract inputs. Tests starting a picker or script that reads `FORGE_GROUP` and `FORGE_GROUPS`
set both themselves, so the CI job's group cannot silently narrow their proof.

Before adding a process-per-runtime launcher, check the runner's own file isolation. Vitest's
default `isolate: true` and Cloudflare's pool give each file its own worker, Miniflare and
temporary storage. Try file parallelism and a bounded `maxWorkers` first. In CI, start with one
worker per runner-slot core; cap total workers across processes by cores and measured peak
memory, including memory-backed temporary storage. A timing assertion's bound sits between the
good and bad cases, with room for a loaded machine. A worker-count change needs one parallel
run of timing tests as proof.

For time-based Vitest groups in an existing app, ask the owner and make a fix. Copy the
TypeScript starter's `scripts/test-groups.mjs`, `scripts/timed-sequencer.mjs` and the `--group`
handling in `scripts/test.mjs`. Register `sequence: { sequencer }` in each grouped Vitest config.
Count files before passing `--shard`: use no more groups than files.
When the job's group exceeds that count, skip only this Vitest invocation.
Continue with the job's other test runs. Fail clearly for zero files and leave no group in use
empty. Each group gets its own setup.
Through the settings fix, put `{group}` and `{groups}` in `test` and `fast_test`. Add a refresh
command that writes `test-timings.json` from Vitest's JSON report and commit it through a fix.
No CI job refreshes times or opens a pull request. Python pytest groups keep their existing split.
