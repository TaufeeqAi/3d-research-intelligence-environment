/**
 * A stand-in for the research API in page tests: routes such as "GET /api/v1/me" or
 * "POST /api/v1/workspaces/:w/uploads" answer with JSON, and every request is recorded.
 */

export interface FakeRequest {
  method: string;
  url: URL;
  params: Record<string, string>;
  request: Request;
}

export interface FakeReply {
  status?: number;
  body?: unknown;
}

type Answer =
  | FakeReply
  | Response
  | ((request: FakeRequest) => FakeReply | Response | Promise<FakeReply | Response>);

export interface FakeApi {
  fetch: typeof globalThis.fetch;
  /** Requests received, oldest first. */
  calls: FakeRequest[];
  /** Adds or replaces a route. */
  on(route: string, answer: Answer): void;
  /** Requests made to one route, e.g. "POST /api/v1/workspaces". */
  callsTo(route: string): FakeRequest[];
}

interface Route {
  key: string;
  method: string;
  pattern: RegExp;
  names: string[];
  answer: Answer;
}

function compile(key: string, answer: Answer): Route {
  const [method = "GET", path = "/"] = key.split(" ");
  const names: string[] = [];
  const source = path
    .split("/")
    .map((part) => {
      if (part.startsWith(":")) {
        names.push(part.slice(1));
        return "([^/]+)";
      }
      return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    })
    .join("/");
  return { key, method, pattern: new RegExp(`^${source}$`), names, answer };
}

export function json(body: unknown, status = 200): Response {
  if (status === 204) return new Response(null, { status });
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/** A text/event-stream response that sends the given events and ends. */
export function eventStream(events: { event: string; data: unknown }[]): Response {
  const text = events
    .map(({ event, data }) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
    .join("");
  const bytes = new TextEncoder().encode(`: still working\n\n${text}`);
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      // In two pieces, so the reader has to join an event split across chunks.
      const middle = Math.floor(bytes.length / 2);
      controller.enqueue(bytes.slice(0, middle));
      controller.enqueue(bytes.slice(middle));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

export function fakeApi(routes: Record<string, Answer> = {}): FakeApi {
  const table = new Map<string, Route>();
  const calls: FakeRequest[] = [];
  const on = (key: string, answer: Answer) => table.set(key, compile(key, answer));
  for (const [key, answer] of Object.entries(routes)) on(key, answer);

  const fetch: typeof globalThis.fetch = async (input, init) => {
    const request = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(request.url);
    for (const route of table.values()) {
      if (route.method !== request.method) continue;
      const match = route.pattern.exec(url.pathname);
      if (!match) continue;
      const params = Object.fromEntries(
        route.names.map((name, index) => [name, decodeURIComponent(match[index + 1] ?? "")]),
      );
      const call: FakeRequest = { method: request.method, url, params, request };
      calls.push(call);
      const answer = typeof route.answer === "function" ? await route.answer(call) : route.answer;
      if (answer instanceof Response) return answer;
      return json(answer.body ?? null, answer.status ?? 200);
    }
    calls.push({ method: request.method, url, params: {}, request });
    return json(
      {
        type: "about:blank",
        title: "Not found",
        status: 404,
        detail: `no fake route for ${request.method} ${url.pathname}`,
        code: "not_found",
      },
      404,
    );
  };

  return {
    fetch,
    calls,
    on,
    callsTo: (key) => {
      const route = compile(key, {});
      return calls.filter(
        (call) => call.method === route.method && route.pattern.test(call.url.pathname),
      );
    },
  };
}
