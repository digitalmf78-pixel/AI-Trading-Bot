interface Env {
  GITHUB_TOKEN: string;
  ADMIN_PASSCODE: string;
  SESSION_SECRET: string;
  APP_ORIGIN: string;
  GITHUB_OWNER: string;
  GITHUB_REPOSITORY_NAME: string;
}

type Json = Record<string, unknown>;
const SESSION_TTL_SECONDS = 30 * 60;
const MAX_BODY_BYTES = 4096;
const loginAttempts = new Map<string, { count: number; resetAt: number }>();
const encoder = new TextEncoder();

function base64UrlEncode(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function base64UrlDecode(value: string): ArrayBuffer {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normalized + "=".repeat((4 - normalized.length % 4) % 4);
  const binary = atob(padded);
  return Uint8Array.from(binary, char => char.charCodeAt(0)).buffer;
}

function corsHeaders(origin: string | null, env: Env): HeadersInit {
  if (!origin || origin !== env.APP_ORIGIN) return {};
  return {
    "access-control-allow-origin": env.APP_ORIGIN,
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "authorization, content-type",
    "access-control-max-age": "600",
    "vary": "Origin"
  };
}

function json(data: Json, status: number, origin: string | null, env: Env): Response {
  const headers = new Headers({
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer"
  });
  new Headers(corsHeaders(origin, env)).forEach((value, key) => headers.set(key, value));
  return new Response(JSON.stringify(data), { status, headers });
}

async function hmacKey(secret: string): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

async function sign(payload: string, secret: string): Promise<string> {
  const signature = await crypto.subtle.sign("HMAC", await hmacKey(secret), encoder.encode(payload));
  return base64UrlEncode(new Uint8Array(signature));
}

async function issueSession(secret: string): Promise<string> {
  const nonce = new Uint8Array(16);
  crypto.getRandomValues(nonce);
  const payload = base64UrlEncode(encoder.encode(JSON.stringify({
    exp: Math.floor(Date.now() / 1000) + SESSION_TTL_SECONDS,
    nonce: base64UrlEncode(nonce)
  })));
  return payload + "." + await sign(payload, secret);
}

async function validSession(request: Request, secret: string): Promise<boolean> {
  const authorization = request.headers.get("authorization") || "";
  if (!authorization.startsWith("Bearer ") || secret.length < 32) return false;
  const parts = authorization.slice(7).split(".");
  if (parts.length !== 2) return false;
  try {
    const valid = await crypto.subtle.verify("HMAC", await hmacKey(secret), base64UrlDecode(parts[1]), encoder.encode(parts[0]));
    if (!valid) return false;
    const payload = JSON.parse(new TextDecoder().decode(base64UrlDecode(parts[0]))) as { exp?: number; nonce?: string };
    return typeof payload.exp === "number" && payload.exp > Math.floor(Date.now() / 1000) && typeof payload.nonce === "string";
  } catch {
    return false;
  }
}

async function readJson(request: Request): Promise<Json> {
  const raw = await request.text();
  if (raw.length > MAX_BODY_BYTES) throw new Error("BODY_TOO_LARGE");
  const value: unknown = JSON.parse(raw || "{}");
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("INVALID_JSON");
  return value as Json;
}

async function digest(value: string): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(value)));
}

async function safeEqual(a: string, b: string): Promise<boolean> {
  const left = await digest(a);
  const right = await digest(b);
  let difference = 0;
  for (let i = 0; i < left.length; i++) difference |= left[i] ^ right[i];
  return difference === 0;
}

function loginAllowed(ip: string): boolean {
  const now = Date.now();
  const current = loginAttempts.get(ip);
  if (!current || current.resetAt <= now) {
    loginAttempts.set(ip, { count: 1, resetAt: now + 15 * 60 * 1000 });
    return true;
  }
  current.count += 1;
  return current.count <= 6;
}

async function github(path: string, env: Env, method = "GET", body?: Json): Promise<{ status: number; data: any }> {
  if (!env.GITHUB_TOKEN) throw new Error("GITHUB_TOKEN_NOT_CONFIGURED");
  const response = await fetch("https://api.github.com" + path, {
    method,
    headers: {
      "accept": "application/vnd.github+json",
      "authorization": "Bearer " + env.GITHUB_TOKEN,
      "x-github-api-version": "2022-11-28",
      "user-agent": "nse-research-terminal-cloudflare-worker",
      ...(body ? { "content-type": "application/json" } : {})
    },
    ...(body ? { body: JSON.stringify(body) } : {})
  });
  const raw = await response.text();
  let data: any = null;
  try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
  return { status: response.status, data };
}

function workflowFor(system: string): string {
  if (system === "nse-v8") return "nse-test-scheduled.yml";
  if (system === "ecms") return "ecms-volume-gainers-shadow.yml";
  return "";
}

async function dispatchWorkflow(system: string, env: Env, inputs?: Json): Promise<{ ok: boolean; status: number; message: string }> {
  const workflow = workflowFor(system);
  if (!workflow) return { ok: false, status: 400, message: "Invalid scan system." };
  const path = encodeURIComponent(workflow);
  const runs = await github("/repos/" + env.GITHUB_OWNER + "/" + env.GITHUB_REPOSITORY_NAME + "/actions/workflows/" + path + "/runs?branch=main&per_page=20", env);
  if (runs.status !== 200) return { ok: false, status: 502, message: "Could not verify current workflow status on GitHub." };
  if (Array.isArray(runs.data?.workflow_runs) && runs.data.workflow_runs.some((run: any) => run.status === "queued" || run.status === "in_progress")) {
    return { ok: false, status: 409, message: "A scan for this system is already queued or running." };
  }
  const dispatched = await github("/repos/" + env.GITHUB_OWNER + "/" + env.GITHUB_REPOSITORY_NAME + "/actions/workflows/" + path + "/dispatches", env, "POST", {
    ref: "main",
    ...(inputs ? { inputs } : {})
  });
  if (dispatched.status === 204) return { ok: true, status: 202, message: "GitHub Actions accepted the scan request." };
  if (dispatched.status === 401 || dispatched.status === 403) return { ok: false, status: 502, message: "GitHub rejected the token. Check repository Actions read/write permission." };
  if (dispatched.status === 404) return { ok: false, status: 502, message: "GitHub workflow or repository was not found." };
  return { ok: false, status: 502, message: "GitHub could not start the workflow (HTTP " + dispatched.status + ")." };
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const adminPasscode = env.ADMIN_PASSCODE || "";
    const sessionSecret = env.SESSION_SECRET || "";
    const githubToken = env.GITHUB_TOKEN || "";
    const url = new URL(request.url);
    const origin = request.headers.get("origin");
    const ip = request.headers.get("cf-connecting-ip") || "unknown";

    if (origin && origin !== env.APP_ORIGIN) return json({ error: "ORIGIN_NOT_ALLOWED" }, 403, null, env);
    if (request.method === "OPTIONS") {
      if (origin !== env.APP_ORIGIN) return json({ error: "ORIGIN_NOT_ALLOWED" }, 403, null, env);
      return new Response(null, { status: 204, headers: corsHeaders(origin, env) });
    }

    if (request.method === "GET" && url.pathname === "/api/health") {
      const configured = Boolean(githubToken && adminPasscode.length >= 12 && sessionSecret.length >= 32);
      return json({
        status: "ok",
        github_configured: Boolean(githubToken),
        auth_configured: Boolean(adminPasscode.length >= 12 && sessionSecret.length >= 32),
        platform: "cloudflare-workers"
      }, configured ? 200 : 503, origin, env);
    }

    if (request.method === "POST" && url.pathname === "/api/auth/login") {
      if (adminPasscode.length < 12 || sessionSecret.length < 32) {
        return json({ error: "AUTH_NOT_CONFIGURED" }, 503, origin, env);
      }
      if (!loginAllowed(ip)) return json({ error: "TOO_MANY_ATTEMPTS", message: "Too many attempts. Try again in 15 minutes." }, 429, origin, env);
      try {
        const body = await readJson(request);
        const passcode = typeof body.passcode === "string" ? body.passcode : "";
        if (!await safeEqual(passcode, adminPasscode)) return json({ error: "INVALID_PASSCODE" }, 401, origin, env);
        loginAttempts.delete(ip);
        return json({ token: await issueSession(sessionSecret), expires_in: SESSION_TTL_SECONDS }, 200, origin, env);
      } catch (error) {
        return json({ error: error instanceof Error && error.message === "BODY_TOO_LARGE" ? "BODY_TOO_LARGE" : "INVALID_JSON" }, 400, origin, env);
      }
    }

    if (request.method === "GET" && url.pathname === "/api/scans/runs") {
      if (!await validSession(request, sessionSecret)) return json({ error: "AUTH_REQUIRED" }, 401, origin, env);
      const system = url.searchParams.get("system") || "";
      const workflow = workflowFor(system);
      if (!workflow) return json({ error: "INVALID_SYSTEM" }, 400, origin, env);
      try {
        const result = await github("/repos/" + env.GITHUB_OWNER + "/" + env.GITHUB_REPOSITORY_NAME + "/actions/workflows/" + encodeURIComponent(workflow) + "/runs?branch=main&per_page=5", env);
        if (result.status !== 200) return json({ error: "GITHUB_RUNS_UNAVAILABLE" }, 502, origin, env);
        const runs = Array.isArray(result.data?.workflow_runs) ? result.data.workflow_runs.map((run: any) => ({
          id: run.id,
          status: run.status,
          conclusion: run.conclusion,
          created_at: run.created_at,
          html_url: run.html_url,
          event: run.event
        })) : [];
        return json({ runs }, 200, origin, env);
      } catch {
        return json({ error: "GITHUB_API_ERROR" }, 502, origin, env);
      }
    }

    if (request.method === "POST" && (url.pathname === "/api/scans/nse-v8" || url.pathname === "/api/scans/ecms")) {
      if (!await validSession(request, sessionSecret)) return json({ error: "AUTH_REQUIRED" }, 401, origin, env);
      try {
        const body = await readJson(request);
        const system = url.pathname.endsWith("/nse-v8") ? "nse-v8" : "ecms";
        let inputs: Json | undefined;
        if (system === "nse-v8") {
          if (body.scan_mode !== "EOD" && body.scan_mode !== "PREMARKET") return json({ error: "INVALID_SCAN_MODE" }, 400, origin, env);
          inputs = { scan_mode: body.scan_mode };
        }
        const result = await dispatchWorkflow(system, env, inputs);
        return json({ message: result.message, accepted: result.ok }, result.status, origin, env);
      } catch {
        return json({ error: "GITHUB_API_ERROR" }, 503, origin, env);
      }
    }

    return json({ error: "NOT_FOUND" }, 404, origin, env);
  }
};
