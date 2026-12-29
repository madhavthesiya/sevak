import { ApiError } from "@/api/client";
import { clearToken, readToken } from "@/auth/token";

/** Where the support agent runs. Without it the chat isn't shown at all. */
export const AGENT_URL = (import.meta.env.VITE_AGENT_URL ?? "").replace(/\/$/, "");

/** A change the assistant prepared. `settling` means its result isn't known yet, so ask again shortly. */
export type Action = {
  id: string;
  kind: "cancel" | "reschedule" | "book" | "complain";
  state: "proposed" | "dismissed" | "expired" | "executing" | "done" | "failed" | "unknown";
  card: { title: string; rows: { label: string; value: string }[]; button: string };
  expiresAt: string;
  settling: boolean;
  message: string | null;
};
export type ChatMessage = { from: "customer" | "assistant"; text: string; actions: Action[] };
export type Chat = { conversationId: string; messages: ChatMessage[]; handedOver: boolean };

async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(AGENT_URL + path, {
      method,
      headers: { Authorization: `Bearer ${readToken() ?? ""}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "urn:sevak:error:network", "We can't reach the assistant. Check your connection and try again.");
  }
  const json = await response.json().catch(() => ({}));
  if (response.ok) return json as T;
  if (response.status === 401) {
    clearToken();
    window.dispatchEvent(new Event("sevak:signed-out"));
  }
  throw new ApiError(response.status, json.type ?? "", json.detail ?? "Something went wrong. Please try again.");
}

export const agent = {
  send: (message: string, conversationId?: string) => request<Chat>("POST", "/chat", { message, conversationId }),
  confirm: (actionId: string) => request<Chat>("POST", `/actions/${actionId}/confirm`),
  dismiss: (actionId: string) => request<Chat>("POST", `/actions/${actionId}/dismiss`),
  read: (conversationId: string) => request<Chat>("GET", `/conversations/${conversationId}`),
};

/** The open chat survives a reload of this tab, and nothing else: the ID is all it takes to find it again. */
export const openChat = {
  key: (userId: number) => `sevak.chat.${userId}`,
  get: (userId: number) => sessionStorage.getItem(openChat.key(userId)) ?? undefined,
  set: (userId: number, id?: string) =>
    id ? sessionStorage.setItem(openChat.key(userId), id) : sessionStorage.removeItem(openChat.key(userId)),
};
