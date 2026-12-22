# OntoGraph Website

Isolated Astro 5 + React 19 + Tailwind CSS v4 static marketing and documentation site. Zero runtime backend, zero external font CDN calls, and completely separate from the Python package.

## Deploy on Vercel

### Option A — Recommended (`Root Directory: website`)
1. Import the GitHub repository in Vercel.
2. Set **Root Directory** to `website`.
3. Leave all other fields at their defaults — Vercel reads [`vercel.json`](vercel.json) (`framework: astro`, `npm ci`, `npm run build`, output `dist`, clean URLs, immutable asset caching, security headers).
4. Optional environment variable: `SITE_URL` (defaults automatically to `https://$VERCEL_PROJECT_PRODUCTION_URL` on Vercel).

### Option B — Repo root fallback
If **Root Directory** is left empty (`.`), the repository-root [`../vercel.json`](../vercel.json) runs `npm --prefix website ci && npm --prefix website run build` and serves `website/dist`. The root [`../.vercelignore`](../.vercelignore) excludes Python source, tests, docs, datasets, and model artifacts from CLI uploads.

### CLI preview
```bash
cd website
npx vercel
```

## Local development

Requires Node.js `>=20.3.0`.

```bash
cd website
npm ci
npm run dev        # local dev server
npm run typecheck  # strict TypeScript check
npm run build      # static build into dist/
npm run preview    # serve dist/ locally
```

## Regenerating real demo data

Interactive playground responses and benchmark tables in `src/data/` are exported from the local OntoGraph package and phase reports (never fabricated):

```bash
# Run from the repository root
uv run --offline --locked --extra dev --extra mcp python scripts/export_website_demo_data.py
```
