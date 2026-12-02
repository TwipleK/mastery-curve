import type { Champion, CurveBlock, MasteryBin, Role } from '../types';

export const ROLES: { role: Role; label: string; short: string }[] = [
  { role: 'TOP', label: 'Top', short: 'Top' },
  { role: 'JUNGLE', label: 'Jungle', short: 'Jg' },
  { role: 'MIDDLE', label: 'Mid', short: 'Mid' },
  { role: 'BOTTOM', label: 'ADC', short: 'ADC' },
  { role: 'UTILITY', label: 'Support', short: 'Sup' },
];

export const ROLE_LABEL: Record<Role, string> = {
  TOP: 'Top',
  JUNGLE: 'Jungle',
  MIDDLE: 'Mid',
  BOTTOM: 'ADC',
  UTILITY: 'Support',
};

/** A champion qualifies for a role filter when at least this share of its games are in that role. */
export const ROLE_MIN_SHARE = 0.15;

export const isRole = (v: string | null): v is Role =>
  v === 'TOP' || v === 'JUNGLE' || v === 'MIDDLE' || v === 'BOTTOM' || v === 'UTILITY';

export function playsRole(c: Champion, role: Role | null): boolean {
  if (!role) return true;
  return (c.roles ?? []).some((r) => r.role === role && r.share >= ROLE_MIN_SHARE);
}

/** Roles worth showing as pills (share ≥ 15%). Falls back to the main role. */
export function mainRoles(c: Champion): Role[] {
  const rs = (c.roles ?? []).filter((r) => r.share >= ROLE_MIN_SHARE).map((r) => r.role);
  if (rs.length) return rs;
  const first = c.roles?.[0];
  return first ? [first.role] : [];
}

export function iconUrl(version: string, key: string): string {
  return `https://ddragon.leagueoflegends.com/cdn/${version}/img/champion/${key}.png`;
}

/** Lower-case alphanumerics only: "Kha'Zix" → "khazix", "Nunu & Willump" → "nunuwillump". */
export const normalize = (s: string) =>
  s
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '');

/** Champion has usable data at all. */
export function hasData(c: CurveBlock): boolean {
  return c.n > 0 && Array.isArray(c.curve) && c.curve.length > 0;
}

/** Geometric centre of a mastery bin on the chart's log axis (values below 1k are treated as 1k). */
export function binCentre(bin: MasteryBin, xMax: number): number {
  const lo = Math.max(bin.lo, 1000);
  const hi = Math.max(bin.hi ?? xMax, lo * 1.0001);
  return Math.sqrt(lo * hi);
}

/** Index of the bin that contains mastery m (m ≥ 1). */
export function binIndexFor(bins: MasteryBin[], m: number): number {
  for (let i = 0; i < bins.length; i++) {
    const b = bins[i]!;
    if (b.lo === 0 && b.hi === 0) {
      if (m === 0) return i;
      continue;
    }
    if (m >= b.lo && (b.hi === null || m < b.hi)) return i;
  }
  return bins.length - 1;
}

export function confidenceLabel(c: Champion['confidence']): string {
  return c === 'high' ? 'High confidence' : c === 'medium' ? 'Medium confidence' : 'Low confidence — few games';
}
