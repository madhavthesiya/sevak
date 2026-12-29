import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageCircleQuestion, SendHorizontal } from "lucide-react";
import { ApiError, errorMessage } from "@/api/client";
import { ErrorNote, RowSkeletons } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { ActionCard } from "@/support/ActionCard";
import { agent, openChat, type Chat, type ChatMessage } from "@/support/agent";

const MAX_LENGTH = 1000;
const SUGGESTIONS = ["When is my next booking?", "Move my next booking to another day", "What does kitchen cleaning cost?"];

function Bubble({ message }: { message: Pick<ChatMessage, "from" | "text"> }) {
  const mine = message.from === "customer";
  return (
    <div className={cn("w-fit max-w-[85%] rounded-md px-3.5 py-2.5", mine ? "ml-auto bg-ink text-white" : "border bg-card")}>
      <span className="sr-only">{mine ? "You: " : "Assistant: "}</span>
      {/* Plain text on purpose: nothing the assistant writes is ever treated as HTML or a link. */}
      <span className="break-words whitespace-pre-line">{message.text}</span>
    </div>
  );
}

const actionsOf = (chat: Chat) => chat.messages.flatMap((message) => message.actions);

function Conversation({ userId }: { userId: number }) {
  const client = useQueryClient();
  const [id, setId] = useState(() => openChat.get(userId));
  const [draft, setDraft] = useState("");
  const end = useRef<HTMLDivElement>(null);

  const chat = useQuery({
    queryKey: ["chat", id],
    queryFn: () => agent.read(id!),
    enabled: id !== undefined,
    retry: false,
    // Reading the chat is also what finds out how an unanswered request ended.
    refetchInterval: ({ state }) => (state.data && actionsOf(state.data).some((a) => a.settling) ? 3000 : false),
  });
  const show = (next?: Chat) => {
    openChat.set(userId, next?.conversationId);
    if (next) client.setQueryData(["chat", next.conversationId], next);
    setId(next?.conversationId);
  };

  const send = useMutation({
    mutationFn: (text: string) => agent.send(text, id),
    onSuccess: show,
    // Nothing was saved, so the text goes back into the box to be sent again.
    onError: (_, text) => setDraft((current) => current || text),
  });
  const press = useMutation({
    mutationFn: ({ id, confirm }: { id: string; confirm: boolean }) => (confirm ? agent.confirm(id) : agent.dismiss(id)),
    onSuccess: show,
    // It may have gone through all the same, so show what the server has.
    onError: () => client.invalidateQueries({ queryKey: ["chat", id] }),
  });

  // The page behind the chat shows bookings too, so load them again after each change.
  const done = chat.data ? actionsOf(chat.data).filter((a) => a.state === "done").length : undefined;
  const seen = useRef(done);
  useEffect(() => {
    if (seen.current !== undefined && done !== undefined && done > seen.current) {
      client.invalidateQueries({ predicate: (query) => query.queryKey[0] !== "chat" });
    }
    seen.current = done;
  }, [client, done]);

  const startOver = () => {
    send.reset();
    press.reset();
    show(undefined);
  };

  const messages = chat.data?.messages ?? [];
  const waiting = send.isPending ? send.variables : undefined;
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages.length, waiting, send.isError]);

  // The demo's nightly reset deletes old chats.
  const gone = chat.error instanceof ApiError && chat.error.status === 404;
  const over = chat.data?.handedOver || (send.error instanceof ApiError && send.error.code === "chat-over");

  const submit = (text: string) => {
    const message = text.trim();
    if (!message || send.isPending) return;
    setDraft("");
    press.reset();
    send.mutate(message);
  };

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {chat.isLoading ? (
          <RowSkeletons rows={3} className="h-14" />
        ) : chat.isError && !gone ? (
          <ErrorNote error={chat.error} onRetry={() => chat.refetch()} />
        ) : (
          <>
            {messages.length === 0 && waiting === undefined && (
              <div className="grid gap-3">
                <p>Ask about bookings and prices, or say what you'd like to book, move, cancel or complain about.</p>
                <ul className="grid justify-items-start gap-2">
                  {SUGGESTIONS.map((text) => (
                    <li key={text}>
                      <Button variant="outline" size="sm" onClick={() => submit(text)}>
                        {text}
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <ul role="log" aria-label="Chat" className="grid gap-2.5">
              {messages.map((message, index) => (
                <li key={index}>
                  <Bubble message={message} />
                  {message.actions.map((action) => (
                    <ActionCard
                      key={action.id}
                      action={action}
                      busy={press.isPending && press.variables.id === action.id}
                      onConfirm={() => press.mutate({ id: action.id, confirm: true })}
                      onDismiss={() => press.mutate({ id: action.id, confirm: false })}
                    />
                  ))}
                </li>
              ))}
              {waiting !== undefined && (
                <li>
                  <Bubble message={{ from: "customer", text: waiting }} />
                </li>
              )}
            </ul>
            <div role="status" className="mt-2.5 text-sm text-ink-soft">
              {waiting !== undefined && "Checking…"}
            </div>
            {(send.isError || press.isError) && (
              <p role="alert" className="mt-1 text-sm font-medium text-danger">
                {errorMessage(send.error ?? press.error)}
              </p>
            )}
          </>
        )}
        <div ref={end} />
      </div>

      <div className="border-t bg-card px-5 py-4">
        {over || gone ? (
          <Button className="w-full" onClick={startOver}>
            Start a new chat
          </Button>
        ) : (
          <form
            className="grid gap-2"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              submit(draft);
            }}
          >
            <div className="flex items-end gap-2">
              <Textarea
                aria-label="Your message"
                rows={2}
                maxLength={MAX_LENGTH}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e: KeyboardEvent) => {
                  if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
                  e.preventDefault();
                  submit(draft);
                }}
              />
              <Button type="submit" size="icon" aria-label="Send" disabled={!draft.trim() || send.isPending}>
                <SendHorizontal aria-hidden />
              </Button>
            </div>
            <p className="text-xs text-ink-soft">
              Answers come from an AI service and can be wrong. Don't share passwords, card numbers or other personal details.
            </p>
          </form>
        )}
      </div>
    </>
  );
}

export default function SupportChat({ userId }: { userId: number }) {
  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button size="lg" className="fixed right-4 bottom-4 z-20 shadow-lg md:right-6 md:bottom-6">
          <MessageCircleQuestion aria-hidden /> Help
        </Button>
      </SheetTrigger>
      <SheetContent className="w-full gap-0 bg-paper p-0 sm:max-w-md">
        <div className="border-b bg-auto-yellow px-5 py-4 pr-12">
          <SheetTitle className="font-display text-2xl">SEVAK help</SheetTitle>
          <SheetDescription className="text-sm text-ink">An AI assistant. It changes nothing until you confirm.</SheetDescription>
        </div>
        <Conversation key={userId} userId={userId} />
      </SheetContent>
    </Sheet>
  );
}
