export function readableName(value: unknown, fallback?: string): string;
export function projectLabels(items?: Record<string,unknown>, draft?: string): (name: unknown, fallback?: string) => string;
export function technicalField(key: string): boolean;
export function shownJson(value: unknown): string;
export function distinctTitles<T extends {title: string}>(items: T[], fallback?: string): T[];
export function diagnosticText(text: string, code?: unknown): string;
