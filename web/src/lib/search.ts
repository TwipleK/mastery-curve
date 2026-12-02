import type { Champion } from '../types';
import { normalize } from './champ';

/** Common community nicknames → Data Dragon key. Matching is on normalised strings. */
const ALIASES: Record<string, string[]> = {
  Aatrox: ['aat'],
  Alistar: ['ali'],
  Amumu: ['mumu'],
  Anivia: ['ani', 'bird'],
  Aphelios: ['aph', 'alpha'],
  AurelionSol: ['asol', 'sol', 'aurelion'],
  Belveth: ['bel', 'belv'],
  Blitzcrank: ['blitz'],
  Caitlyn: ['cait'],
  Camille: ['cam'],
  Cassiopeia: ['cass', 'cassio'],
  Chogath: ['cho'],
  Corki: ['cork'],
  Darius: ['dar'],
  DrMundo: ['mundo'],
  Evelynn: ['eve'],
  Ezreal: ['ez'],
  Fiddlesticks: ['fiddle', 'fid'],
  Gangplank: ['gp'],
  Hecarim: ['heca', 'hec'],
  Heimerdinger: ['heimer', 'donger'],
  Illaoi: ['illa'],
  Irelia: ['ire'],
  JarvanIV: ['j4', 'jarvan'],
  Kaisa: ['kai'],
  Kalista: ['kali'],
  Karthus: ['karth'],
  Kassadin: ['kass', 'kassa'],
  Katarina: ['kat', 'kata'],
  Khazix: ['kha', 'k6'],
  Kindred: ['kin'],
  KogMaw: ['kog'],
  KSante: ['ksant'],
  Leblanc: ['lb'],
  LeeSin: ['lee'],
  Leona: ['leo'],
  Lissandra: ['liss'],
  Lucian: ['luc'],
  Malphite: ['malph', 'malp'],
  Malzahar: ['malz', 'malza'],
  Maokai: ['mao'],
  MasterYi: ['yi', 'master'],
  MissFortune: ['mf'],
  MonkeyKing: ['wu', 'wukong', 'wk'],
  Mordekaiser: ['morde', 'mord'],
  Morgana: ['morg'],
  Nautilus: ['naut', 'nauti'],
  Nidalee: ['nid', 'nida'],
  Nocturne: ['noc', 'noct'],
  Nunu: ['nunu', 'willump'],
  Orianna: ['ori'],
  Pantheon: ['panth', 'pant'],
  RekSai: ['rek', 'reksai'],
  Renekton: ['renek', 'croc'],
  Rengar: ['rengo'],
  Samira: ['sam'],
  Sejuani: ['sej', 'seju'],
  Seraphine: ['sera'],
  Shyvana: ['shyv', 'shyva'],
  Smolder: ['smol'],
  TahmKench: ['tk', 'tahm', 'kench'],
  Taliyah: ['tali'],
  Tristana: ['trist'],
  Tryndamere: ['trynd', 'tryn'],
  TwistedFate: ['tf'],
  Twitch: ['twi'],
  Velkoz: ['vel', 'velk'],
  Vladimir: ['vlad'],
  Volibear: ['voli'],
  Warwick: ['ww'],
  XinZhao: ['xin'],
  Yasuo: ['yas'],
  Zilean: ['zil'],
};

interface Entry {
  champ: Champion;
  nName: string; // normalised name
  nKey: string; // normalised key
  words: string[]; // normalised words of the name
  aliases: string[];
}

export interface SearchIndex {
  entries: Entry[];
}

export function buildSearchIndex(champs: Champion[]): SearchIndex {
  return {
    entries: champs.map((c) => ({
      champ: c,
      nName: normalize(c.name),
      nKey: normalize(c.key),
      words: c.name
        .split(/[\s'&.\-]+/)
        .map(normalize)
        .filter(Boolean),
      aliases: (ALIASES[c.key] ?? []).map(normalize),
    })),
  };
}

/** Subsequence score: higher when the matched characters are close together and early. */
function subsequence(q: string, s: string): number {
  let qi = 0;
  let first = -1;
  let last = -1;
  for (let i = 0; i < s.length && qi < q.length; i++) {
    if (s[i] === q[qi]) {
      if (first < 0) first = i;
      last = i;
      qi++;
    }
  }
  if (qi < q.length) return 0;
  const spread = last - first + 1 - q.length; // gaps
  return 300 - spread * 8 - first * 2;
}

function scoreEntry(q: string, e: Entry): number {
  if (e.aliases.includes(q)) return 1000;
  if (e.nName === q || e.nKey === q) return 990;
  let best = 0;
  if (e.nName.startsWith(q)) best = Math.max(best, 900 - (e.nName.length - q.length));
  if (e.nKey.startsWith(q)) best = Math.max(best, 880 - (e.nKey.length - q.length));
  if (best) return best;
  for (let i = 1; i < e.words.length; i++) {
    if (e.words[i]!.startsWith(q)) best = Math.max(best, 700 - i * 5);
  }
  for (const a of e.aliases) if (a.startsWith(q)) best = Math.max(best, 650 - (a.length - q.length));
  if (best) return best;
  if (e.nName.includes(q)) best = 500 - e.nName.indexOf(q);
  if (best) return best;
  return Math.max(subsequence(q, e.nName), subsequence(q, e.nKey) - 10);
}

export function searchChampions(index: SearchIndex, query: string, limit = 8): Champion[] {
  const q = normalize(query);
  if (!q) return [];
  const scored: { c: Champion; s: number }[] = [];
  for (const e of index.entries) {
    const s = scoreEntry(q, e);
    if (s > 0) scored.push({ c: e.champ, s });
  }
  scored.sort((a, b) => b.s - a.s || a.c.name.localeCompare(b.c.name));
  return scored.slice(0, limit).map((x) => x.c);
}

/** Resolve a URL segment (Data Dragon key, name slug, or alias) to a champion. */
export function resolveChampion(index: SearchIndex, segment: string): Champion | undefined {
  const q = normalize(decodeURIComponent(segment));
  if (!q) return undefined;
  const exact = index.entries.find((e) => e.nKey === q || e.nName === q);
  if (exact) return exact.champ;
  return index.entries.find((e) => e.aliases.includes(q))?.champ;
}
