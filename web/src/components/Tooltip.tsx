import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export interface TipAnchor {
  /** viewport coordinates of the point the tooltip should attach to */
  x: number;
  y: number;
  /** optional anchor box height — the tooltip flips below it if there is no room above */
  h?: number;
}

/** Floating tooltip rendered into <body>, kept inside the viewport. Purely presentational (pointer-events: none). */
export function Tooltip({
  anchor,
  children,
  placement = 'top',
}: {
  anchor: TipAnchor | null;
  children: ReactNode;
  /** 'top' centres above the anchor; 'side' sits to the right of it (left when there is no room) */
  placement?: 'top' | 'side';
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!anchor || !el) {
      setPos(null);
      return;
    }
    const r = el.getBoundingClientRect();
    const gap = 12;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left: number;
    let top: number;
    if (placement === 'side') {
      left = anchor.x + 16;
      if (left + r.width > vw - 8) left = anchor.x - 16 - r.width;
      left = Math.max(8, left);
      top = anchor.y - r.height / 2;
      top = Math.max(8, Math.min(vh - r.height - 8, top));
    } else {
      left = anchor.x - r.width / 2;
      left = Math.max(8, Math.min(vw - r.width - 8, left));
      top = anchor.y - r.height - gap;
      if (top < 8) top = anchor.y + (anchor.h ?? 0) + gap;
      if (top + r.height > vh - 8) top = Math.max(8, vh - r.height - 8);
    }
    setPos((p) => (p && Math.abs(p.left - left) < 0.5 && Math.abs(p.top - top) < 0.5 ? p : { left, top }));
  }, [anchor, children, placement]);

  if (!anchor) return null;
  return createPortal(
    <div
      ref={ref}
      className="tooltip"
      role="tooltip"
      style={pos ? { left: pos.left, top: pos.top } : { left: -9999, top: -9999, visibility: 'hidden' }}
    >
      {children}
    </div>,
    document.body,
  );
}

/** Helper: anchor at the top-centre of an element. */
export function anchorOf(el: Element): TipAnchor {
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top, h: r.height };
}
