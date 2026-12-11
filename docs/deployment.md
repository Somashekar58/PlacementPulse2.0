# Deployment

## Render free web service

The `render.yaml` blueprint deploys the dashboard and API together as one Python web service on Render's free plan. It uses one Uvicorn worker, caps concurrent requests, and warms FastEmbed's ONNX model during the build so the first chat request does not need a network download. App startup leaves the embedding model unloaded so Render health checks stay light within the 512 MB runtime limit. The model and Chroma index are local CPU resources; no paid database or persistent disk is required to serve the committed placement dataset.

### Create the separate repository

Use the `render-repository/` folder at the project root as the standalone deployment repository. It has its own `.git` directory and excludes `.env`, local model files, virtual environments, and source workbooks. Create a new empty GitHub repository, then run these commands from `render-repository/`:

```powershell
git remote add origin https://github.com/YOUR_USERNAME/PlacementPulse-Render.git
git push -u origin main
```

In Render, select **New + > Blueprint** and connect that repository. Render reads its `render.yaml`.

### Environment variables

| Variable | Required | Value |
| --- | --- | --- |
| `GROQ_API_KEY` | Yes for generated answers and voice transcription | Create a key in the Groq console; store it as a secret in Render. Without it, grounded fact fallback works, but generation and speech-to-text do not. |
| `APP_ENV` | Set by `render.yaml` | `production` |
| `MODEL_CACHE_DIR` | Set by `render.yaml` | `.model_cache` |
| `PROCESSED_DIR` | Set by `render.yaml` | `data/processed`, the committed dashboard and retrieval snapshots. |
| `ADMIN_PASSWORD` | Optional | Strong unique password to enable `/admin/ingest`; leave unset to keep coordinator uploads disabled. |
| `GEMINI_API_KEY` | Optional | Gemini API key for secondary answer generation if Groq is unavailable. |
| `UPSTASH_REDIS_REST_URL` | Optional | Upstash Redis REST URL for shared chat caching and rate limits. Set together with its token. |
| `UPSTASH_REDIS_REST_TOKEN` | Optional | Matching Upstash Redis REST token. |
| `API_BASE_URL` | No | Leave blank for the combined Render app. Set only when hosting the UI separately. |
| `ALLOWED_ORIGINS` | No | Leave blank for the combined Render app. For a separate frontend, use its exact HTTPS origin(s), comma-separated. |

Render provides `PORT`; do not set it manually. `render.yaml` sets `APP_ENV` and `MODEL_CACHE_DIR`; add the other variables under the service's **Environment** page. The browser uses the same origin for API requests in this deployment, so the `API_BASE_URL` and CORS settings can remain empty.

If startup reports `Missing data file: charts.json`, confirm the service is deploying the latest commit from the standalone repository and that `PROCESSED_DIR` is `data/processed`. The committed `data/processed/charts.json` snapshot must be present in that repository; redeploy after correcting the repository or service environment.

### Free plan storage limits

Render's free service filesystem is ephemeral. The committed dashboard snapshots and Chroma index are available after every deploy, but files uploaded through `/admin/ingest` and generated replacement datasets can disappear on a restart or redeploy. Keep `ADMIN_PASSWORD` unset unless you accept that limitation; durable workbook updates require storage outside the free service filesystem.

The free web service may sleep when idle. Its health check is `/health`; the first chat after a cold start initializes Chroma/BM25 and loads the pre-cached embedding model. Browser voice capture uses the microphone permission, Groq transcription requires `GROQ_API_KEY`, and neural speech playback uses the external Edge TTS service.

## Static dashboard and API split

The dashboard can alternatively be built for Cloudflare Pages or GitHub Pages. Set `API_BASE_URL` to the Render API origin before building, then set `ALLOWED_ORIGINS` on Render to the exact frontend origin(s):

```powershell
$env:API_BASE_URL = 'https://your-placementpulse-api.onrender.com'
python scripts/build_static.py
```

Deploy the generated `dist/` directory. It contains the static UI and precomputed chart/ranking snapshots. Rebuild and redeploy after changing the placement dataset.

## Verification

Run the test suite with:

```powershell
python -m pytest -q
```
