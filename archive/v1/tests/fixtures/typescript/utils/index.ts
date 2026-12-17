export function formatText(value: string): string {
  return normalizeWhitespace(value);
}

function normalizeWhitespace(value: string): string {
  return value.trim();
}
