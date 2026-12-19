// Calls to JourneyApiFn (contract C3 in docs/team/README.md): SigV4-signed with Cognito guest credentials, plus the
// browser's own owner key. VITE_MOCK=1 serves frontend/mock/*.json instead, so the UI works without AWS.
import { CognitoIdentityClient } from "@aws-sdk/client-cognito-identity";
import { fromCognitoIdentityPool } from "@aws-sdk/credential-provider-cognito-identity";
import { SignatureV4 } from "@smithy/signature-v4";
import { HttpRequest } from "@smithy/protocol-http";
import { Sha256 } from "@aws-crypto/sha256-js";

const env = import.meta.env;
export const MOCK = env.VITE_MOCK === "1";
const signer = MOCK ? null : new SignatureV4({
  service: "lambda", region: env.VITE_REGION, sha256: Sha256,
  credentials: fromCognitoIdentityPool({ identityPoolId: env.VITE_IDENTITY_POOL_ID, client: new CognitoIdentityClient({ region: env.VITE_REGION }) }),
});

// One random key per browser: 24 random bytes = 32 base64url characters. Losing it loses access to its journeys.
export function ownerKey() {
  let k = localStorage.getItem("fogguard.owner");
  if (!k) {
    const b = crypto.getRandomValues(new Uint8Array(24));
    k = btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_");
    localStorage.setItem("fogguard.owner", k);
  }
  return k;
}

export async function api(method, path, body) {
  if (MOCK) return mock(method, path);
  const url = new URL(path, env.VITE_API_URL);
  const req = new HttpRequest({
    method, protocol: "https:", hostname: url.hostname, path: url.pathname,
    headers: { host: url.hostname, "content-type": "application/json", "x-fogguard-owner": ownerKey() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const { headers } = await signer.sign(req);
  delete headers.host; // the browser sets Host itself (it is signed, and matches)
  const r = await fetch(url, { method, headers, body: req.body });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) throw Object.assign(new Error(data?.error || `Request failed (${r.status})`), { status: r.status });
  return data;
}

const mocks = import.meta.glob("../mock/*.json", { eager: true, import: "default" });
async function mock(method, path) {
  await new Promise((r) => setTimeout(r, 300));
  if (method === "POST") return { journey_id: "live", leg2_journey_date: "2026-01-22", email: "pending" };
  if (method === "DELETE") return null;
  // the sample "Why" text belongs to the "live" sample only; for the others the panel stays hidden
  const m = path.endsWith("/explain") && !path.startsWith("/journeys/live/") ? null : mocks[`../mock/${path.split("/").pop()}.json`];
  if (!m) throw Object.assign(new Error("no such journey"), { status: 404 });
  return m;
}

// The journeys this browser registered, newest first: [{id, leg1, leg2, date, dest}]
export const saved = () => JSON.parse(localStorage.getItem("fogguard.journeys") || "[]");
export const remember = (j) => localStorage.setItem("fogguard.journeys", JSON.stringify([j, ...saved().filter((x) => x.id !== j.id)]));
export const forget = (id) => localStorage.setItem("fogguard.journeys", JSON.stringify(saved().filter((x) => x.id !== id)));
