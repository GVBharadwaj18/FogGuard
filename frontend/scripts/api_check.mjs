// Smoke test of the deployed API, called exactly as the browser calls it: Cognito guest credentials, SigV4, the
// x-fogguard-owner key, and the dev Origin for CORS. Registers one journey, checks it, then cancels it.
// Run from frontend/: node scripts/api_check.mjs <confirmed email>      (reads .env.local; moves no replay clock)
import { readFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import assert from "node:assert/strict";
import { CognitoIdentityClient } from "@aws-sdk/client-cognito-identity";
import { fromCognitoIdentityPool } from "@aws-sdk/credential-provider-cognito-identity";
import { SignatureV4 } from "@smithy/signature-v4";
import { HttpRequest } from "@smithy/protocol-http";
import { Sha256 } from "@aws-crypto/sha256-js";

const env = Object.fromEntries(readFileSync(new URL("../.env.local", import.meta.url), "utf8").split(/\r?\n/)
  .filter((l) => l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]));
const email = process.argv[2];
if (!email) throw new Error("usage: node scripts/api_check.mjs <confirmed email>");
const ORIGIN = "http://localhost:5173";
const signer = new SignatureV4({
  service: "lambda", region: env.VITE_REGION, sha256: Sha256,
  credentials: fromCognitoIdentityPool({ identityPoolId: env.VITE_IDENTITY_POOL_ID, client: new CognitoIdentityClient({ region: env.VITE_REGION }) }),
});
const me = randomBytes(24).toString("base64url");

async function call(method, path, body, key = me) {
  const url = new URL(path, env.VITE_API_URL);
  const headers = { host: url.hostname, "content-type": "application/json", ...(key ? { "x-fogguard-owner": key } : {}) };
  const req = new HttpRequest({ method, protocol: "https:", hostname: url.hostname, path: url.pathname, headers,
                                body: body === undefined ? undefined : JSON.stringify(body) });
  const signed = await signer.sign(req);
  delete signed.headers.host;
  const r = await fetch(url, { method, headers: { ...signed.headers, origin: ORIGIN }, body: req.body });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  return { status: r.status, data, cors: r.headers.get("access-control-allow-origin") };
}

const pre = await fetch(new URL("/journeys", env.VITE_API_URL), { method: "OPTIONS", headers: {
  origin: ORIGIN, "access-control-request-method": "POST",
  "access-control-request-headers": "authorization,content-type,x-amz-date,x-amz-security-token,x-fogguard-owner" } });
assert.equal(pre.headers.get("access-control-allow-origin"), ORIGIN, "CORS preflight");
console.log("preflight: CORS allows", ORIGIN);

const body = { email, journey_date: "2026-01-25", leg1_train_no: "12419", leg2_train_no: "14118", destination_code: "BKO", transfer_profile: "STANDARD" };
const post = await call("POST", "/journeys", body);
assert.ok([200, 201].includes(post.status), JSON.stringify(post));
assert.equal(post.cors, ORIGIN);
const id = post.data.journey_id;
console.log(`POST ${post.status}: journey ${id}, leg 2 on ${post.data.leg2_journey_date}, email ${post.data.email ?? post.data.note}`);

const get = await call("GET", `/journeys/${id}`);
assert.equal(get.status, 200);
for (const k of ["state", "as_of", "leg1", "leg2", "p_miss", "p_miss_history", "plan_b", "notifications", "email"]) assert.ok(k in get.data, k);
console.log(`GET 200: state ${get.data.state}, ${get.data.leg1.name} -> ${get.data.leg2.name}`);
const why = await call("GET", `/journeys/${id}/explain`);
assert.equal(why.status, 200, JSON.stringify(why));
assert.ok(why.data.text && ["bedrock", "template"].includes(why.data.source), JSON.stringify(why.data));
console.log(`explain 200 (${why.data.source}): ${why.data.text}`);

assert.equal((await call("GET", `/journeys/${id}`, undefined, randomBytes(24).toString("base64url"))).status, 404);
assert.equal((await call("GET", `/journeys/${id}`, undefined, null)).status, 401);
console.log("another browser: 404; no owner key: 401");

assert.equal((await call("DELETE", `/journeys/${id}`)).status, 204);
const after = await call("GET", `/journeys/${id}`);
assert.equal(after.data.end_reason, "CANCELLED");
console.log("DELETE 204: journey cancelled");
console.log("API check passed");
