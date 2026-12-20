// Starts the AI layer as an HTTP server: npm start (after npm run build). Port: PORT, default 3000.

import { serve } from "@hono/node-server";
import { createApp } from "./app.js";
import { createPool } from "./db.js";
import { createModel } from "./model.js";
import { createAsk } from "./run.js";

const port = Number(process.env.PORT ?? "3000");
const app = createApp(createAsk({ pool: createPool(), model: createModel() }));

serve({ fetch: app.fetch, port }, () => {
  console.log(`AI layer on http://localhost:${port}  (POST /ask, GET /health)`);
});
