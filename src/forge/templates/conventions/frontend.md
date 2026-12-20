# Frontend (React with Vite)

How the standards page's frontend rules look in the React app. Read it when your task adds or
changes a screen.

## Layout

The starter keeps the web build setup, theme and API client, but has no route table, app shell or
screens. Before adding screens, use the app's existing design. If it has none, draft one on a
design canvas from the client's design system in Claude (its link is in
`docs/design/design-system.md`); the approved theme is `docs/design/tokens.json`, copied into
`index.css`. Use a neutral design when there is no brand. As the agent builds each API a person uses, it builds that screen in the client's design.
Webhooks, endpoints only agents or other systems call, and background jobs get no screen.
This layout shows where the agent adds screens.

```
apps/web/src/
  app.tsx           React Router route table, added with the first screen
  main.tsx
  components/app-shell.tsx, added with the first screen
  index.css         app theme
  pages/            screens added with their APIs
libs/<module>/web/src/
  hooks/
  pages/            screens added with the module's APIs
libs/core/web/src/
  api-client.ts
  query-client.ts
  route-error-page.tsx
libs/shared/ui/src/
  components/ui/    shadcn/ui components
  components/       shared screen parts
  components/states.tsx  LoadingState, EmptyState and ErrorState
  hooks/
  lib/utils.ts
```

An app made before this layout keeps its own folders and schema; follow the folders it has.

Each module's error codes, user messages, request schemas and types live in its contracts library.
General helpers live in `libs/shared/util`, imported through `@app/shared-util`. Shared screen parts
live in `libs/shared/ui`, imported through `@app/shared-ui/components/*`. Add shadcn/ui components with
`npx shadcn@4.21.4 add <name> --cwd libs/shared/ui` when the app has that library. Use one fetch
wrapper from `libs/core/web` for the base URL and auth header. It unwraps the response envelope,
throws errors, and sends an `x-correlation-id` header.
Module web libraries use other modules only through their contracts; they do not import another
module's web or server library.

Start with React Router for the app shell, sign-in, protected routes, and 404/403
pages.

## Server data

Each resource gets small hooks over TanStack Query, next to the screens that use them:

```tsx
export const useOrders = (after?: string) =>
  useQuery({ queryKey: ['orders', { after }], queryFn: () => api.get(after ? `/orders?after=${after}` : '/orders') });

export const useCancelOrder = () => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.post(`/orders/${id}/cancel`),
    onSuccess: () => client.invalidateQueries({ queryKey: ['orders'] }),
  });
};
```

Never fetch in `useEffect`, and never copy server data into component state: TanStack Query
already caches it and tracks loading and errors.

## Components

- React Compiler is on (`babel-plugin-react-compiler` in the Vite config) and memoizes. Do not add
  `useMemo`, `useCallback` or `React.memo`. The shadcn/ui copies in
  `libs/shared/ui/src/components/ui/` keep theirs.
- Pass layout content as `children`.
- Build parts that share state as a compound component: one parent holds the state in a context,
  and its parts (`<Filters>`, `<Filters.Status>`) read it.
- Put logic that renders no markup in a custom hook.
- Do not add a boolean prop that switches a component between modes (`<Card compact>`,
  `isEditing`). Make two components, or a compound component.

## Web address

Keep filters, tabs, sort order and the page cursor of a list in the web address. Read them through
React Router's `useSearchParams`, and update the query parameters when the view changes. Reloading
the page or sharing its link must show the same view. Keep local state only for values a shared
link does not need to reproduce.

## Route error pages

Use React Router's data router (`createBrowserRouter` and `RouterProvider`). Give each route its
own `errorElement`, so a crash on one screen shows that route's error page and the other screens
keep working. The error page says what happened and how to try again or open another screen.
Keep each screen's data-loading error state too.
In an app that has `libs/organisations`, the route error page reports the crash once. Let the
crash reach that page instead of reporting it again in the component.

## Screens

- Each screen that loads data renders its loading, error and empty states. The error message comes
  from the API's `message`, which already says what to do next; the empty state says what the
  screen is for and offers its first action.
- In an app that has `libs/shared/ui/src/components/states.tsx`, a screen that loads data renders
  `LoadingState`, `ErrorState` (`message` from the API's `message`, `onRetry` from the query) and
  `EmptyState`, imported from `@app/shared-ui/components/states`, and builds no loading, empty or
  error markup of its own. Use these parts wherever an app has them. An app without that file
  keeps its own state markup.
- Forms use shadcn Form with react-hook-form and zod, reusing shared validators, and show the API's
  field errors next to their fields.
- Style with Tailwind and the theme's tokens (`bg-primary`, not a raw colour), so the look changes
  in one place.

In an app that has `libs/organisations`, format dates, times, numbers and money only with the
helpers in `@app/shared-util`. Show dates and times in the person's time zone, from their browser.
Each table has an `Export CSV` link to its `GET /<list>/export` route; use the shared export path.

## Pointing at the screen in a demo

A demo build adds the Agentation feedback toolbar, so a salesperson can click an element, write
what's wrong and paste the output to the agent, which then knows exactly which element was meant.
Show it only when `APP_ENV=demo` at run time. The Dockerfile builds the frontend without `APP_ENV`,
so Vite's `import.meta.env` cannot decide this. The served `index.html` carries
`<meta name="app-env" content="%APP_ENV%">`, and the backend replaces the placeholder with `demo`
only if its validated `APP_ENV` is `demo`, and with `production` otherwise. A meta tag, not an
inline script, because Helmet's default content security policy (`script-src 'self'`) blocks inline
scripts. Replace a fixed placeholder, never a value from the request, and do not cache that
response. Keep the dynamic import behind the run-time check so the toolbar never loads in
production. The built assets may contain its lazy chunk.

```tsx
// index.html: <meta name="app-env" content="%APP_ENV%">
// backend: replace %APP_ENV% with APP_ENV === 'demo' ? 'demo' : 'production'
const isDemo = document.querySelector<HTMLMetaElement>('meta[name=app-env]')?.content === 'demo';
const Agentation = lazy(() => import('agentation').then((m) => ({ default: m.Agentation })));

// in App: {isDemo && <Suspense fallback={null}><Agentation /></Suspense>}
```

## Calm screens

- Show the fields the task needs. Use 4 to 7 columns that serve the list's job and put the
  other fields in the record's side panel. Use `RecordList` from
  `@app/shared-ui/components/record-list` where the app has it.
  Reason: people decide faster when they have fewer fields to read.

- Fill in likely values and keep them editable. Use today's date, the signed-in person, the
  value used last time or the only option. Ask for what the next step needs and put optional
  fields under More details. Use `FormSection`, `MoreDetails` and `likelyDefaults` from
  `@app/shared-ui/components/form-section` where the app has them.
  Reason: people type only what is new.

- Keep each screen minimal. Give it one primary action and keep only what serves the screen's
  main job. Reason: the next action is obvious.

## Design and accessibility

- Use no emojis on client app screens, including icons and decoration. Every icon comes from
  the starter's icon library, `lucide-react`; shadcn/ui is set to `lucide`. Keyboard key labels
  such as the Command key symbol (⌘) are not emojis.
- Follow the motion and design-skill rules in the standards page's Frontend section.
- The theme file's `/* Motion (FORGE-POLISH-1) */` section holds the one curve (`ease-out`) and two
  speeds: `150ms` for hover and press (the default of every `transition`), and
  `duration-(--enter-duration)` (`200ms`) for dialogs, side panels and the sidebar. Take them;
  write no literal `duration-<number>`, `ease-linear` or `ease-in-out`, and never `transition-all`:
  name the properties (`transition-[color,background-color,scale]`). Every button-like part has a
  pressed state, `not-disabled:active:scale-97`; a link style and sidebar menu buttons have none.
  The review reports a button-like part with no pressed state.
- A device that asks for reduced motion gets this from one rule in the theme file: every animation
  and transition written in a style sheet ends at once, except spinners. That rule cannot reach
  animation that a script starts. Script animation (the Web Animations API, the Motion library)
  must skip movement when `matchMedia('(prefers-reduced-motion: reduce)').matches` is true (Motion:
  `useReducedMotion`). The review reports a new script animation that does not.
- Every control works with the keyboard and shows visible focus, every input has a label, every
  image has alt text, contrast meets WCAG AA, and anything clickable is a `<button>` or a link.
  shadcn/ui components handle most of this; don't override their accessibility attributes.

## In an app set up before this release

These rules apply to code that a change adds. The app's current code stays as it is, and the
review does not flag it. An app without React Compiler keeps its own memoization, and an app on
<BrowserRouter> keeps it.

Forge never rewrites an app's own shared parts. An older app has none of the motion polish above
and may have no `states.tsx`. Change its shared parts in a normal change when the design check
reports a problem in a file the change touches, or when the person asks. Copy the finished files
from Forge's starter folder, which sits beside this conventions folder: `states.tsx`, `ui/empty.tsx`
and the motion section at the end of `index.css`, under
`starter/libs/shared/ui/src/components/` and `starter/apps/web/src/`.
