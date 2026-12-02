import { useRef, type KeyboardEvent } from 'react';
import type { Champion, Role } from '../types';
import { ROLES, ROLE_LABEL, mainRoles } from '../lib/champ';

/** Role filter chips: All / Top / Jungle / Mid / ADC / Support. */
export function RoleFilter({ value, onChange, label = 'Role' }: { value: Role | null; onChange: (r: Role | null) => void; label?: string }) {
  return (
    <div className="chips" role="group" aria-label={`${label} filter`}>
      <button type="button" className="chip" aria-pressed={value === null} onClick={() => onChange(null)}>
        All
      </button>
      {ROLES.map((r) => (
        <button
          type="button"
          key={r.role}
          className="chip"
          aria-pressed={value === r.role}
          onClick={() => onChange(value === r.role ? null : r.role)}
        >
          {r.label}
        </button>
      ))}
    </div>
  );
}

/** Accessible segmented control (radiogroup with roving focus). */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { id: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
  label: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    let next = -1;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (i + 1) % options.length;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (i - 1 + options.length) % options.length;
    if (e.key === 'Home') next = 0;
    if (e.key === 'End') next = options.length - 1;
    if (next >= 0) {
      e.preventDefault();
      const opt = options[next];
      if (opt) onChange(opt.id);
      refs.current[next]?.focus();
    }
  };
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((o, i) => (
        <button
          key={o.id}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="radio"
          aria-checked={o.id === value}
          tabIndex={o.id === value ? 0 : -1}
          onClick={() => onChange(o.id)}
          onKeyDown={(e) => onKey(e, i)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function RolePills({ champ, max = 3 }: { champ: Champion; max?: number }) {
  const roles = mainRoles(champ).slice(0, max);
  if (!roles.length) return null;
  return (
    <span className="role-pills">
      {roles.map((r) => (
        <span key={r} className="pill">
          {ROLE_LABEL[r]}
        </span>
      ))}
    </span>
  );
}
