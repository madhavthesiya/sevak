import { Button } from "@/components/ui/button";
import { formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Action } from "@/support/agent";

const OUTCOME: Partial<Record<Action["state"], string>> = {
  dismissed: "Closed. Nothing was changed.",
  expired: "This offer has expired. Ask again if you still want it.",
  executing: "Working on it…",
};

/** A change the assistant prepared. Only this card's button makes it happen, never the chat itself. */
export function ActionCard({
  action,
  busy,
  onConfirm,
  onDismiss,
}: {
  action: Action;
  busy: boolean;
  onConfirm: () => void;
  onDismiss: () => void;
}) {
  const { card, state } = action;
  const title = `action-${action.id}`;
  return (
    <section aria-labelledby={title} className="mt-2.5 rounded-md border-2 border-ink bg-card">
      <h3 id={title} className="border-b-2 border-dotted border-input px-4 py-2.5 font-semibold">
        {card.title}
      </h3>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 px-4 py-3 text-sm">
        {card.rows.map((row) => (
          <div key={row.label} className="contents">
            <dt className="text-ink-soft">{row.label}</dt>
            <dd className="min-w-0 text-right font-medium break-words">{row.value}</dd>
          </div>
        ))}
      </dl>
      <div className="px-4 pb-4">
        {state === "proposed" ? (
          <div className="grid gap-2">
            <div className="flex flex-wrap gap-2">
              <Button className="flex-1" disabled={busy} onClick={onConfirm}>
                {busy ? "Working on it…" : card.button}
              </Button>
              <Button variant="outline" disabled={busy} onClick={onDismiss}>
                Not now
              </Button>
            </div>
            <p className="text-xs text-ink-soft">Nothing changes until you press the button. Open until {formatTime(action.expiresAt)}.</p>
          </div>
        ) : (
          <p role="status" className={cn("text-sm font-semibold", state === "done" && "text-auto-green", state === "failed" && "text-danger")}>
            {action.message ?? OUTCOME[state]}
          </p>
        )}
      </div>
    </section>
  );
}
