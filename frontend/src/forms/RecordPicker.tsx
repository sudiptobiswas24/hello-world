import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";

import { get, list, type Query } from "../api/client";

export interface PickerProps<T extends { id: number }> {
  endpoint: string;
  value: number | null;
  onChange: (id: number | null, row: T | null) => void;
  label: (row: T) => string;
  /** A second line under each choice (a code, a balance). */
  detail?: (row: T) => string;
  /** Narrowing every search carries (?role_assignments__role=customer). */
  fixed?: Query;
  placeholder?: string;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  ariaLabel?: string;
  /** The id of the refusal or hint under the box (Field's), read with the box's name. */
  describedBy?: string;
  autoFocus?: boolean;
}

/**
 * Choose one record of a list too long to show whole: type part of its
 * name or code, pick from what the server finds. Arrow keys and Enter, or
 * the mouse. Asks the server as typing pauses, eight at a time; the one
 * chosen is shown by name, read once if the page did not already have it.
 */
export function RecordPicker<T extends { id: number }>(props: PickerProps<T>) {
  const { endpoint, value, onChange, label, detail, fixed, placeholder, disabled, invalid, ariaLabel, describedBy, autoFocus } = props;
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [active, setActive] = useState(0);
  const [chosen, setChosen] = useState<T | null>(null);
  const box = useRef<HTMLInputElement>(null);
  // The close a blur schedules, so a focus that comes back first can call it off (O463). Left to run, it closed the
  // list someone had just reopened: on the add-line row, quantity, price and Add line could all be answered and the
  // picker typed in again inside its 120 ms, and the list shut under them with nothing chosen.
  const closing = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(closing.current), []);

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(typed), 200);
    return () => window.clearTimeout(timer);
  }, [typed]);

  // While the next search is asked, the rows found for the last stay (only for the same list and narrowing): emptied
  // to "Searching…" between the two, a row being clicked went from under the pointer and the click chose nothing.
  // That is how the add row's charge test came to depend on the machine's speed (a list answered just after the
  // search changed was clicked as it was taken away).
  const found = useQuery({
    queryKey: ["pick", endpoint, fixed, search],
    queryFn: ({ signal }) => list<T>(endpoint, { ...fixed, search, page_size: 8 }, signal),
    enabled: open,
    staleTime: 30_000,
    placeholderData: (previous, previousQuery) =>
      previousQuery && previousQuery.queryKey[1] === endpoint
        && JSON.stringify(previousQuery.queryKey[2] ?? null) === JSON.stringify(fixed ?? null) ? previous : undefined,
  });
  const current = useQuery({
    queryKey: ["record", endpoint, String(value)],
    queryFn: ({ signal }) => get<T>(`${endpoint}${value}/`, undefined, signal),
    enabled: value !== null && chosen?.id !== value,
    staleTime: 60_000,
  });
  const shown = value === null ? null : chosen?.id === value ? chosen : current.data ?? null;
  const rows = found.data?.rows ?? [];
  // Nothing to show until the first answer, or a last answer of nothing kept while the next is asked.
  const searching = found.isPending || (found.isPlaceholderData && rows.length === 0);
  // The rows on the list answer what is in the box: not while typing pauses, nor while the search is out and the last
  // one's rows are kept. Enter chooses from them only then. Before, Enter took rows[active] whatever they answered, and
  // a code typed and entered on a slow server booked the line to the first row of the list before (review of O495).
  const answered = typed === search && found.isSuccess && !found.isPlaceholderData;
  // The search an Enter pressed before its answer waits for: the first row it finds is chosen when it comes.
  const [waiting, setWaiting] = useState<string | null>(null);

  const choose = (row: T | null) => {
    setWaiting(null);
    setChosen(row);
    onChange(row ? row.id : null, row);
    setOpen(false);
    setTyped("");
  };

  useEffect(() => {
    if (waiting === null) return;
    if (found.isError) setWaiting(null);
    else if (answered && search === waiting) {
      setWaiting(null);
      if (rows[0]) choose(rows[0]);
    }
  });

  return (
    <div className={`picker${invalid ? " invalid" : ""}${disabled ? " disabled" : ""}`}>
      <input
        ref={box}
        id={props.id}
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        aria-activedescendant={open && rows[active] ? `${listId}-${active}` : undefined}
        autoFocus={autoFocus}
        disabled={disabled}
        placeholder={shown ? undefined : placeholder ?? "Type to search"}
        value={open ? typed : shown ? label(shown) : ""}
        onFocus={() => {
          window.clearTimeout(closing.current);
          setOpen(true);
          setActive(0);
        }}
        onBlur={() => {
          // An Enter still waiting is called off: chosen once the person is in the next box, it would write over what
          // they are typing there (a charge chosen on the add row fills its description, the box after it).
          setWaiting(null);
          closing.current = window.setTimeout(() => setOpen(false), 120);
        }}
        onChange={(event) => {
          setWaiting(null);
          setTyped(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setOpen(true);
            setActive((i) => Math.min(i + 1, rows.length - 1));
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setActive((i) => Math.max(i - 1, 0));
          } else if (event.key === "Enter" && open) {
            event.preventDefault();
            if (answered) {
              if (rows[active]) choose(rows[active]!);
            } else {
              // What is typed is asked at once, not after the pause, and its first row chosen when it answers.
              setSearch(typed);
              setWaiting(typed);
            }
          } else if (event.key === "Escape") {
            setWaiting(null);
            setOpen(false);
            setTyped("");
          } else if (event.key === "Backspace" && !typed && shown && !open) {
            choose(null);
          }
        }}
      />
      {open && (
        <ul id={listId} role="listbox" className="picker-list">
          {searching && <li className="none">Searching…</li>}
          {found.isError && <li className="none">Could not search: {found.error.message}</li>}
          {!searching && !found.isError && rows.length === 0 && <li className="none">Nothing matches “{search}”.</li>}
          {rows.map((row, index) => (
            <li
              key={row.id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              className={index === active ? "active" : undefined}
              onMouseEnter={() => setActive(index)}
              onMouseDown={(event) => {
                event.preventDefault();
                choose(row);
              }}
            >
              <span>{label(row)}</span>
              {detail && <small>{detail(row)}</small>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
