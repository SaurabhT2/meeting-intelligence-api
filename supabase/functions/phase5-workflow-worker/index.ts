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
      signal: AbortSignal.timeout(4000),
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


type CalendarCredentials = {
  access_token: string;
  refresh_token: string;
  expires_at?: number;
};

async function rest(path: string, init: RequestInit = {}): Promise<any> {
  const response = await fetch(`${supabaseUrl}/rest/v1/${path}`, {
    ...init,
    headers: { ...restHeaders, ...(init.headers ?? {}) },
  });
  const body = await response.text();
  if (!response.ok) {
    throw new Error(`Supabase REST ${path} failed (${response.status}): ${body.slice(0, 400)}`);
  }
  return body ? JSON.parse(body) : null;
}

async function freshCalendarCredentials(ownerId: string, clientId: string, clientSecret: string) {
  const record = await rpc("get_integration_oauth_credentials", {
    p_owner_id: ownerId,
    p_provider: "google_calendar",
  });
  const credentials = record?.credentials as CalendarCredentials | undefined;
  if (!credentials?.access_token || !credentials?.refresh_token) {
    throw new Error("Google Calendar credentials are unavailable.");
  }
  if (Number(credentials.expires_at ?? 0) > Math.floor(Date.now() / 1000) + 90) {
    return credentials;
  }

  const form = new URLSearchParams({
    client_id: clientId,
    client_secret: clientSecret,
    refresh_token: credentials.refresh_token,
    grant_type: "refresh_token",
  });
  const response = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form,
    signal: AbortSignal.timeout(4000),
  });
  if (!response.ok) {
    throw new Error(`Google token refresh failed (${response.status}).`);
  }
  const refreshed = await response.json();
  if (typeof refreshed.access_token !== "string") {
    throw new Error("Google token refresh returned no access token.");
  }
  const updated: CalendarCredentials = {
    ...credentials,
    access_token: refreshed.access_token,
    expires_at: Math.floor(Date.now() / 1000) + Number(refreshed.expires_in ?? 3600),
  };
  // Keep the refreshed access token in memory only; OAuth secrets remain in Vault.
  return updated;
}

async function patchCalendarSyncState(
  ownerId: string,
  workerId: string,
  patch: Record<string, unknown>,
) {
  const rows = await rest(
    `google_calendar_sync_state?owner_id=eq.${encodeURIComponent(ownerId)}&lease_owner=eq.${encodeURIComponent(workerId)}`,
    {
      method: "PATCH",
      headers: { Prefer: "return=representation" },
      body: JSON.stringify({
        ...patch,
        lease_owner: null,
        lease_until: null,
        updated_at: new Date().toISOString(),
      }),
    },
  );
  if (!Array.isArray(rows) || rows.length !== 1) {
    throw new Error("Calendar sync lease was lost before state could be committed.");
  }
}

async function processCalendarOwner(
  ownerId: string,
  workerId: string,
  clientId: string,
  clientSecret: string,
): Promise<"synced" | "continued" | "reset" | "failed"> {
  const stateRows = await rest(
    `google_calendar_sync_state?select=sync_token,pending_page_token,pending_time_min,pending_time_max&owner_id=eq.${encodeURIComponent(ownerId)}&limit=1`,
  );
  const state = stateRows?.[0] ?? {};
  const syncToken = state.sync_token as string | null | undefined;
  let pageToken = state.pending_page_token as string | null | undefined;
  const timeMin = pageToken
    ? state.pending_time_min as string | null
    : syncToken
    ? null
    : new Date(Date.now() - 90 * 24 * 60 * 60 * 1000).toISOString();
  const timeMax = pageToken ? state.pending_time_max as string | null : null;

  try {
    const credentials = await freshCalendarCredentials(ownerId, clientId, clientSecret);
    let finalPage: any = null;
    let pages = 0;
    while (pages < 2) {
      const params = new URLSearchParams({ maxResults: "500" });
      if (syncToken) {
        params.set("syncToken", syncToken);
      } else {
        params.set("singleEvents", "true");
        params.set("orderBy", "startTime");
        if (timeMin) params.set("timeMin", timeMin);
        if (timeMax) params.set("timeMax", timeMax);
      }
      if (pageToken) params.set("pageToken", pageToken);

      const response = await fetch(
        `https://www.googleapis.com/calendar/v3/calendars/primary/events?${params.toString()}`,
        {
          headers: { Authorization: `Bearer ${credentials.access_token}` },
          signal: AbortSignal.timeout(4000),
        },
      );
      if (response.status === 410) {
        await patchCalendarSyncState(ownerId, workerId, {
          sync_token: null,
          pending_page_token: null,
          pending_time_min: null,
          pending_time_max: null,
          last_sync_status: "reset_required",
          last_error: "Google invalidated the incremental sync token; a fresh bounded sync is queued.",
          next_sync_at: new Date(Date.now() + 60 * 1000).toISOString(),
        });
        return "reset";
      }
      if (!response.ok) {
        throw new Error(`Google Calendar list failed (${response.status}).`);
      }
      finalPage = await response.json();
      const now = new Date().toISOString();
      const rows = (Array.isArray(finalPage.items) ? finalPage.items : [])
        .filter((event: any) => typeof event?.id === "string" && event.id.length > 0)
        .map((event: any) => ({
          owner_id: ownerId,
          provider_event_id: event.id,
          status: typeof event.status === "string" ? event.status : "confirmed",
          summary: event.summary ?? null,
          description: event.description ?? null,
          location: event.location ?? null,
          start_value: event.start?.dateTime ?? event.start?.date ?? null,
          start_timezone: event.start?.timeZone ?? null,
          end_value: event.end?.dateTime ?? event.end?.date ?? null,
          end_timezone: event.end?.timeZone ?? null,
          html_link: event.htmlLink ?? null,
          provider_updated_at: event.updated ?? null,
          etag: event.etag ?? null,
          updated_at: now,
        }));
      if (rows.length) {
        await rest("google_calendar_events?on_conflict=owner_id%2Cprovider_event_id", {
          method: "POST",
          headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
          body: JSON.stringify(rows),
        });
      }
      pages += 1;
      pageToken = typeof finalPage.nextPageToken === "string"
        ? finalPage.nextPageToken
        : null;
      if (!pageToken) break;
    }

    const now = new Date().toISOString();
    if (pageToken) {
      await patchCalendarSyncState(ownerId, workerId, {
        sync_token: syncToken ?? null,
        pending_page_token: pageToken,
        pending_time_min: syncToken ? null : timeMin,
        pending_time_max: syncToken ? null : timeMax,
        last_sync_status: "syncing",
        last_error: null,
        next_sync_at: new Date(Date.now() + 60 * 1000).toISOString(),
      });
      return "continued";
    }

    const nextSyncToken = finalPage?.nextSyncToken ?? syncToken;
    if (typeof nextSyncToken !== "string" || !nextSyncToken) {
      throw new Error("Google Calendar did not return a final sync cursor.");
    }
    await patchCalendarSyncState(ownerId, workerId, {
      sync_token: nextSyncToken,
      pending_page_token: null,
      pending_time_min: null,
      pending_time_max: null,
      last_sync_status: "synced",
      last_synced_at: now,
      last_error: null,
      next_sync_at: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
    });
    return "synced";
  } catch (error) {
    const message = error instanceof Error
      ? `Calendar sync failed (${error.name}).`
      : "Calendar sync failed.";
    try {
      await patchCalendarSyncState(ownerId, workerId, {
        last_sync_status: "idle",
        last_error: message,
        next_sync_at: new Date(Date.now() + 5 * 60 * 1000).toISOString(),
      });
    } catch (leaseError) {
      // The lease may have expired and another invocation may own the account now.
      console.error("Unable to release failed Calendar sync lease", String(leaseError));
    }
    console.error("Calendar sync failed for owner", ownerId, message);
    return "failed";
  }
}

async function processCalendarSync(workerId: string): Promise<{
  claimed: number;
  synced: number;
  continued: number;
  reset: number;
  failed: number;
  skipped: boolean;
}> {
  const clientId = Deno.env.get("GOOGLE_OAUTH_CLIENT_ID");
  const clientSecret = Deno.env.get("GOOGLE_OAUTH_CLIENT_SECRET");
  if (!clientId || !clientSecret) {
    return { claimed: 0, synced: 0, continued: 0, reset: 0, failed: 0, skipped: true };
  }

  const claimed = await rpc("claim_due_google_calendar_syncs", {
    p_worker_id: workerId,
    p_limit: 1,
  });
  const owners = Array.isArray(claimed) ? claimed : [];
  const counts = { claimed: owners.length, synced: 0, continued: 0, reset: 0, failed: 0, skipped: false };
  for (const row of owners) {
    if (typeof row.owner_id !== "string") continue;
    const outcome = await processCalendarOwner(row.owner_id, workerId, clientId, clientSecret);
    counts[outcome] += 1;
  }
  return counts;
}




type GmailCredentials = {
  access_token: string;
  refresh_token: string;
  expires_at?: number;
};

const gmailMetadataHeaders = [
  "From", "Subject", "Content-Type", "Auto-Submitted", "Message-ID",
  "In-Reply-To", "References", "X-Failed-Recipients", "Final-Recipient",
];

function normalizeGmailHeaders(items: Array<{ name?: string; value?: string }> = []) {
  return Object.fromEntries(
    items.filter((item) => typeof item.name === "string")
      .map((item) => [item.name!.toLowerCase(), String(item.value ?? "")]),
  );
}

function classifyGmailDeliveryFailure(metadata: any) {
  const headers = metadata?.headers ?? {};
  const from = String(headers.from ?? "");
  const subject = String(headers.subject ?? "");
  const contentType = String(headers["content-type"] ?? "");
  const daemonSender = /(?:mailer-daemon|postmaster)/i.test(from);
  const dsnEvidence =
    /delivery status notification|undelivered|delivery failure|mail delivery failed/i.test(subject) ||
    /multipart\/report\s*;[^;]*report-type\s*=\s*delivery-status/i.test(contentType);
  if (!daemonSender || !dsnEvidence) return null;
  return {
    message_id: String(metadata.id ?? ""),
    subject,
    in_reply_to: String(headers["in-reply-to"] ?? ""),
    references: String(headers.references ?? ""),
    failed_recipients: String(headers["x-failed-recipients"] ?? headers["final-recipient"] ?? ""),
    evidence_type: "gmail_metadata_headers",
  };
}

function gmailCorrelationIds(headers: Record<string, string>): string[] {
  const inReplyTo = headers["in-reply-to"] ?? "";
  const values = [inReplyTo.trim() ? inReplyTo : headers.references ?? ""];
  const found = new Set<string>();
  for (const value of values) {
    for (const match of value.matchAll(/<([^>]+)>/g)) {
      if (match[1]?.includes("@")) {
        found.add("<" + match[1] + ">");
        found.add(match[1]);
      }
    }
    if (!value.includes("<")) {
      for (const token of value.split(/\s+/)) {
        const cleaned = token.replace(/^[<> ,;]+|[<> ,;]+$/g, "");
        if (cleaned.includes("@")) {
          found.add(cleaned);
          found.add("<" + cleaned + ">");
        }
      }
    }
  }
  return [...found];
}

async function freshGmailCredentials(
  ownerId: string,
  clientId: string,
  clientSecret: string,
): Promise<GmailCredentials> {
  const [record, connections] = await Promise.all([
    rpc("get_integration_oauth_credentials", { p_owner_id: ownerId, p_provider: "gmail" }),
    rest(
      "integration_connections?select=granted_scopes&owner_id=eq." +
        encodeURIComponent(ownerId) + "&provider=eq.gmail&status=eq.connected&limit=1",
    ),
  ]);
  const credentials = record?.credentials as GmailCredentials | undefined;
  if (!credentials?.access_token || !credentials?.refresh_token) {
    throw new Error("GMAIL_CREDENTIALS_UNAVAILABLE");
  }
  const scopes = Array.isArray(connections?.[0]?.granted_scopes)
    ? connections[0].granted_scopes
    : [];
  if (!scopes.includes("https://www.googleapis.com/auth/gmail.metadata")) {
    throw new Error("GMAIL_METADATA_PERMISSION_REQUIRED");
  }
  if (Number(credentials.expires_at ?? 0) > Math.floor(Date.now() / 1000) + 90) {
    return credentials;
  }

  const form = new URLSearchParams({
    client_id: clientId,
    client_secret: clientSecret,
    refresh_token: credentials.refresh_token,
    grant_type: "refresh_token",
  });
  const response = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form,
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw new Error("GMAIL_TOKEN_REFRESH_FAILED_" + response.status);
  const refreshed = await response.json();
  if (typeof refreshed.access_token !== "string") {
    throw new Error("GMAIL_TOKEN_REFRESH_RETURNED_NO_ACCESS_TOKEN");
  }
  return {
    ...credentials,
    access_token: refreshed.access_token,
    expires_at: Math.floor(Date.now() / 1000) + Number(refreshed.expires_in ?? 3600),
  };
}

async function gmailGet(path: string, accessToken: string): Promise<any> {
  const response = await fetch(
    "https://gmail.googleapis.com/gmail/v1/users/me/" + path,
    {
      headers: { Authorization: "Bearer " + accessToken },
      signal: AbortSignal.timeout(5000),
    },
  );
  if (!response.ok) {
    const error = new Error("GMAIL_API_" + response.status);
    Object.assign(error, { status: response.status });
    throw error;
  }
  return await response.json();
}

async function getGmailProfileHistoryId(accessToken: string): Promise<string> {
  const profile = await gmailGet("profile", accessToken);
  if (typeof profile.historyId !== "string") throw new Error("GMAIL_PROFILE_HISTORY_ID_MISSING");
  return profile.historyId;
}

async function listGmailHistory(
  accessToken: string,
  startHistoryId: string,
  pageToken?: string | null,
) {
  const params = new URLSearchParams({ startHistoryId, maxResults: "100" });
  params.append("historyTypes", "messageAdded");
  if (pageToken) params.set("pageToken", pageToken);
  const page = await gmailGet("history?" + params.toString(), accessToken);
  const messageIds = new Set<string>();
  for (const history of page.history ?? []) {
    for (const added of history.messagesAdded ?? []) {
      if (typeof added.message?.id === "string") messageIds.add(added.message.id);
    }
  }
  return {
    message_ids: [...messageIds],
    next_page_token: page.nextPageToken ?? null,
    history_id: typeof page.historyId === "string" ? page.historyId : startHistoryId,
  };
}

async function getGmailMessageMetadata(accessToken: string, messageId: string) {
  const params = new URLSearchParams({ format: "metadata" });
  for (const header of gmailMetadataHeaders) params.append("metadataHeaders", header);
  const message = await gmailGet(
    "messages/" + encodeURIComponent(messageId) + "?" + params.toString(),
    accessToken,
  );
  return {
    id: String(message.id ?? messageId),
    headers: normalizeGmailHeaders(message.payload?.headers ?? []),
  };
}

async function findGmailDeliveryTracking(ownerId: string, rfcMessageId: string) {
  const params = new URLSearchParams({
    select: "id,recipient,delivery_status",
    owner_id: "eq." + ownerId,
    rfc_message_id: "eq." + rfcMessageId,
    limit: "20",
  });
  return await rest("gmail_delivery_tracking?" + params.toString());
}

async function reconcileGmailBounce(
  ownerId: string,
  bounceMessageId: string,
  failure: NonNullable<ReturnType<typeof classifyGmailDeliveryFailure>>,
) {
  const candidates = gmailCorrelationIds({
    "in-reply-to": failure.in_reply_to,
    references: failure.references,
  });
  for (const candidate of candidates) {
    const rows = await findGmailDeliveryTracking(ownerId, candidate);
    for (const tracking of rows ?? []) {
      if (tracking.delivery_status !== "sent_unconfirmed") continue;
      const failedRecipient = failure.failed_recipients.toLowerCase();
      const recipient = String(tracking.recipient ?? "").toLowerCase();
      if (failedRecipient && recipient && !failedRecipient.includes(recipient)) continue;
      const params = new URLSearchParams({
        id: "eq." + tracking.id,
        owner_id: "eq." + ownerId,
        delivery_status: "eq.sent_unconfirmed",
      });
      const now = new Date().toISOString();
      await rest("gmail_delivery_tracking?" + params.toString(), {
        method: "PATCH",
        headers: { Prefer: "return=minimal" },
        body: JSON.stringify({
          delivery_status: "bounce_notice_detected",
          bounce_message_id: bounceMessageId,
          bounce_detected_at: now,
          evidence: {
            evidence_type: failure.evidence_type,
            subject: failure.subject,
            correlation: "in_reply_to_or_references",
          },
          updated_at: now,
        }),
      });
    }
  }
}

async function processMeetingIntelligence(token: string) {
  const apiBaseUrl = (Deno.env.get("MEETING_INTELLIGENCE_API_URL") ??
    "https://whisper-platform-api.vercel.app").replace(/\/+$/, "");
  const response = await fetch(
    `${apiBaseUrl}/api/v1/local-worker/meeting-intelligence/advance`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Workflow-Worker-Token": token,
      },
      body: JSON.stringify({ max_steps: 1 }),
      signal: AbortSignal.timeout(9000),
    },
  );
  const body = await response.text();
  if (!response.ok) {
    throw new Error(`Meeting-intelligence API returned HTTP ${response.status}: ${body.slice(0, 400)}`);
  }
  return body ? JSON.parse(body) : { ok: true, steps: 0 };
}

async function processAssistantJobs(token: string) {
  const apiBaseUrl = (Deno.env.get("MEETING_INTELLIGENCE_API_URL") ??
    "https://whisper-platform-api.vercel.app").replace(/\/+$/, "");
  const response = await fetch(
    `${apiBaseUrl}/api/v1/local-worker/assistant/advance`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Workflow-Worker-Token": token,
      },
      body: JSON.stringify({ limit: 5 }),
      signal: AbortSignal.timeout(9000),
    },
  );
  const body = await response.text();
  if (!response.ok) {
    throw new Error(`Assistant API returned HTTP ${response.status}: ${body.slice(0, 400)}`);
  }
  return body ? JSON.parse(body) : { ok: true, checked: 0 };
}

async function processGmailDeliverySync(workerId: string) {
  const claimedValue = await rpc("claim_gmail_delivery_sync", { p_worker_id: workerId });
  const claimed = Array.isArray(claimedValue) ? claimedValue[0] : claimedValue;
  if (!claimed?.owner_id) {
    return { claimed: 0, notices_detected: 0, cursor_resets: 0, errors: 0 };
  }

  const ownerId = String(claimed.owner_id);
  const historyId = claimed.history_id ? String(claimed.history_id) : null;
  const pageToken = claimed.page_token ? String(claimed.page_token) : null;
  let nextHistoryId = historyId;
  let nextPageToken = pageToken;
  let errorCode: string | null = null;
  let noticesDetected = 0;
  let cursorResets = 0;
  let errors = 0;

  try {
    const clientId = Deno.env.get("GOOGLE_OAUTH_CLIENT_ID");
    const clientSecret = Deno.env.get("GOOGLE_OAUTH_CLIENT_SECRET");
    if (!clientId || !clientSecret) throw new Error("GOOGLE_OAUTH_NOT_CONFIGURED");
    const credentials = await freshGmailCredentials(ownerId, clientId, clientSecret);

    if (!historyId) {
      nextHistoryId = await getGmailProfileHistoryId(credentials.access_token);
      nextPageToken = null;
    } else {
      let page: Awaited<ReturnType<typeof listGmailHistory>>;
      try {
        page = await listGmailHistory(credentials.access_token, historyId, pageToken);
      } catch (error) {
        if ((error as { status?: number }).status !== 404) throw error;
        nextHistoryId = await getGmailProfileHistoryId(credentials.access_token);
        nextPageToken = null;
        errorCode = "GMAIL_HISTORY_CURSOR_RESET";
        cursorResets = 1;
        page = { message_ids: [], next_page_token: null, history_id: nextHistoryId };
      }

      const batches: string[][] = [];
      for (let index = 0; index < page.message_ids.length; index += 10) {
        batches.push(page.message_ids.slice(index, index + 10));
      }
      for (const batch of batches) {
        const results = await Promise.all(batch.map(async (messageId) => {
          try {
            return await getGmailMessageMetadata(credentials.access_token, messageId);
          } catch (error) {
            const status = (error as { status?: number }).status;
            if (status === 404 || status === 410) return null;
            throw error;
          }
        }));
        for (const metadata of results) {
          if (!metadata) continue;
          const failure = classifyGmailDeliveryFailure(metadata);
          if (!failure) continue;
          await reconcileGmailBounce(ownerId, metadata.id, failure);
          noticesDetected += 1;
        }
      }

      nextPageToken = page.next_page_token;
      nextHistoryId = nextPageToken ? historyId : page.history_id;
    }
  } catch (error) {
    errors = 1;
    const message = String(error);
    errorCode = message.includes("GMAIL_METADATA_PERMISSION_REQUIRED")
      ? "GMAIL_METADATA_PERMISSION_REQUIRED"
      : "GMAIL_DELIVERY_SYNC_FAILED";
    nextHistoryId = historyId;
    nextPageToken = pageToken;
    console.error("Gmail delivery sync failed", { owner_id: ownerId, error_code: errorCode });
  }

  await rpc("complete_gmail_delivery_sync", {
    p_owner_id: ownerId,
    p_worker_id: workerId,
    p_history_id: nextHistoryId,
    p_page_token: nextPageToken,
    p_error_code: errorCode,
  });
  return {
    claimed: 1,
    notices_detected: noticesDetected,
    cursor_resets: cursorResets,
    errors,
  };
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
  let calendarSync: Awaited<ReturnType<typeof processCalendarSync>>;
  let gmailSync: Awaited<ReturnType<typeof processGmailDeliverySync>>;
  let meetingIntelligence: Record<string, unknown> = { ok: false, skipped: true };

  try {
    // Dispatch meeting intelligence first so slower calendar/Gmail work cannot
    // consume the Edge Function invocation budget before the API is reached.
    try {
      meetingIntelligence = await processMeetingIntelligence(body.token);
    } catch (error) {
      meetingIntelligence = { ok: false, error: String(error).slice(0, 500) };
      console.error("Meeting-intelligence API advancement failed", meetingIntelligence);
    }
    // Ask Your Meetings jobs otherwise advance only when the app polls; this lets an
    // answer finish even if the app was closed after the question was asked.
    try {
      await processAssistantJobs(body.token);
    } catch (error) {
      console.error("Assistant job advancement failed", String(error).slice(0, 500));
    }
    for (let index = 0; index < 5; index += 1) {
      if (!(await processAction(workerId))) break;
      actions += 1;
    }
    for (let index = 0; index < 5; index += 1) {
      if (!(await processWebhook(workerId))) break;
      webhooks += 1;
    }
    calendarSync = await processCalendarSync(workerId);
    gmailSync = await processGmailDeliverySync(workerId);
    return new Response(
      JSON.stringify({
        ok: true,
        actions_processed: actions,
        webhooks_delivered: webhooks,
        calendar_sync: calendarSync,
        gmail_delivery_sync: gmailSync,
        meeting_intelligence: meetingIntelligence,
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
