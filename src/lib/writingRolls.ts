// Chaos Gacha and Celestial Grimoire, the pure half (backend/writing/rolls.py
// owns every roll; this only words and arranges what it returns).
import type { WritingRoll } from '../hooks/api';

export const CATEGORY_LABELS: Record<string, string> = {
  ability: 'Ability',
  item: 'Item',
  familiar: 'Familiar',
  trait: 'Trait',
  skill: 'Skill',
  random: 'Random',
};

export function titleCase(word: string): string {
  return word ? word[0].toUpperCase() + word.slice(1) : word;
}

/** "Rare Skill" — the original app's header line for a result. */
export function rollHeadline(roll: WritingRoll): string {
  if (roll.system === 'grimoire')
    return [roll.category, `${roll.cost ?? 0} pts`].filter(Boolean).join(' · ');
  return `${roll.rarityName ?? ''} ${CATEGORY_LABELS[roll.category] ?? titleCase(roll.category)}`.trim();
}

/** The text Copy puts on the clipboard, in the original's shape:
 * [Name]
 * |Rarity: Rare Skill|
 * description */
export function copyText(roll: WritingRoll): string {
  if (roll.system === 'grimoire')
    return `[${roll.name}]\n|${rollHeadline(roll)}|\n${roll.description}`.trim();
  return `[${roll.name}]\n|Rarity: ${rollHeadline(roll)}|\n${roll.description}`.trim();
}

/** "+50" / "−20" for the bonus line; 0 says nothing. */
export function signed(n: number): string {
  if (!n) return '';
  return n > 0 ? `+${n}` : `−${Math.abs(n)}`;
}

/** Distinct, non-empty domains of a grimoire's entries, in first-seen order. */
export function domains(entries: { domain: string }[]): string[] {
  return [...new Set(entries.map(e => e.domain.trim()).filter(Boolean))];
}
