// Next-prompt suggestions, worked out from the chat's history with a simple rule (no model call):
// if the latest message is an earlier one with one word swapped, suggest the same swap on the
// user's other messages. "fibonacci in Python", "twoSum in Python", "fibonacci in C++"
// -> suggest "twoSum in C++".

const MAX_SUGGESTIONS = 2;

const words = (text: string) => text.trim().split(/\s+/);
// For comparing words: case and trailing punctuation ("Python?") don't matter.
const normal = (word: string) => word.toLowerCase().replace(/[.,!?;:]+$/, "");

export function suggestNext(asked: string[]): string[] {
  const latest = asked.at(-1);
  if (!latest) return [];
  const latestWords = words(latest);
  const askedAlready = new Set(asked.map((text) => words(text).map(normal).join(" ")));
  const suggestions: string[] = [];

  for (const earlier of asked.slice(0, -1).reverse()) {
    const swap = oneWordSwap(words(earlier), latestWords);
    if (!swap) continue;
    // Apply the same swap to every other message that has the swapped-out word, newest first.
    for (const other of asked.slice(0, -1).reverse()) {
      const otherWords = words(other);
      if (other === earlier || !otherWords.some((word) => normal(word) === swap.from)) continue;
      const suggestion = otherWords.map((word) => (normal(word) === swap.from ? swap.to : word)).join(" ");
      const key = words(suggestion).map(normal).join(" ");
      if (askedAlready.has(key) || suggestions.includes(suggestion)) continue;
      suggestions.push(suggestion);
      if (suggestions.length === MAX_SUGGESTIONS) return suggestions;
    }
  }
  return suggestions;
}

// The one word that differs between two messages of the same length, or null.
function oneWordSwap(before: string[], after: string[]): { from: string; to: string } | null {
  if (before.length !== after.length) return null;
  const differ = before.flatMap((word, i) => (normal(word) === normal(after[i]) ? [] : [i]));
  if (differ.length !== 1) return null;
  const i = differ[0];
  return { from: normal(before[i]), to: after[i].replace(/[.,!?;:]+$/, "") };
}
