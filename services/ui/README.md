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
