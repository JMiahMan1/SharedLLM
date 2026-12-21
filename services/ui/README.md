# Jarvis UI

React + TypeScript + Vite frontend for Jarvis, built for web and Capacitor mobile targets.

## Development

From `services/ui`:

```bash
npm install
npm run dev
npm run build
npm run test
```

## Notes

- App routes and feature pages live under `src/pages`, `src/components`, and `src/features`.
- API calls go through the gateway; see service docs in `docs/` for feature behavior.
- Android/Capacitor platform code lives under `android/`.

## Mandatory UI Viewport & Responsive Gate

Every UI change MUST be verified at Desktop (`1440x900`), Tablet (`820x1180`), and Mobile (`390x844`) viewports with zero horizontal overflow (`document.documentElement.scrollWidth <= window.innerWidth`). Also run:

```bash
npm run gen:theme-css
npm run typecheck
npx eslint <changed-files>
```
