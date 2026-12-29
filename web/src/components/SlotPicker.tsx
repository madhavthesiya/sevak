import { useMemo, useState } from "react";
import type { FreeSlot } from "@/api/endpoints";
import { formatDay, formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Free start times, one day at a time. Used to make a booking and to move one. */
export function SlotPicker({ slots, value, onChange }: { slots: FreeSlot[]; value?: string; onChange: (start: string) => void }) {
  const [day, setDay] = useState<string>();
  const days = useMemo(() => [...new Set(slots.map((s) => s.date))], [slots]);
  const activeDay = day && days.includes(day) ? day : days[0];
  const times = useMemo(() => slots.filter((s) => s.date === activeDay), [slots, activeDay]);

  return (
    <div className="grid min-w-0 gap-3">
      <div role="group" aria-label="Day" className="-mx-1 flex gap-1.5 overflow-x-auto px-1 py-1">
        {days.map((d) => (
          <button
            type="button"
            key={d}
            aria-pressed={d === activeDay}
            onClick={() => setDay(d)}
            className={cn(
              "shrink-0 rounded-md border border-input px-3 py-2 text-sm font-medium whitespace-nowrap",
              d === activeDay ? "border-ink bg-ink text-white" : "bg-card hover:bg-accent",
            )}
          >
            {formatDay(`${d}T06:30:00Z`)}
          </button>
        ))}
      </div>
      <div role="group" aria-label="Start time" className="grid grid-cols-3 gap-1.5 sm:grid-cols-5 md:grid-cols-6">
        {times.map((t) => (
          <button
            type="button"
            key={t.start}
            aria-pressed={t.start === value}
            onClick={() => onChange(t.start)}
            className={cn(
              "figures h-11 rounded-md border border-input text-sm",
              t.start === value ? "border-auto-green bg-auto-green text-white" : "bg-card hover:bg-accent",
            )}
          >
            {formatTime(t.start)}
          </button>
        ))}
      </div>
    </div>
  );
}
