import { memo, useState } from 'react';
import { useData } from '../data/DataContext';

interface Props {
  champKey: string;
  name: string;
  size: number;
  round?: boolean;
  eager?: boolean;
  className?: string;
}

/** Data Dragon square icon with the baked-in border cropped away. Falls back to initials if it fails. */
export const ChampIcon = memo(function ChampIcon({ champKey, name, size, round, eager, className }: Props) {
  const { icon } = useData();
  const [failed, setFailed] = useState(false);
  return (
    <span
      className={`champ-icon${round ? ' is-round' : ''}${className ? ` ${className}` : ''}`}
      style={{ width: size, height: size }}
    >
      {failed ? (
        <span
          aria-hidden="true"
          style={{
            display: 'grid',
            placeItems: 'center',
            width: '100%',
            height: '100%',
            fontSize: Math.max(9, size * 0.36),
            fontWeight: 600,
            color: 'var(--muted)',
          }}
        >
          {name.slice(0, 2)}
        </span>
      ) : (
        <img
          src={icon(champKey)}
          alt=""
          width={size}
          height={size}
          loading={eager ? 'eager' : 'lazy'}
          decoding="async"
          draggable={false}
          onError={() => setFailed(true)}
        />
      )}
    </span>
  );
});
