import "jsr:@supabase/functions-js/edge-runtime.d.ts";

const supabaseUrl = Deno.env.get("SUPABASE_URL")!;
const serviceRoleKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const restHeaders = {
  apikey: serviceRoleKey,
  Authorization: `Bearer ${serviceRoleKey}`,
  "Content-Type": "application/json",
};

async function rpc(name: string, args: Record<string, unknown>) {
  const response = await fetch(`${supabaseUrl}/rest/v1/rpc/${name}`, {
    method: "POST",
    headers: restHeaders,
    body: JSON.stringify(args),
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`${name} failed (${response.status}): ${text.slice(0, 500)}`);
  }
  return text ? JSON.parse(text) : null;
}

function isPublicIp(value: string): boolean {
  const address = value.toLowerCase().replace(/^\[|\]$/g, "");
  if (address.includes(":")) {
    return !(
      address === "::" ||
      address === "::1" ||
      address.startsWith("fc") ||
      address.startsWith("fd") ||
      address.startsWith("fe80:") ||
      address.startsWith("ff") ||
      address.startsWith("::ffff:") ||
      address.startsWith("2001:db8:")
    );
  }
  const parts = address.split(".").map(Number);
  if (
    parts.length !== 4 ||
    parts.some((part) => !Number.isInteger(part) || part < 0 || part > 255)
  ) return false;
  const [a, b] = parts;
  return !(
    a === 0 || a === 10 || a === 127 || a >= 224 ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127) ||
    (a === 198 && (b === 18 || b === 19))
  );
}

async function isPublicHttpsTarget(value: string): Promise<boolean> {
  let target: URL;
  try {
    target = new URL(value);
  } catch {
    return false;
  }
  if (target.protocol !== "https:") return false;
  const host = target.hostname.toLowerCase().replace(/^\[|\]$/g, "");
  if (
    host === "localhost" ||
    host === "localhost.localdomain" ||
    host.endsWith(".local")
  ) return false;

  if (/^[0-9.]+$/.test(host) || host.includes(":")) {
    return isPublicIp(host);
  }

  const answers = await Promise.all(["A", "AAAA"].map(async (recordType) => {
    const dnsUrl = new URL("https://cloudflare-dns.com/dns-query");
    dnsUrl.searchParams.set("name", host);
    dnsUrl.searchParams.set("type", recordType);
    const response = await fetch(dnsUrl, {
      headers: { accept: "application/dns-json" },
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error("Unable to validate webhook DNS target.");
    const result = await response.json();
    return (result.Answer ?? [])
      .map((answer: { data?: string }) => answer.data)
      .filter((answer: string | undefined): answer is string => Boolean(answer));
  }));
  const addresses = answers.flat();
  return addresses.length > 0 && addresses.every(isPublicIp);
}

function toHex(value: ArrayBuffer): string {
  return Array.from(new Uint8Array(value))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

async function sign(secret: string, body: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(body),
  );
  return `sha256=${toHex(signature)}`;
}

async function processAction(workerId: string): Promise<boolean> {
  const claimed = await rpc("claim_workflow_action", { p_worker_id: workerId });
  if (!claimed?.action) return false;

  const action = claimed.action;
  try {
    if (
      action.destination !== "internal" ||
      action.action_type !== "prepare_follow_up_draft"
    ) {
      throw new Error("Unsupported internal workflow action.");
    }
    const draft = action.payload?.draft;
    if (typeof draft !== "string" || !draft.trim()) {
      throw new Error("Follow-up draft is empty.");
    }
    await rpc("complete_workflow_action", {
      p_action_id: action.id,
      p_worker_id: workerId,
      p_result: {
        draft,
        agent: action.payload?.agent ?? null,
        ready_for_user_review: true,
        external_send: false,
      },
    });
  } catch (error) {
    await rpc("fail_workflow_action", {
      p_action_id: action.id,
      p_worker_id: workerId,
      p_error_code: "WORKFLOW_ACTION_FAILED",
      p_error_message: String(error).slice(0, 2000),
      p_retry: false,
    });
  }
  return true;
}

async function processWebhook(workerId: string): Promise<boolean> {
  const claimed = await rpc("claim_webhook_delivery", { p_worker_id: workerId });
  if (!claimed?.delivery) return false;

  const delivery = claimed.delivery;
  const subscription = claimed.subscription ?? {};
  const event = claimed.event ?? {};
  const targetUrl = String(subscription.target_url ?? "");
  const secret = String(claimed.secret ?? "");

  try {
    if (!(await isPublicHttpsTarget(targetUrl))) {
      throw new Error("Webhook target must resolve only to public HTTPS addresses.");
    }
    if (secret.length < 32) {
      throw new Error("Webhook signing key is unavailable.");
    }
    const body = JSON.stringify({
      id: event.id,
      event: event.event_type,
      created_at: event.created_at,
      owner_id: event.owner_id,
      workflow_run_id: event.workflow_run_id,
      action_id: event.action_id,
      actor_type: event.actor_type,
      details: event.details ?? {},
      evidence: event.evidence ?? [],
    });
    const signature = await sign(secret, body);
    const response = await fetch(targetUrl, {
      method: "POST",
      redirect: "manual",
      signal: AbortSignal.timeout(10000),
      headers: {
        "Content-Type": "application/json",
        "X-Meeting-Intelligence-Event": String(event.event_type ?? ""),
        "X-Meeting-Intelligence-Signature": signature,
        "Idempotency-Key": String(delivery.id),
      },
      body,
    });

    if (response.status >= 200 && response.status < 300) {
      await rpc("complete_webhook_delivery", {
        p_delivery_id: delivery.id,
        p_worker_id: workerId,
        p_status_code: response.status,
      });
    } else {
      const retry = response.status >= 500 || response.status === 408 || response.status === 429;
      await rpc("fail_webhook_delivery", {
        p_delivery_id: delivery.id,
        p_worker_id: workerId,
        p_status_code: response.status,
        p_error: `Webhook returned HTTP ${response.status}`,
        p_retry: retry,
      });
    }
  } catch (error) {
    await rpc("fail_webhook_delivery", {
      p_delivery_id: delivery.id,
      p_worker_id: workerId,
      p_status_code: null,
      p_error: String(error).slice(0, 2000),
      p_retry: true,
    });
  }
  return true;
}

Deno.serve(async (request: Request) => {
  if (request.method !== "POST") {
    return new Response("Method not allowed", { status: 405 });
  }

  let body: { token?: string };
  try {
    body = await request.json();
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }

  if (!body.token || typeof body.token !== "string") {
    return new Response("Unauthorized", { status: 401 });
  }

  try {
    const valid = await rpc("validate_workflow_worker_token", {
      p_token: body.token,
    });
    if (valid !== true) {
      return new Response("Unauthorized", { status: 401 });
    }
  } catch {
    return new Response("Unauthorized", { status: 401 });
  }

  const workerId = `phase5-edge-${crypto.randomUUID()}`;
  let actions = 0;
  let webhooks = 0;

  try {
    for (let index = 0; index < 5; index += 1) {
      if (!(await processAction(workerId))) break;
      actions += 1;
    }
    for (let index = 0; index < 5; index += 1) {
      if (!(await processWebhook(workerId))) break;
      webhooks += 1;
    }
    return new Response(
      JSON.stringify({
        ok: true,
        actions_processed: actions,
        webhooks_delivered: webhooks,
      }),
      { headers: { "Content-Type": "application/json" } },
    );
  } catch (error) {
    return new Response(
      JSON.stringify({ ok: false, error: String(error).slice(0, 1000) }),
      { status: 500, headers: { "Content-Type": "application/json" } },
    );
  }
});
