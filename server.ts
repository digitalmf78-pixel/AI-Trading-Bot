import { createHmac, randomBytes, timingSafeEqual, createHash } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";

const PORT = Number(process.env.PORT || 8080);
const OWNER = process.env.GITHUB_OWNER || "digitalmf78-pixel";
const REPOSITORY = process.env.GITHUB_REPOSITORY_NAME || "AI-Trading-Bot";
const GITHUB_TOKEN = process.env.GITHUB_TOKEN || "";
const ADMIN_PASSCODE = process.env.ADMIN_PASSCODE || "";
const SESSION_SECRET = process.env.SESSION_SECRET || "";
const APP_ORIGIN = (process.env.APP_ORIGIN || "").replace(/\/$/, "");
const SESSION_TTL_SECONDS = 30 * 60;
const MAX_BODY_BYTES = 4096;
const attempts = new Map<string, { count: number; resetAt: number }>();

type Json = Record<string, unknown>;

function send(res: ServerResponse, status: number, body: Json, origin?: string): void {
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    ...(origin && origin === APP_ORIGIN ? {
      "access-control-allow-origin": APP_ORIGIN,
      "access-control-allow-methods": "GET, POST, OPTIONS",
      "access-control-allow-headers": "authorization, content-type",
      "vary": "Origin"
    } : {})
  });
  res.end(JSON.stringify(body));
}

function safeEqual(a: string, b: string): boolean {
  const left = createHash("sha256").update(a).digest();
  const right = createHash("sha256").update(b).digest();
  return timingSafeEqual(left, right);
}

function sign(value: string): string {
  return createHmac("sha256", SESSION_SECRET).update(value).digest("base64url");
}

function issueSession(): string {
  const payload = Buffer.from(JSON.stringify({
    exp: Math.floor(Date.now() / 1000) + SESSION_TTL_SECONDS,
    nonce: randomBytes(16).toString("hex")
  })).toString("base64url");
  return payload + "." + sign(payload);
}

function validSession(req: IncomingMessage): boolean {
  const header = req.headers.authorization || "";
  if (!header.startsWith("Bearer ") || !SESSION_SECRET) return false;
  const token = header.slice(7);
  const parts = token.split(".");
  if (parts.length !== 2 || !safeEqual(parts[1], sign(parts[0]))) return false;
  try {
    const payload = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8")) as { exp?: number };
    return typeof payload.exp === "number" && payload.exp > Math.floor(Date.now() / 1000);
  } catch {
    return false;
  }
}

async function readJson(req: IncomingMessage): Promise<Json> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    const part = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += part.length;
    if (size > MAX_BODY_BYTES) throw new Error("BODY_TOO_LARGE");
    chunks.push(part);
  }
  const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("INVALID_JSON");
  return parsed as Json;
}

function clientIp(req: IncomingMessage): string {
  return req.socket.remoteAddress || "unknown";
}

function loginAllowed(ip: string): boolean {
  const now = Date.now();
  const current = attempts.get(ip);
  if (!current || current.resetAt <= now) {
    attempts.set(ip, { count: 1, resetAt: now + 15 * 60 * 1000 });
    return true;
  }
  current.count += 1;
  return current.count <= 6;
}

async function github(path: string, method = "GET", body?: Json): Promise<{ status: number; data: any }> {
  if (!GITHUB_TOKEN) throw new Error("GITHUB_TOKEN_NOT_CONFIGURED");
  const response = await fetch("https://api.github.com" + path, {
    method,
    headers: {
      "accept": "application/vnd.github+json",
      "authorization": "Bearer " + GITHUB_TOKEN,
      "x-github-api-version": "2022-11-28",
      "user-agent": "nse-research-terminal-cloud-run"
    },
    ...(body ? { body: JSON.stringify(body), headers: {
      "accept": "application/vnd.github+json",
      "authorization": "Bearer " + GITHUB_TOKEN,
      "x-github-api-version": "2022-11-28",
      "user-agent": "nse-research-terminal-cloud-run",
      "content-type": "application/json"
    } } : {})
  });
  const raw = await response.text();
  let data: any = null;
  try { data = raw ? JSON.parse(raw) : null; } catch { data = { message: "Unexpected GitHub response" }; }
  return { status: response.status, data };
}

async function dispatchWorkflow(workflow: string, inputs?: Json): Promise<{ ok: boolean; status: number; message: string }> {
  const workflowPath = encodeURIComponent(workflow);
  const runs = await github(`/repos/${OWNER}/${REPOSITORY}/actions/workflows/${workflowPath}/runs?branch=main&per_page=20`);
  if (runs.status !== 200) return { ok: false, status: 502, message: "Could not verify current workflow status on GitHub." };
  if (Array.isArray(runs.data?.workflow_runs) && runs.data.workflow_runs.some((run: any) => run.status === "queued" || run.status === "in_progress")) {
    return { ok: false, status: 409, message: "A scan for this system is already running." };
  }
  const dispatched = await github(`/repos/${OWNER}/${REPOSITORY}/actions/workflows/${workflowPath}/dispatches`, "POST", {
    ref: "main",
    ...(inputs ? { inputs } : {})
  });
  if (dispatched.status === 204) return { ok: true, status: 202, message: "Workflow dispatch accepted by GitHub Actions." };
  if (dispatched.status === 401 || dispatched.status === 403) {
    return { ok: false, status: 502, message: "GitHub rejected the configured token. Check its Actions read/write permission." };
  }
  if (dispatched.status === 404) return { ok: false, status: 502, message: "GitHub workflow or repository was not found; verify backend configuration." };
  return { ok: false, status: 502, message: "GitHub could not start the workflow (HTTP " + dispatched.status + ")." };
}

const server = createServer(async (req, res) => {
  const origin = typeof req.headers.origin === "string" ? req.headers.origin : undefined;
  const url = new URL(req.url || "/", "http://localhost");

  if (req.method === "OPTIONS") {
    if (!origin || origin !== APP_ORIGIN) return send(res, 403, { error: "ORIGIN_NOT_ALLOWED" });
    res.writeHead(204, {
      "access-control-allow-origin": APP_ORIGIN,
      "access-control-allow-methods": "GET, POST, OPTIONS",
      "access-control-allow-headers": "authorization, content-type",
      "access-control-max-age": "600",
      "vary": "Origin"
    });
    return res.end();
  }

  if (origin && origin !== APP_ORIGIN) return send(res, 403, { error: "ORIGIN_NOT_ALLOWED" });
  if (req.method === "GET" && url.pathname === "/api/health") {
    return send(res, 200, { status: "ok", github_configured: Boolean(GITHUB_TOKEN), auth_configured: Boolean(ADMIN_PASSCODE.length >= 12 && SESSION_SECRET.length >= 32) }, origin);
  }

  if (req.method === "POST" && url.pathname === "/api/auth/login") {
    if (ADMIN_PASSCODE.length < 12 || SESSION_SECRET.length < 32) return send(res, 503, { error: "AUTH_NOT_CONFIGURED" }, origin);
    const ip = clientIp(req);
    if (!loginAllowed(ip)) return send(res, 429, { error: "TOO_MANY_ATTEMPTS", message: "Too many attempts. Try again in 15 minutes." }, origin);
    try {
      const body = await readJson(req);
      const passcode = typeof body.passcode === "string" ? body.passcode : "";
      if (!safeEqual(passcode, ADMIN_PASSCODE)) return send(res, 401, { error: "INVALID_PASSCODE" }, origin);
      attempts.delete(ip);
      return send(res, 200, { token: issueSession(), expires_in: SESSION_TTL_SECONDS }, origin);
    } catch (error) {
      return send(res, 400, { error: error instanceof Error && error.message === "BODY_TOO_LARGE" ? "BODY_TOO_LARGE" : "INVALID_JSON" }, origin);
    }
  }

  if (req.method === "GET" && url.pathname === "/api/scans/runs") {
    if (!validSession(req)) return send(res, 401, { error: "AUTH_REQUIRED" }, origin);
    const system = url.searchParams.get("system");
    const workflow = system === "nse-v8" ? "nse-test-scheduled.yml" :
      system === "ecms" ? "ecms-volume-gainers-shadow.yml" : "";
    if (!workflow) return send(res, 400, { error: "INVALID_SYSTEM" }, origin);
    try {
      const result = await github(`/repos/${OWNER}/${REPOSITORY}/actions/workflows/${workflow}/runs?branch=main&per_page=5`);
      if (result.status !== 200) return send(res, 502, { error: "GITHUB_RUNS_UNAVAILABLE" }, origin);
      const runs = Array.isArray(result.data?.workflow_runs) ? result.data.workflow_runs.map((run: any) => ({
        id: run.id, status: run.status, conclusion: run.conclusion,
        created_at: run.created_at, html_url: run.html_url, event: run.event
      })) : [];
      return send(res, 200, { runs }, origin);
    } catch {
      return send(res, 502, { error: "GITHUB_API_ERROR" }, origin);
    }
  }

  if (req.method === "POST" && (url.pathname === "/api/scans/nse-v8" || url.pathname === "/api/scans/ecms")) {
    if (!validSession(req)) return send(res, 401, { error: "AUTH_REQUIRED" }, origin);
    try {
      const body = await readJson(req);
      let inputs: Json | undefined;
      if (url.pathname.endsWith("/nse-v8")) {
        const mode = body.scan_mode;
        if (mode !== "EOD" && mode !== "PREMARKET") return send(res, 400, { error: "INVALID_SCAN_MODE" }, origin);
        inputs = { scan_mode: mode };
      }
      const workflow = url.pathname.endsWith("/nse-v8") ? "nse-test-scheduled.yml" : "ecms-volume-gainers-shadow.yml";
      const result = await dispatchWorkflow(workflow, inputs);
      return send(res, result.status, { message: result.message, accepted: result.ok }, origin);
    } catch (error) {
      const message = error instanceof Error && error.message === "GITHUB_TOKEN_NOT_CONFIGURED" ? "GITHUB_TOKEN_NOT_CONFIGURED" : "GITHUB_API_ERROR";
      return send(res, 503, { error: message }, origin);
    }
  }

  return send(res, 404, { error: "NOT_FOUND" }, origin);
});

server.listen(PORT, "0.0.0.0", () => {
  console.log(`NSE Research API listening on port ${PORT}`);
});
