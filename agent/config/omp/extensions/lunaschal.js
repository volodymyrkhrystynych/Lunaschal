/**
 * Lunaschal lookups for omp: the offline library, this repository's wiki and
 * code graph, and (when enabled) web research. The same tools, from the same
 * host endpoint, as ../../pi/extensions/lunaschal.js gives pi.
 *
 * The container has no network. These tools call the host through the socket
 * the model calls use (socat's end at 127.0.0.1:8080), and the host runs the
 * lookup — backend/codeagent/lookups.py — so the agent can search without the
 * container ever gaining a network. The host decides which tools exist and
 * writes their descriptions; this file only forwards.
 *
 * What differs from pi's: omp builds tool parameters with a Zod-compatible
 * builder (`pi.zod`), where pi took plain JSON Schema, so the host's schemas are
 * converted. And omp hides a registered tool behind discovery unless it is
 * `essential`, which the agent would not look for.
 *
 * No imports, on purpose, so Vitest can load this file as it is.
 */

export const BASE_URL = 'http://127.0.0.1:8080/lunaschal/tools';

function text(value) {
  return { content: [{ type: 'text', text: value }], details: {} };
}

/** Asks the host what this task may look up. [] when it cannot be reached. */
export async function listTools(fetchImpl = fetch) {
  try {
    const res = await fetchImpl(BASE_URL);
    if (!res.ok) return [];
    const body = await res.json();
    return Array.isArray(body?.tools) ? body.tools : [];
  } catch {
    return [];
  }
}

/** One lookup. Failures come back as text the model reads, never a throw. */
export async function callTool(name, params, signal, fetchImpl = fetch) {
  try {
    const res = await fetchImpl(`${BASE_URL}/${encodeURIComponent(name)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params ?? {}),
      signal,
    });
    // The host sends whitespace keepalives before the JSON while a slow
    // lookup runs; JSON.parse ignores leading whitespace.
    const raw = await res.text();
    let body = null;
    try {
      body = JSON.parse(raw);
    } catch {
      body = null;
    }
    if (body && typeof body.text === 'string') return text(body.text);
    return text(`${name} failed: the host answered ${res.status}.`);
  } catch (e) {
    if (signal?.aborted) return text(`${name} was cancelled.`);
    return text(`${name} failed: ${e?.message ?? e}`);
  }
}

/**
 * A JSON Schema property -> Zod. Covers what lookups.py's tools use: strings,
 * numbers, booleans, string arrays with length bounds, enums. Anything else
 * becomes `z.any()` rather than being refused, so the host can add a tool
 * without this file having to know its shape.
 */
export function toZod(schema, z) {
  let out;
  switch (schema?.type) {
    case 'string':
      out =
        Array.isArray(schema.enum) && schema.enum.length
          ? z.enum(schema.enum)
          : z.string();
      break;
    case 'number':
    case 'integer':
      out = z.number();
      break;
    case 'boolean':
      out = z.boolean();
      break;
    case 'array': {
      out = z.array(schema.items ? toZod(schema.items, z) : z.any());
      if (typeof schema.minItems === 'number') out = out.min(schema.minItems);
      if (typeof schema.maxItems === 'number') out = out.max(schema.maxItems);
      break;
    }
    case 'object':
      out = objectOf(schema, z);
      break;
    default:
      out = z.any();
  }
  return schema?.description ? out.describe(schema.description) : out;
}

export function objectOf(schema, z) {
  const required = new Set(schema?.required ?? []);
  const shape = {};
  for (const [key, prop] of Object.entries(schema?.properties ?? {})) {
    const field = toZod(prop, z);
    shape[key] = required.has(key) ? field : field.optional();
  }
  return z.object(shape);
}

// omp calls the default export with its API alone.
export default async function lunaschal(pi) {
  await register(pi, fetch);
}

export async function register(pi, fetchImpl) {
  const tools = await listTools(fetchImpl);
  for (const tool of tools) {
    pi.registerTool({
      name: tool.name,
      label: tool.name,
      description: tool.description,
      parameters: objectOf(tool.parameters, pi.zod),
      // Top-level, not behind tool discovery; and "read", so it never waits on
      // an approval the container has nobody to give. That includes
      // github_issue_create, which does write: filing is automatic by the
      // user's choice, also from ask and plan tasks, where omp's write
      // permissions are refused. Its limits are the host's (lookups.py).
      loadMode: 'essential',
      approval: 'read',
      async execute(_toolCallId, params, signal) {
        return callTool(tool.name, params, signal, fetchImpl);
      },
    });
  }
}
