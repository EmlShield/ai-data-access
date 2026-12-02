import { Hono } from "hono";

// The AI layer's HTTP app. For now it only has a health check, so CI has real code to test.
export const app = new Hono();

app.get("/health", (c) => c.json({ status: "ok" }));
