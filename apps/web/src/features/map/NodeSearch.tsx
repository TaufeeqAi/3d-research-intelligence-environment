import type { SceneNode } from "@research/scene";
import { kindStyle } from "@research/scene/styles";
import { cn } from "@research/ui";
import { Search } from "lucide-react";
import { useId, useMemo, useState, type KeyboardEvent, type Ref } from "react";

import { KindGlyph } from "./KindGlyph";
import { matchNodes } from "./search";

/**
 * Finds a node of the loaded map by name (combobox pattern): arrow keys move through the
 * matches, Enter picks one, Escape clears the text.
 */
export function NodeSearch({
  nodes,
  label,
  placeholder,
  onPick,
  inputRef,
  className,
  shortcut,
}: {
  nodes: readonly SceneNode[];
  label: string;
  placeholder: string;
  onPick: (node: SceneNode) => void;
  inputRef?: Ref<HTMLInputElement>;
  className?: string;
  /** A key hint shown inside the field, such as "/". */
  shortcut?: string;
}) {
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const listId = useId();
  const matches = useMemo(() => matchNodes(nodes, text), [nodes, text]);
  const expanded = open && text.trim().length > 0;

  function pick(node: SceneNode | undefined) {
    if (!node) return;
    onPick(node);
    setText("");
    setOpen(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true);
      setActive((index) => Math.min(index + 1, matches.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      pick(matches[active]);
    } else if (event.key === "Escape") {
      setText("");
      setOpen(false);
    }
  }

  return (
    <div className={cn("relative", className)}>
      <label className="sr-only" htmlFor={`${listId}-input`}>
        {label}
      </label>
      <Search
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#8fa3c4]"
      />
      <input
        id={`${listId}-input`}
        ref={inputRef}
        role="combobox"
        aria-expanded={expanded}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={expanded && matches[active] ? `${listId}-${active}` : undefined}
        value={text}
        placeholder={placeholder}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => {
          setText(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        className="h-8 w-full rounded-lg border border-white/[0.1] bg-black/35 pr-8 pl-8 text-[0.8125rem] text-[#e8eef9] placeholder:text-[#7b8aa6] focus:border-[#7dd3fc]/60 focus:ring-2 focus:ring-[#7dd3fc]/25 focus:outline-none"
      />
      {shortcut ? (
        <kbd className="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 rounded border border-white/15 px-1.5 font-mono text-[0.625rem] text-[#8fa3c4]">
          {shortcut}
        </kbd>
      ) : null}
      {expanded ? (
        <ul
          id={listId}
          role="listbox"
          aria-label={label}
          className="absolute inset-x-0 top-full z-40 m-0 mt-1 max-h-72 list-none overflow-y-auto rounded-lg border border-white/[0.1] bg-[#0b1224]/95 p-1 shadow-xl backdrop-blur-md"
        >
          {matches.length === 0 ? (
            <li className="px-2.5 py-2 text-[0.8125rem] text-[#9aa6bd]">No node matches.</li>
          ) : (
            matches.map((node, index) => (
              <li
                key={node.id}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={index === active}
                // Pick on mouse down, before the input's blur closes the list.
                onMouseDown={(event) => {
                  event.preventDefault();
                  pick(node);
                }}
                onMouseEnter={() => setActive(index)}
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-[0.8125rem] text-[#e8eef9]",
                  index === active && "bg-[#7dd3fc]/12",
                )}
              >
                <KindGlyph kind={node.kind} />
                <span className="min-w-0 flex-1 truncate">{node.label}</span>
                <span className="shrink-0 text-[0.6875rem] text-[#8fa3c4]">
                  {kindStyle(node.kind).label}
                  {node.year ? ` · ${node.year}` : ""}
                </span>
              </li>
            ))
          )}
        </ul>
      ) : null}
    </div>
  );
}
